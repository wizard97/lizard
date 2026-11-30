`ifndef LIZARD_TI375_ICACHE_INDEX
`define LIZARD_TI375_ICACHE_INDEX 10
`endif
`ifndef LIZARD_TI375_DCACHE_INDEX
`define LIZARD_TI375_DCACHE_INDEX 11
`endif

module lizard_ti375_timing #(
    parameter integer ICACHE_INDEX_BITS = `LIZARD_TI375_ICACHE_INDEX,
    parameter integer DCACHE_INDEX_BITS = `LIZARD_TI375_DCACHE_INDEX
) (
    input wire clk,
    input wire reset_n,
    input wire stimulus,
    output wire monitor
);
    reg [1:0] reset_sync = 2'b00;
    reg [1:0] stimulus_sync;
    wire reset = !reset_sync[1];

    always @(posedge clk) begin
        reset_sync <= {reset_sync[0], reset_n};
        stimulus_sync <= {stimulus_sync[0], stimulus};
    end

    wire [63:0] db_recv_msg;
    wire db_recv_rdy, db_send_rdy;
    wire [75:0] mb_recv_0_msg, mb_recv_1_msg;
    wire mb_recv_0_rdy, mb_recv_1_rdy, mb_send_0_rdy, mb_send_1_rdy;
    wire db_recv_call, db_send_call;
    wire [63:0] db_send_msg;
    wire mb_recv_0_call, mb_recv_1_call, mb_send_0_call, mb_send_1_call;
    wire [135:0] mb_send_0_msg, mb_send_1_msg;
    wire cache_hit, cache_miss, cache_fill_wait, cache_requests, cache_request_lost, retired;
    wire data_hit, data_miss, data_bypass, data_refill, data_writeback, data_fill_wait;
    wire data_writeback_fault, data_fence_active, data_hit_under_refill, data_hit_under_writeback;

    // Drive and observe every core interface through registered endpoints.
    reg [221:0] stimulus_shift;
    assign {db_recv_msg, db_recv_rdy, db_send_rdy, mb_recv_0_msg, mb_recv_0_rdy,
            mb_recv_1_msg, mb_recv_1_rdy, mb_send_0_rdy, mb_send_1_rdy} = stimulus_shift;

    wire [357:0] response = {
        db_recv_call, db_send_call, db_send_msg, mb_recv_0_call, mb_recv_1_call,
        mb_send_0_call, mb_send_0_msg, mb_send_1_call, mb_send_1_msg,
        cache_hit, cache_miss, cache_fill_wait, cache_requests, cache_request_lost, retired,
        data_hit, data_miss, data_bypass, data_refill, data_writeback, data_fill_wait,
        data_writeback_fault, data_fence_active, data_hit_under_refill, data_hit_under_writeback
    };
    reg [357:0] response_shift;
    reg [8:0] cycle;
    assign monitor = response_shift[357];

    always @(posedge clk) begin
        stimulus_shift <= {stimulus_shift[220:0], stimulus_sync[1]};
        if (reset)
            cycle <= 9'd0;
        else
            cycle <= cycle + 9'd1;

        if (cycle == 9'd0)
            response_shift <= response;
        else
            response_shift <= {response_shift[356:0], 1'b0};
    end

    lizard_cached #(
        .ICACHE_INDEX_BITS(ICACHE_INDEX_BITS),
        .DCACHE_INDEX_BITS(DCACHE_INDEX_BITS),
        .DATA_PIPE(2'b01)
    ) core (
        .clk(clk),
        .reset(reset),
        .db_recv_call(db_recv_call),
        .db_recv_msg(db_recv_msg),
        .db_recv_rdy(db_recv_rdy),
        .db_send_call(db_send_call),
        .db_send_msg(db_send_msg),
        .db_send_rdy(db_send_rdy),
        .mb_recv_0_call(mb_recv_0_call),
        .mb_recv_0_msg(mb_recv_0_msg),
        .mb_recv_0_rdy(mb_recv_0_rdy),
        .mb_recv_1_call(mb_recv_1_call),
        .mb_recv_1_msg(mb_recv_1_msg),
        .mb_recv_1_rdy(mb_recv_1_rdy),
        .mb_send_0_call(mb_send_0_call),
        .mb_send_0_msg(mb_send_0_msg),
        .mb_send_0_rdy(mb_send_0_rdy),
        .mb_send_1_call(mb_send_1_call),
        .mb_send_1_msg(mb_send_1_msg),
        .mb_send_1_rdy(mb_send_1_rdy),
        .cache_hit(cache_hit),
        .cache_miss(cache_miss),
        .cache_fill_wait(cache_fill_wait),
        .cache_requests(cache_requests),
        .cache_request_lost(cache_request_lost),
        .retired(retired),
        .data_hit(data_hit),
        .data_miss(data_miss),
        .data_bypass(data_bypass),
        .data_refill(data_refill),
        .data_writeback(data_writeback),
        .data_fill_wait(data_fill_wait),
        .data_writeback_fault(data_writeback_fault),
        .data_fence_active(data_fence_active),
        .data_hit_under_refill(data_hit_under_refill),
        .data_hit_under_writeback(data_hit_under_writeback)
`ifdef VERILATOR
        , .disable_core_turnover(1'b0),
        .inspect_address(23'b0),
        .inspect_byte(),
        .live_loads(),
        .data_request_accepted()
`endif
    );
endmodule
