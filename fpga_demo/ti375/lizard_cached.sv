module lizard_cached #(
    parameter integer BTB_INDEX_BITS = 6,
    parameter integer ICACHE_INDEX_BITS = 10,
    parameter [1:0] DATA_PIPE = 2'b00,
    parameter bit ADDRESS_PIPE = 0,
    parameter integer DCACHE_INDEX_BITS = 9,
    parameter bit STORE_ACK_PIPE = 0,
    parameter integer DIRECTION_INDEX_BITS = 0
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

    , input wire ideal_i_enable
    , input wire ideal_i_ready
    , output wire ideal_i_send
    , output wire [135:0] ideal_i_request
    , input wire ideal_i_reply_valid
    , input wire [75:0] ideal_i_reply
    , output wire ideal_i_take
    , input wire ideal_d_enable
    , input wire split_data_enable, split_load_ready, split_store_ready
    , output wire split_load_call, split_store_call
    , output wire [135:0] split_load_request, split_store_request
    , output wire model_fence_request
    , input wire model_fence_done
    , input wire ideal_d_ready
    , output wire ideal_d_send
    , output wire [135:0] ideal_d_request
    , input wire ideal_d_reply_valid
    , input wire [75:0] ideal_d_reply
    , output wire ideal_d_take
    , input wire oracle_enable
    , input wire [63:0] oracle_target
    , output wire [63:0] oracle_pc
    , output wire [31:0] oracle_inst
    , output wire oracle_accept, oracle_flush
`endif
`ifdef LIZARD_DCACHE_WB_QUEUE
    , output wire line_write_valid,
    input wire line_write_ready, line_write_done, line_write_failed,
    output wire [22:0] line_write_address,
    output wire [511:0] line_write_data
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
    , output wire line_read_valid,
    input wire line_read_ready, line_read_done, line_read_failed,
    output wire [22:0] line_read_address,
    input wire [511:0] line_read_data
`endif
);
`ifndef VERILATOR
    wire split_load_call, split_store_call;
    wire [135:0] split_load_request, split_store_request;
    wire ideal_i_enable = 1'b0, ideal_i_ready = 1'b0, ideal_i_reply_valid = 1'b0;
    wire [75:0] ideal_i_reply = 76'b0;
    wire ideal_i_send, ideal_i_take;
    wire [135:0] ideal_i_request;
    wire oracle_enable = 1'b0;
    wire [63:0] oracle_target = 64'b0;
    wire [63:0] oracle_pc;
    wire [31:0] oracle_inst;
    wire oracle_accept, oracle_flush;
`endif
    wire real_load_ready, real_store_ready;
`ifdef LIZARD_SPECULATIVE_LOAD_WAKEUP
    wire load_hint_admit, load_hint_valid;
    wire [1:0] load_hint_tag;
`endif
    wire fetch_call, fetch_ready, fetch_response_call, fetch_response_ready;
    wire [135:0] fetch_request;
    wire [75:0] fetch_response;
    wire invalidate;
    wire data_call, data_ready, data_response_call, data_response_ready;
    wire [135:0] data_request;
    wire [75:0] data_response;
`ifdef LIZARD_SPLIT_DATA_PORTS
    wire store_ack_call, store_ack_ready;
`endif
    wire fence_request, fence_done;
    wire cache_request_call, cache_request_ready, cache_fence_request;
    wire cache_response_call, cache_response_ready;
    wire [135:0] cache_request;
    wire [75:0] cache_response;

    assign cache_requests = fetch_call && fetch_ready;
    assign cache_request_lost = !reset && fetch_call && !fetch_ready;
    assign data_fence_active = fence_request && !fence_done;
`ifdef VERILATOR
`ifdef LIZARD_NATIVE
    assign live_loads = cpu.live_loads;
`else
    assign live_loads = 3'($countones(cpu.mem.pending));
`endif
    assign data_request_accepted = data_call && data_ready;
    wire core_turnover = !disable_core_turnover;
`else
    wire core_turnover = 1'b1;
`endif

`ifdef LIZARD_NATIVE
    proc cpu (
`ifdef LIZARD_SPECULATIVE_LOAD_WAKEUP
        .cache_load_hint_admit(load_hint_admit), .cache_load_hint_valid(load_hint_valid),
        .cache_load_hint_tag(load_hint_tag),
`endif
`ifdef LIZARD_DUAL_RETIRE
        .enable_dual_retire(1'b1),
`endif
`ifdef LIZARD_SPLIT_DATA_PORTS
        .mb_send_load_call(split_load_call), .mb_send_load_msg(split_load_request),
        .mb_send_load_rdy(real_load_ready),
        .mb_send_store_call(split_store_call), .mb_send_store_msg(split_store_request),
        .mb_send_store_rdy(real_store_ready),
`else
        .split_data_enable(1'b1),
        .split_load_ready(real_load_ready),
        .split_store_ready(real_store_ready),
        .split_load_call(split_load_call),
        .split_store_call(split_store_call),
        .split_load_request(split_load_request),
        .split_store_request(split_store_request),
`endif
        .oracle_enable(oracle_enable),
        .oracle_target(oracle_target),
        .oracle_pc(oracle_pc),
        .oracle_inst(oracle_inst),
        .oracle_accept(oracle_accept),
        .oracle_flush(oracle_flush),
`else
    proc #(.BTB_INDEX_BITS(BTB_INDEX_BITS), .ADDRESS_PIPE(ADDRESS_PIPE),
           .DIRECTION_INDEX_BITS(DIRECTION_INDEX_BITS)) cpu (
`endif
        .clk(clk), .reset(reset),
        .db_recv_call(db_recv_call), .db_recv_msg(db_recv_msg), .db_recv_rdy(db_recv_rdy),
        .db_send_call(db_send_call), .db_send_msg(db_send_msg), .db_send_rdy(db_send_rdy),
        .mb_send_0_call(fetch_call), .mb_send_0_msg(fetch_request), .mb_send_0_rdy(fetch_ready),
        .mb_recv_0_call(fetch_response_call), .mb_recv_0_msg(fetch_response), .mb_recv_0_rdy(fetch_response_ready),
`ifdef LIZARD_SPLIT_DATA_PORTS
        .mb_recv_load_call(data_response_call), .mb_recv_load_msg(data_response),
        .mb_recv_load_rdy(data_response_ready),
        .mb_recv_store_call(store_ack_call), .mb_recv_store_rdy(store_ack_ready),
`else
        .mb_send_1_call(data_call), .mb_send_1_msg(data_request), .mb_send_1_rdy(data_ready),
        .mb_recv_1_call(data_response_call), .mb_recv_1_msg(data_response), .mb_recv_1_rdy(data_response_ready),
`endif
        .instruction_invalidate(invalidate), .retired(retired),
        .data_fence_request(fence_request), .data_fence_done(fence_done), .core_turnover(core_turnover)
`ifdef VERILATOR
        , .live_loads()
`endif
    );

    wire icache_ready, icache_reply_valid;
    wire [75:0] icache_reply;
    assign fetch_ready = ideal_i_enable ? ideal_i_ready : icache_ready;
    assign fetch_response_ready = ideal_i_enable ? ideal_i_reply_valid : icache_reply_valid;
    assign fetch_response = ideal_i_enable ? ideal_i_reply : icache_reply;
    assign ideal_i_send = ideal_i_enable && fetch_call && ideal_i_ready;
    assign ideal_i_request = fetch_request;
    assign ideal_i_take = ideal_i_enable && fetch_response_call && ideal_i_reply_valid;

    lizard_icache #(.INDEX_BITS(ICACHE_INDEX_BITS)) icache (
        .clk(clk), .reset(reset), .invalidate(invalidate),
        .request_call(fetch_call && !ideal_i_enable), .request_ready(icache_ready), .request(fetch_request),
        .response_call(fetch_response_call && !ideal_i_enable), .response_ready(icache_reply_valid), .response(icache_reply),
        .refill_call(mb_send_0_call), .refill_ready(mb_send_0_rdy), .refill_request(mb_send_0_msg),
        .refill_response_call(mb_recv_0_call), .refill_response_ready(mb_recv_0_rdy), .refill_response(mb_recv_0_msg),
        .cache_hit(cache_hit), .cache_miss(cache_miss), .cache_fill_wait(cache_fill_wait)
    );

    assign cache_request_call = split_load_call || split_store_call;
    assign cache_request_ready = 1'b1;
    assign cache_request = split_load_call ? split_load_request : split_store_request;
    assign cache_fence_request = fence_request;
`ifdef LIZARD_SPLIT_DATA_PORTS
    assign data_call = cache_request_call;
    assign data_request = cache_request;
    assign data_ready = split_load_call ? real_load_ready : real_store_ready;
`else
    assign data_ready = real_store_ready;
`endif
    assign cache_response_call = data_response_call;
    assign cache_response_ready = data_response_ready;
    assign cache_response = data_response;

`ifdef VERILATOR
    assign model_fence_request = 1'b0;
    assign ideal_d_send = 1'b0;
    assign ideal_d_request = 0;
    assign ideal_d_take = 1'b0;
`endif
    lizard_dcache #(.INDEX_BITS(DCACHE_INDEX_BITS)) dcache (
        .clk(clk), .reset(reset), .fence_request(cache_fence_request), .fence_done(fence_done),
        .load_call(split_load_call), .load_ready(real_load_ready), .load_request(split_load_request),
        .store_call(split_store_call), .store_ready(real_store_ready), .store_request(split_store_request),
        .response_call(data_response_call), .response_ready(data_response_ready), .response(data_response),
`ifdef LIZARD_SPECULATIVE_LOAD_WAKEUP
        .load_hint_admit(load_hint_admit), .load_hint_valid(load_hint_valid),
        .load_hint_tag(load_hint_tag),
`endif
`ifdef LIZARD_SPLIT_DATA_PORTS
        .store_ack_call(store_ack_call), .store_ack_ready(store_ack_ready),
`endif
        .memory_call(mb_send_1_call), .memory_ready(mb_send_1_rdy), .memory_request(mb_send_1_msg),
        .memory_response_call(mb_recv_1_call), .memory_response_ready(mb_recv_1_rdy),
        .memory_response(mb_recv_1_msg), .cache_hit(data_hit), .cache_miss(data_miss),
        .cache_bypass(data_bypass), .cache_refill(data_refill), .cache_writeback(data_writeback),
        .cache_fill_wait(data_fill_wait), .writeback_fault(data_writeback_fault),
        .hit_under_refill(data_hit_under_refill), .hit_under_writeback(data_hit_under_writeback)
`ifdef LIZARD_DCACHE_WB_QUEUE
        , .line_write_valid(line_write_valid), .line_write_ready(line_write_ready),
        .line_write_done(line_write_done), .line_write_failed(line_write_failed),
        .line_write_address(line_write_address), .line_write_data(line_write_data)
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
        , .line_read_valid(line_read_valid), .line_read_ready(line_read_ready),
        .line_read_done(line_read_done), .line_read_failed(line_read_failed),
        .line_read_address(line_read_address), .line_read_data(line_read_data)
`endif
`ifdef VERILATOR
        , .inspect_address(inspect_address), .inspect_byte(inspect_byte)
`endif
    );
endmodule
