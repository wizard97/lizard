// Shared processor and PyMTL caches. The generated Ti375 wrapper defines
// LIZARD_LINE_ADDR_BITS for its independent refill and writeback channels.
// The i9 instead arbitrates the CPU methods into one buffered request port.
module lizard_cached (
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
`ifdef LIZARD_LINE_ADDR_BITS
    , output wire line_write_valid,
    input wire line_write_ready, line_write_done, line_write_failed,
    output wire [`LIZARD_LINE_ADDR_BITS-1:0] line_write_address,
    output wire [511:0] line_write_data,
    output wire line_read_valid,
    input wire line_read_ready, line_read_done, line_read_failed,
    output wire [`LIZARD_LINE_ADDR_BITS-1:0] line_read_address,
    input wire [511:0] line_read_data
`endif
);
    wire fetch_call, fetch_ready, fetch_response_call, fetch_response_ready;
    wire [135:0] fetch_request;
    wire [75:0] fetch_response;
    wire invalidate;
    wire load_call, load_ready, store_call, store_ready;
    wire [135:0] load_request, store_request;
    wire load_reply_call, load_reply_ready, store_ack_call, store_ack_ready;
    wire [75:0] load_response;
    wire fence_request, fence_done;

    assign cache_requests = fetch_call && fetch_ready;
    assign cache_request_lost = !reset && fetch_call && !fetch_ready;
    assign data_fence_active = fence_request && !fence_done;

    proc cpu (
        .clk(clk), .reset(reset),
        .db_recv_call(db_recv_call), .db_recv_msg(db_recv_msg), .db_recv_rdy(db_recv_rdy),
        .db_send_call(db_send_call), .db_send_msg(db_send_msg), .db_send_rdy(db_send_rdy),
        .mb_send_0_call(fetch_call), .mb_send_0_msg(fetch_request), .mb_send_0_rdy(fetch_ready),
        .mb_recv_0_call(fetch_response_call), .mb_recv_0_msg(fetch_response), .mb_recv_0_rdy(fetch_response_ready),
        .mb_send_load_call(load_call), .mb_send_load_msg(load_request), .mb_send_load_rdy(load_ready),
        .mb_send_store_call(store_call), .mb_send_store_msg(store_request), .mb_send_store_rdy(store_ready),
        .mb_recv_load_call(load_reply_call), .mb_recv_load_msg(load_response), .mb_recv_load_rdy(load_reply_ready),
        .mb_recv_store_call(store_ack_call), .mb_recv_store_rdy(store_ack_ready),
        .instruction_invalidate(invalidate), .retired(retired), .live_loads(),
        .data_fence_request(fence_request), .data_fence_done(fence_done), .core_turnover(1'b1)
    );

    // I-cache and CPU share a call/ready interface on both boards.
    lizard_icache icache (
        .clk(clk), .reset(reset), .invalidate(invalidate),
        .request_call(fetch_call), .request_ready(fetch_ready), .request(fetch_request),
        .response_call(fetch_response_call), .response_ready(fetch_response_ready), .response(fetch_response),
        .refill_call(mb_send_0_call), .refill_ready(mb_send_0_rdy), .refill_request(mb_send_0_msg),
        .refill_response_call(mb_recv_0_call), .refill_response_ready(mb_recv_0_rdy), .refill_response(mb_recv_0_msg),
        .cache_hit(cache_hit), .cache_miss(cache_miss), .cache_fill_wait(cache_fill_wait)
    );

`ifndef LIZARD_LINE_ADDR_BITS
    // A committed store wins simultaneous requests. The spare FIFO entry
    // breaks the path from cache backpressure to CPU issue. Bypass an empty
    // FIFO only if the D-cache can consume the request this cycle.
    wire space, pending, request_ready, response_ready;
    wire [135:0] queued_request;
    wire [135:0] incoming_request = store_call ? store_request : load_request;
    assign store_ready = space && !fence_request && !data_writeback_fault;
    assign load_ready = store_ready && !store_call;
    wire incoming = (load_call || store_call) && store_ready;
    wire dequeue = pending && request_ready;
    wire bypass = !pending && incoming && request_ready;
    lizard_data_fifo requests (
        .clk(clk), .reset(reset), .push(incoming && !bypass),
        .input_data(incoming_request), .space(space),
        .pop(dequeue), .output_data(queued_request), .pending(pending)
    );

    // A single MemMsg response carries either read data or a store ack.
    localparam [3:0] READ = 0, WRITE = 1;
    wire [3:0] response_op = load_response[75:72];
    assign load_reply_ready = response_ready && response_op == READ;
    assign store_ack_ready = response_ready && response_op == WRITE;
`endif

    lizard_dcache dcache (
        .clk(clk), .reset(reset), .fence_done(fence_done),
`ifdef LIZARD_LINE_ADDR_BITS
        .fence_request(fence_request),
        .load_call(load_call), .load_ready(load_ready), .load_request(load_request),
        .store_call(store_call), .store_ready(store_ready), .store_request(store_request),
        .response_call(load_reply_call), .response_ready(load_reply_ready), .response(load_response),
        .store_ack_call(store_ack_call), .store_ack_ready(store_ack_ready),
        .line_write_valid(line_write_valid), .line_write_ready(line_write_ready),
        .line_write_done(line_write_done), .line_write_failed(line_write_failed),
        .line_write_address(line_write_address), .line_write_data(line_write_data),
        .line_read_valid(line_read_valid), .line_read_ready(line_read_ready),
        .line_read_done(line_read_done), .line_read_failed(line_read_failed),
        .line_read_address(line_read_address), .line_read_data(line_read_data),
`else
        // Drain older stores before allowing the cache to begin a fence.
        .fence_request(fence_request && !pending),
        .request_call(dequeue || bypass), .request_ready(request_ready),
        .request(pending ? queued_request : incoming_request),
        .response_call(load_reply_call || store_ack_call),
        .response_ready(response_ready), .response(load_response),
`endif
        .memory_call(mb_send_1_call), .memory_ready(mb_send_1_rdy), .memory_request(mb_send_1_msg),
        .memory_response_call(mb_recv_1_call), .memory_response_ready(mb_recv_1_rdy),
        .memory_response(mb_recv_1_msg), .cache_hit(data_hit), .cache_miss(data_miss),
        .cache_bypass(data_bypass), .cache_refill(data_refill), .cache_writeback(data_writeback),
        .cache_fill_wait(data_fill_wait), .writeback_fault(data_writeback_fault),
        .hit_under_refill(data_hit_under_refill), .hit_under_writeback(data_hit_under_writeback)
    );
endmodule

`ifndef LIZARD_LINE_ADDR_BITS
// Registered data and backpressure. The spare entry absorbs a stall
// without putting the downstream pop signal on the upstream ready path.
module lizard_data_fifo (
    input wire clk, reset,
    input wire push,
    input wire [135:0] input_data,
    output wire space,
    input wire pop,
    output reg [135:0] output_data,
    output reg pending
);
    reg spare_valid;
    reg [135:0] spare_data;
    assign space = !reset && !spare_valid;

    always @(posedge clk) begin
        if (reset) begin
            pending <= 0;
            spare_valid <= 0;
        end else begin
            if (pop && spare_valid) begin
                output_data <= spare_data;
                spare_valid <= 0;
            end else if (push && (!pending || pop)) begin
                output_data <= input_data;
                pending <= 1;
            end else if (push) begin
                spare_data <= input_data;
                spare_valid <= 1;
            end else if (pop) begin
                pending <= 0;
            end
        end
    end
endmodule
`endif
