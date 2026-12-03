`ifndef LIZARD_DCACHE_LINE_BITS
`define LIZARD_DCACHE_LINE_BITS 4
`endif

module lizard_dcache #(
    parameter integer INDEX_BITS = 11,
    parameter integer ADDRESS_BITS = 23
)(
    input wire clk, reset, fence_request,
    output wire fence_done,
    input wire load_call, store_call,
    output wire load_ready, store_ready,
    input wire [135:0] load_request, store_request,
    input wire response_call,
    output wire response_ready,
    output wire [75:0] response,
    output wire memory_call,
    input wire memory_ready,
    output wire [135:0] memory_request,
    output wire memory_response_call,
    input wire memory_response_ready,
    input wire [75:0] memory_response,
    output wire cache_hit, cache_miss, cache_bypass,
    output wire cache_refill, cache_writeback, cache_fill_wait,
    output reg writeback_fault,
    output wire hit_under_refill, hit_under_writeback
`ifdef VERILATOR
    , input wire [ADDRESS_BITS-1:0] inspect_address,
    output wire [8:0] inspect_byte
`endif
);
    localparam LINE_BITS = `LIZARD_DCACHE_LINE_BITS;
    localparam BEAT_BITS = LINE_BITS - 3;
    localparam SET_BITS = INDEX_BITS + 4 - LINE_BITS;
    localparam SETS = 1 << SET_BITS;
    localparam TAG_BITS = ADDRESS_BITS - SET_BITS - LINE_BITS;
    localparam BANK_BITS = INDEX_BITS - 8;
    localparam BANKS = 1 << BANK_BITS;
    localparam [2:0] FREE=0, QUEUED=1, PICKED=2, PROBE=3, RETRY=4, BACKGROUND=5, DONE=6;
    localparam [3:0] CLEAR=0, IDLE=1, WB_READ=2, WB_CAPTURE=3, WB_SEND=4, WB_RECV=5,
                     FILL_SEND=6, FILL_RECV=7, FINISH=8, UNC_SEND=9, UNC_RECV=10,
                     SCAN_READ=11, SCAN_CHECK=12, SCAN_DONE=13, FAILED=14;

    function automatic [7:0] byte_mask(input [2:0] len, offset);
        reg [7:0] mask;
        begin
            case (len)
                3'd1: mask = 8'h01;
                3'd2: mask = 8'h03;
                3'd4: mask = 8'h0f;
                default: mask = 8'hff;
            endcase
            byte_mask = mask << offset;
        end
    endfunction

    function automatic aligned(input [135:0] req);
        case (req[66:64])
            0: aligned = req[69:67] == 0;
            1: aligned = 1;
            2: aligned = !req[67];
            4: aligned = req[68:67] == 0;
            default: aligned = 0;
        endcase
    endfunction

    function automatic cacheable(input [135:0] req);
        cacheable = !(|req[130:67+ADDRESS_BITS]) && aligned(req);
    endfunction

    function automatic [63:0] load_value(input [63:0] word, input [2:0] len, offset);
        reg [63:0] shifted;
        begin
            shifted = word >> {offset, 3'b000};
            case (len)
                1: load_value = {56'b0, shifted[7:0]};
                2: load_value = {48'b0, shifted[15:0]};
                4: load_value = {32'b0, shifted[31:0]};
                default: load_value = shifted;
            endcase
        end
    endfunction

    function automatic [75:0] reply(input [135:0] req, input [1:0] status,
                                      input [63:0] value);
        reply = {req[135:131], 1'b0, !req[132] && req[0], status,
                 req[132] ? 3'b0 : req[66:64],
                 req[132] || (status != 0) ? 64'b0 : value};
    endfunction

    function automatic [63:0] merge_bytes(input [63:0] prior, data, input [7:0] mask);
        integer b;
        begin
            for (b=0; b<8; b=b+1)
                merge_bytes[b*8 +: 8] = mask[b] ? data[b*8 +: 8] : prior[b*8 +: 8];
        end
    endfunction

    // Slots 0 through 3 are loads. Slots 4 through 7 are committed stores.
    // Each slot records the live predecessors it had at admission.
    reg [2:0] phase [0:7];
    reg [135:0] request [0:7];
    reg [7:0] predecessors [0:7];
    reg [7:0] req_mask [0:7];
    reg [63:0] store_word [4:7];
    reg ordinary [0:7];
    reg address_valid [0:7];
    reg [75:0] completion [0:7];
    reg [7:0] acknowledged;
    wire [7:0] free_slot, occupied, pending, uncached_pending;
    wire [SET_BITS-1:0] req_index [0:7];
    reg [7:0] older_pending [0:7];
    reg [7:0] conflict [0:7];
    reg [7:0] coverage [0:3];

    reg [3:0] state;
    reg [SET_BITS-1:0] active_index, scan_index;
    reg [TAG_BITS-1:0] victim_tag;
    reg [2:0] engine_slot;
    reg [135:0] engine_request;
    reg scan_active;
    reg [BEAT_BITS-1:0] beat;
    reg [63:0] victim_word, filled_word;
    reg [75:0] engine_reply;

    wire idle = state == IDLE;
    wire engine_locked = !idle && !scan_active &&
                         (state >= WB_READ && state <= FINISH);
    wire victim_read = state == WB_READ;
    wire returned = memory_response_call && memory_response_ready;
    wire [1:0] bus_status = memory_response[68:67];
    wire fill_write = state == FILL_RECV && returned && bus_status == 0;
    wire fill_install = fill_write && (&beat);
    wire [BANK_BITS-1:0] engine_bank = active_index[BANK_BITS-1:0];
    wire [8:0] engine_row = {active_index[SET_BITS-1:BANK_BITS], beat};

    wire accepting = !reset && !fence_request && state != CLEAR && !writeback_fault;
    assign load_ready = accepting && |free_slot[3:0];
    assign store_ready = accepting && |free_slot[7:4];
    wire [7:0] admit;
    reg [7:0] ld_eligible, st_eligible, ld_select, st_select;
    reg [7:0] reply_eligible, reply_select;
    reg [75:0] next_reply;
    reg [7:0] reply_owner;
    reg buffered_reply_valid;
    reg [75:0] buffered_reply;
    wire reply_take = buffered_reply_valid && response_call;
    wire hit_reply_live;
    wire [75:0] current_hit_reply;
    wire live_take = hit_reply_live && response_call;
    assign response_ready = buffered_reply_valid || hit_reply_live;
    assign response = buffered_reply_valid ? buffered_reply : current_hit_reply;

    reg ld_pick, st_pick, ld_probe, st_probe, ld_probe_replay;
    reg [2:0] ld_pick_id, st_pick_id, ld_probe_id, st_probe_id;
    reg [SET_BITS-1:0] ld_probe_index, st_probe_index;
    reg [BANK_BITS-1:0] ld_probe_bank;
    reg [TAG_BITS+1:0] ltag_q, stag_q;
    wire [TAG_BITS-1:0] ld_expected = request[ld_probe_id][67+ADDRESS_BITS-1:67+SET_BITS+LINE_BITS];
    wire [TAG_BITS-1:0] st_expected = request[st_probe_id][67+ADDRESS_BITS-1:67+SET_BITS+LINE_BITS];
    wire ld_is_hit = !ld_probe_replay && ordinary[ld_probe_id] && ltag_q[TAG_BITS+1] &&
                     ltag_q[TAG_BITS-1:0] == ld_expected;
    wire st_is_hit = ordinary[st_probe_id] && stag_q[TAG_BITS+1] &&
                     stag_q[TAG_BITS-1:0] == st_expected;
    wire store_write = st_probe && st_is_hit && (!fill_write || stag_q[TAG_BITS]) &&
                       !(engine_locked && st_probe_index == active_index) &&
                       !(fill_write && st_probe_index[BANK_BITS-1:0] == engine_bank);
    wire ld_stale = engine_locked && ld_probe_index == active_index;
    wire miss_l = ld_probe && !ld_probe_replay && !ld_is_hit && !ld_stale &&
                  !(store_write && st_probe_index == ld_probe_index);
    wire miss_s = st_probe && !st_is_hit;
    wire start_l = idle && miss_l &&
                   (!miss_s || predecessors[st_probe_id][ld_probe_id]);
    wire start_s = idle && miss_s && !start_l;
    wire start_engine = start_l || start_s;
    wire [2:0] start_id = start_l ? ld_probe_id : st_probe_id;
    wire [SET_BITS-1:0] start_index = start_l ? ld_probe_index : st_probe_index;
    wire [TAG_BITS+1:0] start_tag = start_l ? ltag_q : stag_q;

    wire [SET_BITS-1:0] lp_index = req_index[ld_pick_id];
    wire [SET_BITS-1:0] sp_index = req_index[st_pick_id];
    wire [BANK_BITS-1:0] lp_bank = lp_index[BANK_BITS-1:0];
    wire [8:0] lp_row = {lp_index[SET_BITS-1:BANK_BITS], request[ld_pick_id][70 +: BEAT_BITS]};
    wire lp_cached = ordinary[ld_pick_id];
    wire sp_cached = ordinary[st_pick_id];
    wire lp_forwards = (coverage[ld_pick_id[1:0]] & req_mask[ld_pick_id]) == req_mask[ld_pick_id];
    wire lp_forward = ld_pick && lp_cached && lp_forwards;
    wire lp_hazard = |conflict[ld_pick_id];

    // Take independent array hits around the locked index. Tag updates at
    // a foreground probe index force a retry so RAM collision behavior is irrelevant.
    wire lp_read = ld_pick && lp_cached && !lp_hazard &&
                   !(victim_read && lp_bank == engine_bank) &&
                   !(engine_locked && lp_index == active_index) &&
                   !(start_engine && lp_index == start_index) &&
                   !(store_write && lp_index == st_probe_index &&
                     (!stag_q[TAG_BITS] || request[ld_pick_id][70 +: BEAT_BITS] == request[st_probe_id][70 +: BEAT_BITS]));
    wire sp_read = st_pick && sp_cached &&
                   !(engine_locked && sp_index == active_index) &&
                   !(start_engine && sp_index == start_index) &&
                   !(store_write && !stag_q[TAG_BITS] && sp_index == st_probe_index);
    wire lp_uncached = ld_pick && !lp_cached && address_valid[ld_pick_id] && idle && !start_engine;
    wire sp_uncached = st_pick && !sp_cached && address_valid[st_pick_id] && idle && !start_engine;

    // Probe tags and data on admission when the read port is free.
    // Check older stores in parallel with the array so an address
    // comparison does not gate the BRAM request. Retry a probe whose
    // word may depend on a queued store or whose tag was updated.
    wire [SET_BITS-1:0] incoming_load_index = load_request[67+LINE_BITS +: SET_BITS];
    wire [BANK_BITS-1:0] incoming_load_bank = incoming_load_index[BANK_BITS-1:0];
    wire fast_load = !ld_pick && (|admit[3:0]) && !store_call &&
        cacheable(load_request) && !(|uncached_pending) &&
        !(victim_read && incoming_load_bank == engine_bank) &&
        !(engine_locked && incoming_load_index == active_index) &&
        !(start_engine && incoming_load_index == start_index);
    wire fast_store = 1'b0;
    wire [7:4] pending_store_overlap;
    for (genvar j=4; j<8; j=j+1) begin : admission_hazard
        assign pending_store_overlap[j] = pending[j] && ordinary[j] &&
            request[j][67+ADDRESS_BITS-1:70] == load_request[67+ADDRESS_BITS-1:70];
    end
    wire replay_fast_load = (|pending_store_overlap) ||
        (store_write && !stag_q[TAG_BITS] && incoming_load_index == st_probe_index);
    wire [2:0] fast_load_id = {1'b0, admit[2] || admit[3], admit[1] || admit[3]};
    wire [2:0] fast_store_id = {1'b1, admit[6] || admit[7], admit[5] || admit[7]};
    wire [SET_BITS-1:0] load_array_index = fast_load ? load_request[67+LINE_BITS +: SET_BITS] : lp_index;
    wire [SET_BITS-1:0] st_tag_index = fast_store ? store_request[67+LINE_BITS +: SET_BITS] : sp_index;
    wire [BANK_BITS-1:0] load_array_bank = load_array_index[BANK_BITS-1:0];
    wire [8:0] load_array_row = fast_load ?
        {incoming_load_index[SET_BITS-1:BANK_BITS], load_request[70 +: BEAT_BITS]} : lp_row;
    wire load_array_read = fast_load || lp_read;
    wire store_tag_read = fast_store || sp_read;

    always_comb begin : select_requests
        for (integer i=0; i<8; i=i+1) begin
            older_pending[i] = predecessors[i] & pending;
            for (integer j=0; j<8; j=j+1)
                conflict[i][j] = older_pending[i][j] && ordinary[j] &&
                    (i>=4 || j>=4) &&
                    request[i][67+ADDRESS_BITS-1:70] == request[j][67+ADDRESS_BITS-1:70] &&
                    |(req_mask[i] & req_mask[j]);
            if (i<4) begin
                coverage[i] = 0;
                for (integer j=4; j<8; j=j+1)
                    if (conflict[i][j]) coverage[i] = coverage[i] | req_mask[j];
            end
        end
        for (integer i=0; i<8; i=i+1) begin
            ld_eligible[i] = 0;
            st_eligible[i] = 0;
            if (phase[i] == QUEUED && !(|(older_pending[i] & uncached_pending))) begin
                if (!ordinary[i]) begin
                    ld_eligible[i] = i<4 && idle && !(|older_pending[i]);
                    st_eligible[i] = i>=4 && idle && !(|older_pending[i]);
                end else if (i<4) begin
                    ld_eligible[i] = coverage[i] == (coverage[i] | req_mask[i]) ||
                        (!(|conflict[i]) && !(engine_locked && req_index[i] == active_index) &&
                         !(victim_read && req_index[i][BANK_BITS-1:0] == engine_bank));
                end else begin
                    st_eligible[i] = !(|conflict[i]) &&
                                     !(engine_locked && req_index[i] == active_index);
                end
            end
            reply_eligible[i] = occupied[i] && !acknowledged[i] &&
                !(buffered_reply_valid && reply_owner[i]) &&
                (phase[i] == DONE || (i>=4 && ordinary[i]));
        end

        next_reply = 0;
        for (integer i=0; i<8; i=i+1) begin
            ld_select[i] = ld_eligible[i] && !(|(ld_eligible & predecessors[i]));
            st_select[i] = st_eligible[i] && !(|(st_eligible & predecessors[i]));
            reply_select[i] = reply_eligible[i] && !(|(reply_eligible & predecessors[i]));
            if (reply_select[i])
                next_reply = next_reply | ((i>=4 && ordinary[i]) ?
                    reply(request[i], 0, 0) : completion[i]);
        end
    end

    reg [63:0] forwarded;
    always_comb begin : forward_bytes
        forwarded = 0;
        for (integer b=0; b<8; b=b+1) begin
            for (integer j=4; j<8; j=j+1) begin
                logic youngest;
                youngest = conflict[ld_pick_id][j] && req_mask[j][b];
                for (integer k=4; k<8; k=k+1)
                    if (conflict[ld_pick_id][k] && req_mask[k][b] && predecessors[k][j])
                        youngest = 0;
                if (youngest)
                    forwarded[b*8 +: 8] = forwarded[b*8 +: 8] | store_word[j][b*8 +: 8];
            end
        end
    end

    wire scan_clean = scan_active && state == WB_RECV && returned && (&beat) && bus_status == 0;
    wire meta_write = state == CLEAR || fill_write || (store_write && !stag_q[TAG_BITS]) || scan_clean;
    wire [SET_BITS-1:0] meta_index = (state == CLEAR || scan_clean) ? scan_index :
                                     fill_write ? active_index : st_probe_index;
    wire [TAG_BITS+1:0] meta_value = state == CLEAR ? 0 :
                        scan_clean ? {2'b10, victim_tag} :
                        fill_install ? {1'b1, engine_request[132],
                            engine_request[67+ADDRESS_BITS-1:67+SET_BITS+LINE_BITS]} :
                        fill_write ? 0 : {2'b11, st_expected};
    (* ram_style = "block" *) reg [TAG_BITS+1:0] ltags [0:SETS-1];
    (* ram_style = "block" *) reg [TAG_BITS+1:0] stags [0:SETS-1];
    always @(posedge clk) begin
        if (load_array_read || state == SCAN_READ)
            ltag_q <= ltags[state == SCAN_READ ? scan_index : load_array_index];
        if (store_tag_read)
            stag_q <= stags[st_tag_index];
        if (meta_write) begin
            ltags[meta_index] <= meta_value;
            stags[meta_index] <= meta_value;
        end
    end

    wire fill_target = beat == engine_request[70 +: BEAT_BITS];
    wire [7:0] fill_store_mask = byte_mask(engine_request[66:64], engine_request[69:67]);
    wire [63:0] fill_store_word = engine_request[63:0] << {engine_request[69:67], 3'b000};
    wire [63:0] fill_data = engine_request[132] && fill_target ?
        merge_bytes(memory_response[63:0], fill_store_word, fill_store_mask) : memory_response[63:0];
    wire [BANK_BITS-1:0] sp_bank = st_probe_index[BANK_BITS-1:0];
    wire [8:0] sp_row = {st_probe_index[SET_BITS-1:BANK_BITS], request[st_probe_id][70 +: BEAT_BITS]};
    wire [63:0] array_q [0:BANKS-1];
    // An uncontented hit may use the channel directly from the registered
    // array output. The buffered path holds the same payload under backpressure.
    assign hit_reply_live = ld_probe && ld_is_hit && !ld_stale &&
                            !buffered_reply_valid && !(|reply_eligible);
    assign current_hit_reply = reply(request[ld_probe_id], 0, load_value(array_q[ld_probe_bank],
                                    request[ld_probe_id][66:64], request[ld_probe_id][69:67]));
`ifdef VERILATOR
    wire [7:0] inspect_data [0:BANKS-1];
    wire [BANK_BITS-1:0] inspect_bank = inspect_address[LINE_BITS +: BANK_BITS];
    wire [SET_BITS-1:0] inspect_index = inspect_address[LINE_BITS +: SET_BITS];
    wire [TAG_BITS+1:0] inspect_tag = ltags[inspect_index];
    assign inspect_byte = {inspect_tag[TAG_BITS+1] &&
                           inspect_tag[TAG_BITS-1:0] == inspect_address[ADDRESS_BITS-1:SET_BITS+LINE_BITS],
                           inspect_data[inspect_bank]};
`endif

    for (genvar bank=0; bank<BANKS; bank=bank+1) begin : data_bank
        wire read_victim = victim_read && engine_bank == BANK_BITS'(bank);
        wire read_load = load_array_read && load_array_bank == BANK_BITS'(bank);
        wire write_fill = fill_write && engine_bank == BANK_BITS'(bank);
        wire write_store = store_write && sp_bank == BANK_BITS'(bank);
        wire [8:0] read_row = read_victim ? engine_row : load_array_row;
        wire [8:0] write_row = write_fill ? engine_row : sp_row;
        wire [63:0] write_data = write_fill ? fill_data : store_word[st_probe_id];
        wire [7:0] write_mask = write_fill ? 8'hff : (write_store ? req_mask[st_probe_id] : 8'b0);
        lizard_data_bank ram (
            .clk(clk), .read_en(read_victim || read_load), .read_row(read_row), .read_data(array_q[bank]),
            .write_en(write_mask), .write_row(write_row), .write_data(write_data)
`ifdef VERILATOR
            , .inspect_address({inspect_address[SET_BITS+LINE_BITS-1:BANK_BITS+LINE_BITS], inspect_address[LINE_BITS-1:0]}),
            .inspect_byte(inspect_data[bank])
`endif
        );
    end

    for (genvar i=0; i<8; i=i+1) begin : queue_slot
        assign free_slot[i] = phase[i] == FREE;
        assign occupied[i] = phase[i] != FREE;
        assign pending[i] = occupied[i] && phase[i] != DONE;
        assign uncached_pending[i] = pending[i] && !ordinary[i];
        assign req_index[i] = request[i][67+LINE_BITS +: SET_BITS];
        wire [135:0] incoming = i<4 ? load_request : store_request;
        if (i==0) assign admit[i] = load_call && load_ready && free_slot[i];
        else if (i<4) assign admit[i] = load_call && load_ready && free_slot[i] && !(|free_slot[i-1:0]);
        else if (i==4) assign admit[i] = store_call && store_ready && free_slot[i];
        else assign admit[i] = store_call && store_ready && free_slot[i] && !(|free_slot[i-1:4]);

        if (i>=4) begin
            always @(posedge clk)
                if (admit[i])
                    store_word[i] <= incoming[63:0] << {incoming[69:67], 3'b000};
        end

        always @(posedge clk) begin
            if (reset) begin
                phase[i] <= FREE;
                predecessors[i] <= 0;
                acknowledged[i] <= 0;
            end else if (admit[i]) begin
                phase[i] <= (i<4 ? fast_load : fast_store) ? PROBE : QUEUED;
                predecessors[i] <= occupied | (i<4 ? {admit[7:4], 4'b0} : 8'b0);
                request[i] <= incoming;
                ordinary[i] <= cacheable(incoming);
                address_valid[i] <= aligned(incoming);
                req_mask[i] <= byte_mask(incoming[66:64], incoming[69:67]);
                acknowledged[i] <= 0;
            end else begin
                predecessors[i] <= predecessors[i] & ~admit;
                if ((reply_take && reply_owner[i]) || (live_take && ld_probe_id == 3'(i)))
                    acknowledged[i] <= 1;
                case (phase[i])
                    QUEUED: if (ld_select[i] || st_select[i])
                        phase[i] <= PICKED;
                    PICKED: begin
                        if (!address_valid[i]) begin
                            phase[i] <= DONE;
                            completion[i] <= reply(request[i], 1, 0);
                        end else if (i<4 && lp_forward) begin
                            phase[i] <= DONE;
                            completion[i] <= reply(request[i], 0,
                                load_value(forwarded, request[i][66:64], request[i][69:67]));
                        end else if (i<4 ? lp_read || lp_uncached : sp_read || sp_uncached) begin
                            phase[i] <= PROBE;
                        end else begin
                            phase[i] <= QUEUED;
                        end
                    end
                    PROBE: begin
                        if (start_engine && start_id == 3'(i)) begin
                            phase[i] <= BACKGROUND;
                        end else if (i<4 && ld_is_hit && !ld_stale) begin
                            phase[i] <= DONE;
                            completion[i] <= reply(request[i], 0, load_value(array_q[ld_probe_bank],
                                request[i][66:64], request[i][69:67]));
                        end else if (i>=4 && store_write) begin
                            phase[i] <= DONE;
                            completion[i] <= reply(request[i], 0, 0);
                        end else if ((i<4 ? miss_l : miss_s) && (!idle || start_engine)) begin
                            phase[i] <= RETRY;
                        end else begin
                            phase[i] <= QUEUED;
                        end
                    end
                    RETRY: if (idle && !start_engine) phase[i] <= QUEUED;
                    BACKGROUND: if (state == FINISH && engine_slot == 3'(i)) begin
                        phase[i] <= DONE;
                        completion[i] <= engine_reply;
                    end
                    DONE: if (acknowledged[i] || (reply_take && reply_owner[i]))
                        phase[i] <= FREE;
                    default: ;
                endcase
            end
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            ld_pick <= 0;
            st_pick <= 0;
            ld_probe <= 0;
            ld_probe_replay <= 0;
            st_probe <= 0;
            buffered_reply_valid <= 0;
            reply_owner <= 0;
        end else begin
            ld_pick <= |ld_select;
            st_pick <= |st_select;
            ld_pick_id <= {1'b0, ld_select[2] || ld_select[3], ld_select[1] || ld_select[3]};
            st_pick_id <= {1'b1, st_select[6] || st_select[7], st_select[5] || st_select[7]};
            ld_probe <= load_array_read || lp_uncached;
            ld_probe_replay <= fast_load && replay_fast_load;
            st_probe <= store_tag_read || sp_uncached;
            ld_probe_id <= fast_load ? fast_load_id : ld_pick_id;
            st_probe_id <= fast_store ? fast_store_id : st_pick_id;
            ld_probe_index <= load_array_index;
            st_probe_index <= st_tag_index;
            ld_probe_bank <= load_array_bank;
            if (hit_reply_live && !live_take) begin
                buffered_reply_valid <= 1;
                reply_owner <= 8'b1 << ld_probe_id;
                buffered_reply <= current_hit_reply;
            end else if (!buffered_reply_valid || reply_take) begin
                buffered_reply_valid <= |reply_select;
                reply_owner <= reply_select;
                buffered_reply <= next_reply;
            end
        end
    end

    assign memory_call = memory_ready && (state == WB_SEND || state == FILL_SEND || state == UNC_SEND);
    assign memory_response_call = memory_response_ready &&
                                  (state == WB_RECV || state == FILL_RECV || state == UNC_RECV);
    wire [63:0] memory_address = {{(64-ADDRESS_BITS){1'b0}},
        state == WB_SEND ? victim_tag : engine_request[67+ADDRESS_BITS-1:67+SET_BITS+LINE_BITS],
        active_index, beat, 3'b0};
    assign memory_request = state == UNC_SEND ?
        {engine_request[135:64], engine_request[132] ? engine_request[63:0] : 64'b0} :
        {3'b0, state == WB_SEND, 1'b0, memory_address, 3'b0,
         state == WB_SEND ? victim_word : 64'b0};

    assign fence_done = state == SCAN_DONE;
    assign cache_hit = (ld_probe && ld_is_hit && !ld_stale) || store_write || lp_forward;
    assign cache_miss = start_engine && ordinary[start_id];
    assign cache_bypass = start_engine && !ordinary[start_id];
    assign cache_refill = memory_call && state == FILL_SEND;
    assign cache_writeback = memory_call && state == WB_SEND;
    assign cache_fill_wait = state == FILL_SEND || state == FILL_RECV;
    assign hit_under_refill = cache_hit && cache_fill_wait;
    wire writing_back = state >= WB_READ && state <= WB_RECV;
    assign hit_under_writeback = cache_hit && writing_back;

    always @(posedge clk) begin
        if (reset) begin
            state <= CLEAR;
            scan_index <= 0;
            scan_active <= 0;
            beat <= 0;
            writeback_fault <= 0;
        end else begin
            case (state)
                CLEAR: begin
                    scan_index <= scan_index + 1'b1;
                    if (&scan_index) state <= IDLE;
                end
                IDLE: if (start_engine) begin
                    engine_slot <= start_id;
                    engine_request <= request[start_id];
                    active_index <= start_index;
                    victim_tag <= start_tag[TAG_BITS-1:0];
                    beat <= 0;
                    if (!ordinary[start_id])
                        state <= UNC_SEND;
                    else if (&start_tag[TAG_BITS+1:TAG_BITS])
                        state <= WB_READ;
                    else
                        state <= FILL_SEND;
                end else if (fence_request && !(|occupied)) begin
                    scan_active <= 1;
                    scan_index <= 0;
                    state <= SCAN_READ;
                end
                WB_READ: state <= WB_CAPTURE;
                WB_CAPTURE: begin
                    victim_word <= array_q[engine_bank];
                    state <= WB_SEND;
                end
                WB_SEND: if (memory_call) state <= WB_RECV;
                WB_RECV: if (returned) begin
                    if (bus_status != 0) begin
                        writeback_fault <= 1;
                        state <= FAILED;
                    end else if (!(&beat)) begin
                        beat <= beat + 1'b1;
                        state <= WB_READ;
                    end else if (scan_active) begin
                        scan_index <= scan_index + 1'b1;
                        state <= (&scan_index) ? SCAN_DONE : SCAN_READ;
                    end else begin
                        beat <= 0;
                        state <= FILL_SEND;
                    end
                end
                FILL_SEND: if (memory_call) state <= FILL_RECV;
                FILL_RECV: if (returned) begin
                    if (fill_target)
                        filled_word <= memory_response[63:0];
                    if (bus_status != 0 && engine_request[132]) begin
                        writeback_fault <= 1;
                        state <= FAILED;
                    end else if ((&beat) || bus_status != 0) begin
                        engine_reply <= reply(engine_request, bus_status,
                            load_value(fill_target ? memory_response[63:0] : filled_word,
                                       engine_request[66:64], engine_request[69:67]));
                        state <= FINISH;
                    end else begin
                        beat <= beat + 1'b1;
                        state <= FILL_SEND;
                    end
                end
                UNC_SEND: if (memory_call) state <= UNC_RECV;
                UNC_RECV: if (returned) begin
                    engine_reply <= {memory_response[75:70], !engine_request[132] && engine_request[0],
                                     memory_response[68:0]};
                    state <= FINISH;
                end
                FINISH: state <= IDLE;
                SCAN_READ: state <= SCAN_CHECK;
                SCAN_CHECK: if (&ltag_q[TAG_BITS+1:TAG_BITS]) begin
                    victim_tag <= ltag_q[TAG_BITS-1:0];
                    active_index <= scan_index;
                    beat <= 0;
                    state <= WB_READ;
                end else begin
                    scan_index <= scan_index + 1'b1;
                    state <= (&scan_index) ? SCAN_DONE : SCAN_READ;
                end
                SCAN_DONE: if (!fence_request) begin
                    scan_active <= 0;
                    state <= IDLE;
                end
                default: ;
            endcase
        end
    end
endmodule

module lizard_data_bank (
    input wire clk, read_en,
    input wire [8:0] read_row, write_row,
    input wire [7:0] write_en,
    input wire [63:0] write_data,
    output wire [63:0] read_data
`ifdef VERILATOR
    , input wire [11:0] inspect_address,
    output wire [7:0] inspect_byte
`endif
);
`ifdef LIZARD_EFX_BANKS
    for (genvar lane=0; lane<4; lane=lane+1) begin : lane_ram
        EFX_RAM10 #(.READ_WIDTH(16), .WRITE_WIDTH(16), .OUTPUT_REG(0)) ram (
            .WCLK(clk), .WE(write_en[lane*2 +: 2]), .WCLKE(1'b1), .WADDREN(1'b1),
            .WDATA(write_data[lane*16 +: 16]), .WADDR(write_row),
            .RCLK(clk), .RE(read_en), .RST(1'b0), .RADDREN(1'b1),
            .RDATA(read_data[lane*16 +: 16]), .RADDR(read_row)
        );
    end
`ifdef VERILATOR
    // The frame checker samples cache-resident bytes without using a RAM port.
    reg [63:0] inspect_words [0:511];
    always @(posedge clk) begin
        for (integer lane=0; lane<8; lane=lane+1)
            if (write_en[lane])
                inspect_words[write_row][lane*8 +: 8] <= write_data[lane*8 +: 8];
    end
    assign inspect_byte = inspect_words[inspect_address[11:3]][inspect_address[2:0]*8 +: 8];
`endif
`else
    reg [63:0] words [0:511];
    reg [63:0] read_word;
    always @(posedge clk) begin
        if (read_en) read_word <= words[read_row];
        for (integer b=0; b<8; b=b+1)
            if (write_en[b]) words[write_row][b*8 +: 8] <= write_data[b*8 +: 8];
    end
    assign read_data = read_word;
`ifdef VERILATOR
    assign inspect_byte = words[inspect_address[11:3]][inspect_address[2:0]*8 +: 8];
`endif
`endif
endmodule
