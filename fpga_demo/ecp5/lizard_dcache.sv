`ifndef LIZARD_DCACHE_LINE_BITS
`define LIZARD_DCACHE_LINE_BITS 4
`endif

// A single refill/writeback engine and a foreground cache lookup. An
// unrelated hit can return before the older miss. The core supplies a tag
// for each load. A locked index is looked up again after the fill completes.
module lizard_dcache #(
    parameter integer INDEX_BITS = 8,
    parameter integer ADDRESS_BITS = 23
) (
    input wire clk, reset,
    input wire fence_request,
    output wire fence_done,
    input wire request_call,
    output wire request_ready,
    input wire [135:0] request,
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
    output wire hit_under_refill, hit_under_writeback,
    output reg writeback_fault
`ifdef VERILATOR
    , input wire [ADDRESS_BITS-1:0] inspect_address,
    output wire [8:0] inspect_byte
`endif
);
    localparam integer LINE_BITS = `LIZARD_DCACHE_LINE_BITS;
    localparam integer BEAT_BITS = LINE_BITS - 3;
    localparam integer SET_BITS = INDEX_BITS + 4 - LINE_BITS;
    localparam integer SETS = 1 << SET_BITS;
    localparam integer TAG_BITS = ADDRESS_BITS - SET_BITS - LINE_BITS;
    localparam [3:0] IDLE = 0, REPLY = 1, FILL_SEND = 2, FILL_RECV = 3,
                     WB_READ = 4, WB_CAPTURE = 5, WB_SEND = 6, WB_RECV = 7,
                     BYPASS_SEND = 8, BYPASS_RECV = 9, SCAN_READ = 10,
                     SCAN_CHECK = 11, SCAN_DONE = 12, WB_FAILED = 13, CLEAR = 14;
    localparam [1:0] OK = 0, MISALIGNED = 1;

    reg [3:0] state;
    // Store valid, dirty, and tag together with a single synchronous read
    // and a single write port. A sweep clears the metadata after reset.
    (* ram_style = "block" *) reg [TAG_BITS+1:0] metadata [0:SETS-1];
    reg [TAG_BITS+1:0] metadata_read;
    reg forward_metadata;
    reg [TAG_BITS-1:0] forwarded_tag;
    reg [63:0] contents [0:(1 << (INDEX_BITS+1))-1];
    reg [63:0] array_word;
    wire [TAG_BITS-1:0] array_tag = forward_metadata ? forwarded_tag : metadata_read[TAG_BITS-1:0];
    reg forward_store;
    reg [63:0] forwarded_word;

    reg foreground_valid, retry_lookup, foreground_uncached, misaligned;
    reg [135:0] foreground;
    wire lookup_valid = forward_metadata || metadata_read[TAG_BITS+1];
    wire lookup_dirty = forward_metadata || metadata_read[TAG_BITS];
    reg [135:0] background;
    reg [TAG_BITS-1:0] victim_tag;
    reg [63:0] victim_word, first_load_word;
    reg [75:0] background_reply;
    reg [BEAT_BITS-1:0] beat;
    reg flushing;
    reg [SET_BITS-1:0] scan_index;

    wire [63:0] incoming = request[130:67];
    wire [ADDRESS_BITS-1:0] fg_addr = foreground[67 +: ADDRESS_BITS];
    wire [ADDRESS_BITS-1:0] bg_addr = background[67 +: ADDRESS_BITS];
    wire [SET_BITS-1:0] fg_index = fg_addr[INDEX_BITS+3:LINE_BITS];
    wire [SET_BITS-1:0] bg_index = bg_addr[INDEX_BITS+3:LINE_BITS];
    wire [SET_BITS-1:0] incoming_index = incoming[INDEX_BITS+3:LINE_BITS];
    wire [TAG_BITS-1:0] fg_tag = fg_addr[ADDRESS_BITS-1:INDEX_BITS+4];
    wire [TAG_BITS-1:0] bg_tag = bg_addr[ADDRESS_BITS-1:INDEX_BITS+4];
    wire fg_store = foreground[132];
    wire bg_store = background[132];
    wire [2:0] fg_size = foreground[66:64];
    wire [2:0] bg_size = background[66:64];
    wire [SET_BITS-1:0] active_index = flushing ? scan_index : bg_index;

    function automatic [63:0] width_mask(input [2:0] size);
        case (size)
            1: width_mask = 64'hff;
            2: width_mask = 64'hffff;
            4: width_mask = 64'hffffffff;
            default: width_mask = 64'hffffffffffffffff;
        endcase
    endfunction

    function automatic [63:0] merge_store(input [63:0] prior, data,
                                          input [2:0] size, offset);
        reg [5:0] shift;
        reg [63:0] mask;
        begin
            shift = {offset, 3'b000};
            mask = width_mask(size) << shift;
            merge_store = (prior & ~mask) | ((data << shift) & mask);
        end
    endfunction

    function automatic [75:0] make_reply(input [135:0] source,
                                           input [1:0] status,
                                           input [63:0] word);
        // The core-side protocol carries the second load-tag bit in read
        // request payload bit zero and returns it in response bit 69.
        make_reply = {source[135:131], 1'b0, !source[132] && source[0], status,
                      source[132] ? 3'b0 : source[66:64],
                      (source[132] || status != OK) ? 64'b0 : word};
    endfunction

    wire returned = memory_response_ready && memory_response_call;
    wire [1:0] bus_status = memory_response[68:67];
    wire fill_write = state == FILL_RECV && returned && bus_status == OK;
    wire fill_install = fill_write && (&beat);
    wire writeback_done = state == WB_RECV && returned && bus_status == OK && (&beat);
    wire fill_target = bg_addr[3 +: BEAT_BITS] == beat;
    wire [63:0] bg_word = fill_target ? memory_response[63:0] : first_load_word;
    wire [63:0] bg_value = (bg_word >> {bg_addr[2:0], 3'b000}) & width_mask(bg_size);
    wire [63:0] foreground_word = forward_store ? forwarded_word : array_word;
    wire [63:0] fg_value = (foreground_word >> {fg_addr[2:0], 3'b000}) & width_mask(fg_size);
    wire filling = state == FILL_SEND || state == FILL_RECV;
    wire writing_back = state == WB_READ || state == WB_CAPTURE || state == WB_SEND || state == WB_RECV;
    wire locked = filling || writing_back;
    wire hit = lookup_valid && array_tag == fg_tag;
    wire check_lookup = foreground_valid && !retry_lookup && !foreground_uncached;
    wire hit_reply = check_lookup && (misaligned || (hit && (!fg_store || (!fill_write && !writeback_done))));
    wire take_hit = hit_reply && state != REPLY && response_call;
    wire store_hit = take_hit && !misaligned && fg_store;
    wire launch = state == IDLE && foreground_valid &&
                  (foreground_uncached || (check_lookup && !misaligned && !hit));

    wire accept = request_ready && request_call;
    wire reread = foreground_valid && retry_lookup &&
                  !(locked && fg_index == bg_index) && state != WB_READ;
    wire read_fg = (accept && !(locked && incoming_index == bg_index)) || reread;
    wire [INDEX_BITS:0] fg_read_index = accept ? incoming[INDEX_BITS+3:3] : fg_addr[INDEX_BITS+3:3];
    wire [SET_BITS-1:0] tag_index = state == SCAN_READ ? scan_index : fg_read_index[INDEX_BITS:BEAT_BITS];

    assign request_ready = !reset && (!foreground_valid || take_hit) && !fence_request &&
                           !flushing && state != WB_READ && state != CLEAR && !writeback_fault;
    assign response_ready = state == REPLY || hit_reply;
    assign response = state == REPLY ? background_reply :
                      make_reply(foreground, misaligned ? MISALIGNED : OK, fg_value);
    assign fence_done = state == SCAN_DONE;
    assign memory_call = memory_ready && (state == FILL_SEND || state == WB_SEND || state == BYPASS_SEND);
    wire [63:0] bus_address = {{(64-ADDRESS_BITS){1'b0}},
                               state == WB_SEND ? victim_tag : bg_tag, active_index, beat, 3'b000};
    assign memory_request = state == BYPASS_SEND ?
                            {background[135:64], bg_store ? background[63:0] : 64'b0} :
                            {3'b000, state == WB_SEND, 1'b0, bus_address, 3'b000,
                             state == WB_SEND ? victim_word : 64'b0};
    assign memory_response_call = memory_response_ready &&
                                  (state == FILL_RECV || state == WB_RECV || state == BYPASS_RECV);
    assign cache_hit = take_hit && !misaligned;
    assign cache_miss = launch && !foreground_uncached;
    assign cache_bypass = launch && foreground_uncached;
    assign cache_refill = memory_call && state == FILL_SEND;
    assign cache_writeback = memory_call && state == WB_SEND;
    assign cache_fill_wait = filling;
    assign hit_under_refill = cache_hit && filling;
    assign hit_under_writeback = cache_hit && writing_back;

    wire [63:0] store_word = merge_store(store_hit ? foreground_word : memory_response[63:0],
        store_hit ? foreground[63:0] : background[63:0], store_hit ? fg_size : bg_size,
        store_hit ? fg_addr[2:0] : bg_addr[2:0]);
    wire [INDEX_BITS:0] data_read_index = state == WB_READ ? {active_index, beat} : fg_read_index;

    always @(posedge clk) begin
        if (state == WB_READ || read_fg)
            array_word <= contents[data_read_index];
        if (read_fg || state == SCAN_READ) begin
            metadata_read <= metadata[tag_index];
            forward_metadata <= store_hit && fg_index == tag_index;
            if (store_hit && fg_index == tag_index)
                forwarded_tag <= fg_tag;
        end
        // Avoid the block RAM's mixed-port read-during-write behavior.
        // A following hit to the same word sees the just-merged store.
        if (read_fg) begin
            forward_store <= store_hit && fg_read_index == {fg_index, fg_addr[3 +: BEAT_BITS]};
            if (store_hit && fg_read_index == {fg_index, fg_addr[3 +: BEAT_BITS]})
                forwarded_word <= store_word;
        end
        if (store_hit || fill_write)
            contents[store_hit ? {fg_index, fg_addr[3 +: BEAT_BITS]} : {bg_index, beat}] <=
                store_hit || (bg_store && fill_target) ? store_word : memory_response[63:0];
        if (state == CLEAR)
            metadata[scan_index] <= 0;
        else if (store_hit)
            metadata[fg_index] <= {2'b11, fg_tag};
        else if (fill_install)
            metadata[bg_index] <= {1'b1, bg_store, bg_tag};
        else if (writeback_done)
            metadata[active_index] <= flushing ? {2'b10, victim_tag} : 0;
        else if (launch && !foreground_uncached && !(lookup_valid && lookup_dirty))
            metadata[fg_index] <= 0;
    end

    always @(posedge clk) begin
        if (reset) begin
            foreground_valid <= 0;
            retry_lookup <= 0;
            state <= CLEAR;
            beat <= 0;
            flushing <= 0;
            scan_index <= 0;
            writeback_fault <= 0;
        end else begin
            if (accept) begin
                foreground <= request;
                foreground_valid <= 1;
                foreground_uncached <= |incoming[63:ADDRESS_BITS];
                retry_lookup <= locked && incoming_index == bg_index;
                case (request[66:64])
                    0: misaligned <= |incoming[2:0];
                    4: misaligned <= |incoming[1:0];
                    2: misaligned <= incoming[0];
                    1: misaligned <= 0;
                    default: misaligned <= 1;
                endcase
            end else if (launch || take_hit) begin
                foreground_valid <= 0;
            end else if (reread) begin
                retry_lookup <= 0;
            end else if (state == WB_READ && foreground_valid) begin
                retry_lookup <= 1;
            end
            case (state)
                CLEAR: begin
                    scan_index <= scan_index + 1'b1;
                    if (&scan_index)
                        state <= IDLE;
                end
                IDLE: if (launch) begin
                    background <= foreground;
                    if (foreground_uncached) begin
                        state <= BYPASS_SEND;
                    end else begin
                        beat <= 0;
                        victim_tag <= array_tag;
                        state <= lookup_valid && lookup_dirty ? WB_READ : FILL_SEND;
                    end
                end else if (fence_request && !foreground_valid) begin
                    flushing <= 1;
                    scan_index <= 0;
                    state <= SCAN_READ;
                end
                FILL_SEND: if (memory_call)
                    state <= FILL_RECV;
                FILL_RECV: if (returned) begin
                    if (fill_target)
                        first_load_word <= memory_response[63:0];
                    if ((&beat) || bus_status != OK) begin
                        background_reply <= make_reply(background, bus_status, bg_value);
                        state <= REPLY;
                    end else begin
                        beat <= beat + 1'b1;
                        state <= FILL_SEND;
                    end
                end
                WB_READ: state <= WB_CAPTURE;
                WB_CAPTURE: begin
                    victim_word <= array_word;
                    state <= WB_SEND;
                end
                WB_SEND: if (memory_call)
                    state <= WB_RECV;
                WB_RECV: if (returned) begin
                    if (bus_status != OK) begin
                        writeback_fault <= 1;
                        state <= WB_FAILED;
                    end else if (!(&beat)) begin
                        beat <= beat + 1'b1;
                        state <= WB_READ;
                    end else begin
                        beat <= 0;
                        if (flushing) begin
                            scan_index <= scan_index + 1'b1;
                            state <= (&scan_index) ? SCAN_DONE : SCAN_READ;
                        end else begin
                            state <= FILL_SEND;
                        end
                    end
                end
                BYPASS_SEND: if (memory_call)
                    state <= BYPASS_RECV;
                BYPASS_RECV: if (returned) begin
                    background_reply <= {memory_response[75:70], !bg_store && background[0],
                                         memory_response[68:0]};
                    state <= REPLY;
                end
                REPLY: if (response_call)
                    state <= IDLE;
                SCAN_READ: state <= SCAN_CHECK;
                SCAN_CHECK: if (lookup_valid && lookup_dirty) begin
                    victim_tag <= array_tag;
                    beat <= 0;
                    state <= WB_READ;
                end else begin
                    scan_index <= scan_index + 1'b1;
                    state <= (&scan_index) ? SCAN_DONE : SCAN_READ;
                end
                SCAN_DONE: if (!fence_request) begin
                    flushing <= 0;
                    state <= IDLE;
                end
                WB_FAILED: state <= WB_FAILED;
                default: state <= IDLE;
            endcase
        end
    end

`ifdef VERILATOR
    wire [SET_BITS-1:0] inspect_index = inspect_address[INDEX_BITS+3:LINE_BITS];
    assign inspect_byte = {metadata[inspect_index][TAG_BITS+1] &&
                           metadata[inspect_index][TAG_BITS-1:0] ==
                           inspect_address[ADDRESS_BITS-1:INDEX_BITS+4],
                           contents[inspect_address[INDEX_BITS+3:3]][int'(inspect_address[2:0])*8 +: 8]};
`endif
endmodule
