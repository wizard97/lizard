module lizard_i9_cached #(
    parameter integer BTB_INDEX_BITS = 6,
    parameter integer ICACHE_INDEX_BITS = 10,
    parameter [1:0] DATA_PIPE = 2'b00,
    parameter bit ADDRESS_PIPE = 0,
    parameter integer DCACHE_INDEX_BITS = 8,
    parameter bit STORE_ACK_PIPE = 0,
    parameter bit USE_PLL_30 = 0
) (
    input wire clk,
    output wire led_n
);
    wire sys_clk;
    wire clock_ready;
    if (USE_PLL_30) begin : pll_clock
        wire pll_locked;
        (* async_reg = "true" *) reg [1:0] lock_sync = 0;
        i9_pll_30 clock_gen (.ref_clk(clk), .sys_clk(sys_clk), .locked(pll_locked));

        // Assert reset on loss of lock and qualify release on the core clock.
        always @(posedge sys_clk or negedge pll_locked)
            if (!pll_locked)
                lock_sync <= 0;
            else
                lock_sync <= {lock_sync[0], 1'b1};
        assign clock_ready = lock_sync[1];
    end else begin : direct_clock
        assign sys_clk = clk;
        assign clock_ready = 1'b1;
    end

    reg [3:0] reset_cycles = 0;
    wire reset = !clock_ready || !(&reset_cycles);
    always @(posedge sys_clk)
        if (!clock_ready)
            reset_cycles <= 0;
        else if (reset)
            reset_cycles <= reset_cycles + 1'b1;

    wire [1:0] request_call;
    wire [1:0] request_ready;
    wire [135:0] request0, request1;
    wire [1:0] response_call;
    wire [1:0] response_ready;
    wire [75:0] response0, response1;
    wire debug_call;
    wire [63:0] debug_value;
    reg smoke_pass;

    assign led_n = !smoke_pass;
    always @(posedge sys_clk)
        if (reset)
            smoke_pass <= 0;
        else if (debug_call)
            smoke_pass <= debug_value == 64'hA5;

    lizard_cached #(.BTB_INDEX_BITS(BTB_INDEX_BITS), .ICACHE_INDEX_BITS(ICACHE_INDEX_BITS),
                    .DATA_PIPE(DATA_PIPE), .ADDRESS_PIPE(ADDRESS_PIPE),
                    .DCACHE_INDEX_BITS(DCACHE_INDEX_BITS), .STORE_ACK_PIPE(STORE_ACK_PIPE)) core (
        .clk(sys_clk), .reset(reset),
        .mb_send_0_call(request_call[0]), .mb_send_0_rdy(request_ready[0]),
        .mb_send_0_msg(request0),
        .mb_recv_0_call(response_call[0]), .mb_recv_0_rdy(response_ready[0]),
        .mb_recv_0_msg(response0),
        .mb_send_1_call(request_call[1]), .mb_send_1_rdy(request_ready[1]),
        .mb_send_1_msg(request1),
        .mb_recv_1_call(response_call[1]), .mb_recv_1_rdy(response_ready[1]),
        .mb_recv_1_msg(response1),
        .db_send_call(debug_call), .db_send_rdy(1'b1), .db_send_msg(debug_value),
        .db_recv_call(), .db_recv_rdy(1'b0), .db_recv_msg(64'b0),
        .cache_hit(), .cache_miss(), .cache_fill_wait(), .cache_requests(),
        .cache_request_lost(), .retired(),
        .data_hit(), .data_miss(), .data_bypass(), .data_refill(), .data_writeback(),
        .data_fill_wait(), .data_writeback_fault(), .data_fence_active(),
        .data_hit_under_refill(), .data_hit_under_writeback()
`ifdef VERILATOR
        , .disable_core_turnover(1'b0), .inspect_address(23'b0), .inspect_byte(),
        .live_loads(), .data_request_accepted()
`endif
    );

    localparam IDLE = 2'd0, ACCESS = 2'd1, REPLY = 2'd2;
    localparam READ = 4'd0, WRITE = 4'd1;
    localparam OK = 2'd0, MISALIGNED = 2'd1, FAULT = 2'd2;

    // On-board smoke-test scratchpad. The instruction-cache refill port
    // reads aligned 64-bit beats and the data port handles subword writes.
    reg [63:0] memory [0:511];
    initial $readmemh("smoke.hex", memory);

    reg fetch_pending;
    reg [63:0] fetch_word;
    reg fetch_opaque;
    reg [1:0] fetch_status;
    wire [63:0] fetch_addr = request0[130:67];
    assign request_ready[0] = !reset && !fetch_pending;
    assign response_ready[0] = fetch_pending;
    assign response0 = {READ, fetch_opaque, 2'b00, fetch_status, 3'd0, fetch_word};
    always @(posedge sys_clk) begin
        if (reset)
            fetch_pending <= 0;
        else if (request_call[0] && request_ready[0]) begin
            fetch_pending <= 1;
            fetch_opaque <= request0[131];
            fetch_status <= (|fetch_addr[63:12]) ? FAULT :
                            (|fetch_addr[2:0]) ? MISALIGNED : OK;
        end else if (response_call[0])
            fetch_pending <= 0;
    end
    always @(posedge sys_clk)
        if (request_call[0] && request_ready[0])
            fetch_word <= memory[fetch_addr[11:3]];

    reg [1:0] data_state;
    reg [135:0] request;
    assign request_ready[1] = !reset && data_state == IDLE;
    assign response_ready[1] = data_state == REPLY;

    wire [3:0] operation = request[135:132];
    wire opaque = request[131];
    wire [63:0] addr = request[130:67];
    wire [2:0] length = request[66:64];
    wire [63:0] payload = request[63:0];
    wire [2:0] offset = addr[2:0];

    reg [7:0] byte_mask;
    always @* begin
        case (length)
            3'd0: byte_mask = 8'hff;  // Zero encodes an eight-byte access.
            3'd1: byte_mask = 8'h01;
            3'd2: byte_mask = 8'h03;
            3'd4: byte_mask = 8'h0f;
            default: byte_mask = 0;
        endcase
    end

    wire [2:0] align_mask = length == 3'd0 ? 3'd7 :
                            length == 3'd4 ? 3'd3 :
                            length == 3'd2 ? 3'd1 : 3'd0;
    wire [1:0] result = (|addr[63:12]) || byte_mask == 0 ||
                        (operation != READ && operation != WRITE) ? FAULT :
                        (|(offset & align_mask)) ? MISALIGNED : OK;

    reg [63:0] data_word;
    wire [7:0] write_mask = byte_mask << offset;
    wire [63:0] aligned_write = payload << {offset, 3'b000};
    wire [63:0] aligned_read = data_word >> {offset, 3'b000};
    wire [63:0] read_value;
    for (genvar lane = 0; lane < 8; lane = lane + 1) begin : bytes
        always @(posedge sys_clk)
            if (data_state == ACCESS && result == OK && operation == WRITE && write_mask[lane])
                memory[addr[11:3]][lane*8 +: 8] <= aligned_write[lane*8 +: 8];
        assign read_value[lane*8 +: 8] = byte_mask[lane] ? aligned_read[lane*8 +: 8] : 8'b0;
    end
    always @(posedge sys_clk)
        if (data_state == ACCESS)
            data_word <= memory[addr[11:3]];

    assign response1 = {operation, opaque, 2'b00, result,
                        operation == READ ? length : 3'b0,
                        operation == READ && result == OK ? read_value : 64'b0};
    always @(posedge sys_clk) begin
        if (reset)
            data_state <= IDLE;
        else begin
            case (data_state)
                IDLE: if (request_call[1] && request_ready[1]) begin
                    request <= request1;
                    data_state <= ACCESS;
                end
                ACCESS: data_state <= REPLY;
                REPLY: if (response_call[1])
                    data_state <= IDLE;
                default: data_state <= IDLE;
            endcase
        end
    end
endmodule
