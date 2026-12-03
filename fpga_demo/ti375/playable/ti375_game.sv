// Ti375 backing memory and the existing Doom guest's memory-mapped I/O.
module ti375_game #(
    parameter integer CLOCK_MHZ = 100
) (
    input wire clk, reset,
    input wire [7:0] buttons,
    input wire video_busy,
    output wire pixels_we, palette_we, present,
    output wire [12:0] pixels_addr,
    output wire [7:0] palette_addr,
    output wire [63:0] video_wdata,
    output wire command, write,
    output reg [32:0] address,
    output reg [511:0] write_data,
    input wire ready, done, failed,
    input wire [511:0] read_data,
    output reg core_error,
    output wire debug_valid,
    output wire [63:0] debug_data
`ifdef LIZARD_DCACHE_WB_QUEUE
    , output wire ddr_write_valid,
    input wire ddr_write_ready, ddr_write_done, ddr_write_failed,
    output wire [32:0] ddr_write_address,
    output wire [511:0] ddr_write_data
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
    , output wire ddr_read_valid,
    input wire ddr_read_ready, ddr_read_done, ddr_read_failed,
    output wire [32:0] ddr_read_address,
    input wire [511:0] ddr_read_data
`endif
);
    wire [1:0] core_call, core_ready, core_take, core_reply_ready;
    wire [135:0] core_request [0:1];
    wire [75:0] core_reply [0:1];
    wire [1:0] mem_call, mem_ready, mem_take, mem_reply_ready;
    wire [135:0] request [0:1];
    wire [75:0] response;
    wire cache_write_fault;
`ifdef LIZARD_DCACHE_WB_QUEUE
    wire [22:0] dcache_write_address;
    assign ddr_write_address = {10'b0, dcache_write_address};
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
    wire [22:0] dcache_read_address;
    assign ddr_read_address = {10'b0, dcache_read_address};
`endif
    for (genvar p=0; p<2; p=p+1) begin : ports
`ifdef LIZARD_DCACHE_STREAM
        lizard_line_port #(.STREAM_READ(p == 1)) adapter (
`else
        lizard_line_port adapter (
`endif
            .clk(clk), .reset(reset), .cache_call(core_call[p]), .cache_take(core_take[p]),
            .cache_request(core_request[p]), .cache_ready(core_ready[p]),
            .cache_reply_ready(core_reply_ready[p]), .cache_reply(core_reply[p]),
            .memory_call(mem_call[p]), .memory_take(mem_take[p]), .memory_request(request[p]),
            .memory_ready(mem_ready[p]), .memory_reply_ready(mem_reply_ready[p]), .memory_reply(response)
        );
    end

    lizard_cached #(.ICACHE_INDEX_BITS(11), .DCACHE_INDEX_BITS(11), .DATA_PIPE(2'b01)) cpu (
        .clk(clk), .reset(reset),
        .db_recv_call(), .db_recv_msg(64'b0), .db_recv_rdy(1'b0),
        .db_send_call(debug_valid), .db_send_msg(debug_data), .db_send_rdy(1'b1),
        .mb_recv_0_call(core_take[0]), .mb_recv_0_msg(core_reply[0]), .mb_recv_0_rdy(core_reply_ready[0]),
        .mb_send_0_call(core_call[0]), .mb_send_0_msg(core_request[0]), .mb_send_0_rdy(core_ready[0]),
        .mb_recv_1_call(core_take[1]), .mb_recv_1_msg(core_reply[1]), .mb_recv_1_rdy(core_reply_ready[1]),
        .mb_send_1_call(core_call[1]), .mb_send_1_msg(core_request[1]), .mb_send_1_rdy(core_ready[1]),
        .cache_hit(), .cache_miss(), .cache_fill_wait(), .cache_requests(), .cache_request_lost(), .retired(),
        .data_hit(), .data_miss(), .data_bypass(), .data_refill(), .data_writeback(), .data_fill_wait(),
        .data_writeback_fault(cache_write_fault), .data_fence_active(),
        .data_hit_under_refill(), .data_hit_under_writeback()
`ifdef LIZARD_DCACHE_WB_QUEUE
        , .line_write_valid(ddr_write_valid), .line_write_ready(ddr_write_ready),
        .line_write_done(ddr_write_done), .line_write_failed(ddr_write_failed),
        .line_write_address(dcache_write_address), .line_write_data(ddr_write_data)
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
        , .line_read_valid(ddr_read_valid), .line_read_ready(ddr_read_ready),
        .line_read_done(ddr_read_done), .line_read_failed(ddr_read_failed),
        .line_read_address(dcache_read_address), .line_read_data(ddr_read_data)
`endif
`ifdef VERILATOR
        , .disable_core_turnover(1'b0), .inspect_address(23'b0), .inspect_byte(),
        .live_loads(), .data_request_accepted()
`endif
    );

    localparam [3:0] READ=0, WRITE=1, READ_LINE=2, WRITE_LINE=3;
    localparam [3:0] IDLE=0, DECODE=1, READ_CMD=2, READ_WAIT=3, READ_REPLY=4,
                     WRITE_COLLECT=5, WRITE_CMD=6, WRITE_WAIT=7, SCALAR_REPLY=8;
    reg [3:0] state;
    reg [135:0] current;
    reg is_data;
    reg [2:0] beat;
    reg [511:0] line_data, wad_line;
    reg [16:0] wad_tag;
    reg wad_valid;
    reg [63:0] scalar;
    reg [1:0] status;
    wire [3:0] op = current[135:132];
    wire [63:0] addr = current[130:67];
    wire [2:0] size = current[66:64];
    wire [63:0] word = current[63:0];
    wire wad_read = op == READ && addr >= 64'h10000000 && addr < 64'h10800000;
    wire cache_line = op == READ_LINE || op == WRITE_LINE;
    wire in_ram = addr[63:23] == 0;
    localparam integer USEC_BITS = $clog2(CLOCK_MHZ);
    reg [USEC_BITS-1:0] usec_tick;
    reg [47:0] usec;

    // A method call is asserted only after its ready input has been offered.
    // Alternate the offered port if it has no request, without basing ready on call.
    reg offer_data;
    assign mem_ready[0] = state == IDLE && !offer_data;
    assign mem_ready[1] = (state == IDLE && offer_data) || state == WRITE_COLLECT;
    wire reply_valid = state == READ_REPLY || state == SCALAR_REPLY;
    assign mem_reply_ready = reply_valid ? (is_data ? 2'b10 : 2'b01) : 2'b00;
    wire reply_taken = mem_take[is_data];
    assign response = {op, current[131], 2'b0, status, size,
                       state == READ_REPLY ? line_data[{beat, 6'b0} +: 64] : scalar};

    wire mmio_write = state == DECODE && op == WRITE && !video_busy;
    assign pixels_we = mmio_write && addr[63:16] == 48'h2001;
    assign palette_we = mmio_write && addr[63:10] == (64'h20020000 >> 10);
    assign present = mmio_write && addr == 64'h20000010;
    assign pixels_addr = addr[15:3];
    assign palette_addr = addr[9:2];
    assign video_wdata = word;
    assign command = (state == READ_CMD || state == WRITE_CMD) && ready;
    assign write = state == WRITE_CMD;

    function automatic [63:0] read_scalar(input [511:0] value, input [5:0] offset);
        reg [63:0] aligned_word;
        begin
            aligned_word = value[{offset[5:3], 6'b0} +: 64];
            read_scalar = aligned_word >> {offset[2:0], 3'b0};
        end
    endfunction

    always @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            offer_data <= 0;
            wad_valid <= 0;
            core_error <= 0;
            usec_tick <= 0;
            usec <= 0;
        end else begin
            if (usec_tick == USEC_BITS'(CLOCK_MHZ-1)) begin
                usec <= usec + 1'b1;
                usec_tick <= 0;
            end else
                usec_tick <= usec_tick + 1'b1;
            if (cache_write_fault ||
                (debug_valid && (debug_data[63:60] == 4'hf || debug_data[63:56] == 8'hef)))
                core_error <= 1;
            case (state)
                IDLE: begin
                    offer_data <= !offer_data;
                    if (mem_call[offer_data]) begin
                        is_data <= offer_data;
                        current <= request[offer_data];
                        state <= DECODE;
                    end
                end
                DECODE: begin
                    status <= 0;
                    scalar <= 0;
                    beat <= 0;
                    if (cache_line && in_ram) begin
                        address <= {10'b0, addr[22:6], 6'b0};
                        if (op == WRITE_LINE) begin
                            write_data[63:0] <= word;
                            beat <= 1;
                            state <= WRITE_COLLECT;
                        end else
                            state <= READ_CMD;
                    end else if (wad_read) begin
                        if (wad_valid && wad_tag == addr[22:6]) begin
                            scalar <= read_scalar(wad_line, addr[5:0]);
                            state <= SCALAR_REPLY;
                        end else begin
                            address <= 33'h800000 + {10'b0, addr[22:6], 6'b0};
                            state <= READ_CMD;
                        end
                    end else if (op == READ) begin
                        case (addr)
                            64'h20000000: scalar <= {56'b0, buttons};
                            64'h20000008: scalar <= {16'b0, usec};
                            64'h20000010: scalar <= {63'b0, video_busy};
                            default: status <= 2'd1;
                        endcase
                        state <= SCALAR_REPLY;
                    end else if (op != WRITE || !(addr[63:16] == 48'h2001 ||
                                 addr[63:10] == (64'h20020000 >> 10) || addr == 64'h20000010)) begin
                        status <= 2'd1;
                        state <= SCALAR_REPLY;
                    end else if (!video_busy)
                        state <= SCALAR_REPLY;
                end
                READ_CMD: if (command) state <= READ_WAIT;
                READ_WAIT: if (done) begin
                    status <= failed ? 2'd1 : 2'd0;
                    if (wad_read) begin
                        wad_line <= read_data;
                        wad_tag <= addr[22:6];
                        wad_valid <= !failed;
                        scalar <= read_scalar(read_data, addr[5:0]);
                        state <= SCALAR_REPLY;
                    end else begin
                        line_data <= read_data;
                        state <= READ_REPLY;
                    end
                end
                READ_REPLY: if (reply_taken) begin
                    beat <= beat + 1'b1;
                    if ((&beat) || status != 0)
                        state <= IDLE;
                end
                WRITE_COLLECT: if (mem_call[1]) begin
                    write_data[{beat, 6'b0} +: 64] <= request[1][63:0];
                    beat <= beat + 1'b1;
                    if (&beat)
                        state <= WRITE_CMD;
                end
                WRITE_CMD: if (command) state <= WRITE_WAIT;
                WRITE_WAIT: if (done) begin
                    status <= failed ? 2'd1 : 2'd0;
                    state <= SCALAR_REPLY;
                end
                SCALAR_REPLY: if (reply_taken) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
