module lizard_cached #(
    parameter integer BTB_INDEX_BITS = 6,
    parameter integer ICACHE_INDEX_BITS = 10
) (
    input wire clk,
    input wire reset,
    output wire db_recv_call,
    input wire [63:0] db_recv_msg,
    input wire db_recv_rdy,
    output wire db_send_call,
    output wire [63:0] db_send_msg,
    input wire db_send_rdy,
    output wire mb_recv_0_call,
    input wire [75:0] mb_recv_0_msg,
    input wire mb_recv_0_rdy,
    output wire mb_recv_1_call,
    input wire [75:0] mb_recv_1_msg,
    input wire mb_recv_1_rdy,
    output wire mb_send_0_call,
    output wire [135:0] mb_send_0_msg,
    input wire mb_send_0_rdy,
    output wire mb_send_1_call,
    output wire [135:0] mb_send_1_msg,
    input wire mb_send_1_rdy,
    output wire cache_hit,
    output wire cache_miss,
    output wire cache_fill_wait,
    output wire cache_requests,
    output wire cache_request_lost,
    output wire retired,
    output wire data_hit, data_miss, data_bypass, data_refill,
    output wire data_writeback, data_fill_wait, data_writeback_fault,
    output wire data_fence_active, data_hit_under_refill, data_hit_under_writeback
`ifdef VERILATOR
    , input wire disable_core_turnover,
    input wire [22:0] inspect_address,
    output wire [8:0] inspect_byte,
    output wire [2:0] live_loads,
    output wire data_request_accepted
`endif
);
    wire fetch_call, fetch_ready, fetch_response_call, fetch_response_ready;
    wire [135:0] fetch_request;
    wire [75:0] fetch_response;
    wire invalidate;
    wire data_call, data_ready, data_response_call, data_response_ready;
    wire [135:0] data_request;
    wire [75:0] data_response;
    wire fence_request, fence_done;

    assign cache_requests = fetch_call && fetch_ready;
    assign cache_request_lost = !reset && fetch_call && !fetch_ready;
    assign data_fence_active = fence_request && !fence_done;
`ifdef VERILATOR
    assign live_loads = 3'($countones(cpu.mem.pending));
    assign data_request_accepted = data_call && data_ready;
    wire core_turnover = !disable_core_turnover;
`else
    wire core_turnover = 1'b1;
`endif

    proc #(.BTB_INDEX_BITS(BTB_INDEX_BITS)) cpu (
        .clk(clk), .reset(reset),
        .db_recv_call(db_recv_call), .db_recv_msg(db_recv_msg), .db_recv_rdy(db_recv_rdy),
        .db_send_call(db_send_call), .db_send_msg(db_send_msg), .db_send_rdy(db_send_rdy),
        .mb_send_0_call(fetch_call), .mb_send_0_msg(fetch_request), .mb_send_0_rdy(fetch_ready),
        .mb_recv_0_call(fetch_response_call), .mb_recv_0_msg(fetch_response), .mb_recv_0_rdy(fetch_response_ready),
        .mb_send_1_call(data_call), .mb_send_1_msg(data_request), .mb_send_1_rdy(data_ready),
        .mb_recv_1_call(data_response_call), .mb_recv_1_msg(data_response), .mb_recv_1_rdy(data_response_ready),
        .instruction_invalidate(invalidate), .retired(retired),
        .data_fence_request(fence_request), .data_fence_done(fence_done), .core_turnover(core_turnover)
    );

    lizard_icache #(.INDEX_BITS(ICACHE_INDEX_BITS)) icache (
        .clk(clk), .reset(reset), .invalidate(invalidate),
        .request_call(fetch_call), .request_ready(fetch_ready), .request(fetch_request),
        .response_call(fetch_response_call), .response_ready(fetch_response_ready), .response(fetch_response),
        .refill_call(mb_send_0_call), .refill_ready(mb_send_0_rdy), .refill_request(mb_send_0_msg),
        .refill_response_call(mb_recv_0_call), .refill_response_ready(mb_recv_0_rdy), .refill_response(mb_recv_0_msg),
        .cache_hit(cache_hit), .cache_miss(cache_miss), .cache_fill_wait(cache_fill_wait)
    );

    lizard_dcache dcache (
        .clk(clk), .reset(reset), .fence_request(fence_request), .fence_done(fence_done),
        .request_call(data_call), .request_ready(data_ready), .request(data_request),
        .response_call(data_response_call), .response_ready(data_response_ready), .response(data_response),
        .memory_call(mb_send_1_call), .memory_ready(mb_send_1_rdy), .memory_request(mb_send_1_msg),
        .memory_response_call(mb_recv_1_call), .memory_response_ready(mb_recv_1_rdy),
        .memory_response(mb_recv_1_msg), .cache_hit(data_hit), .cache_miss(data_miss),
        .cache_bypass(data_bypass), .cache_refill(data_refill), .cache_writeback(data_writeback),
        .cache_fill_wait(data_fill_wait), .writeback_fault(data_writeback_fault),
        .hit_under_refill(data_hit_under_refill), .hit_under_writeback(data_hit_under_writeback)
`ifdef VERILATOR
        , .inspect_address(inspect_address), .inspect_byte(inspect_byte)
`endif
    );
endmodule
