module lizard_cached #(
    parameter integer BTB_INDEX_BITS = 6,
    parameter integer ICACHE_INDEX_BITS = 10,
    parameter [1:0] DATA_PIPE = 2'b00,
    parameter bit ADDRESS_PIPE = 0,
    parameter integer DCACHE_INDEX_BITS = 8,
    parameter bit STORE_ACK_PIPE = 0,
    parameter integer DIRECTION_INDEX_BITS = 0,
    parameter bit ICACHE_FREE_RUN_READ = 0,
    parameter bit DATA_SKID = 0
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
`else
    proc #(.BTB_INDEX_BITS(BTB_INDEX_BITS), .ADDRESS_PIPE(ADDRESS_PIPE),
           .DIRECTION_INDEX_BITS(DIRECTION_INDEX_BITS)) cpu (
`endif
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

    lizard_icache #(.INDEX_BITS(ICACHE_INDEX_BITS), .FREE_RUN_READ(ICACHE_FREE_RUN_READ)) icache (
        .clk(clk), .reset(reset), .invalidate(invalidate),
        .request_call(fetch_call), .request_ready(fetch_ready), .request(fetch_request),
        .response_call(fetch_response_call), .response_ready(fetch_response_ready), .response(fetch_response),
        .refill_call(mb_send_0_call), .refill_ready(mb_send_0_rdy), .refill_request(mb_send_0_msg),
        .refill_response_call(mb_recv_0_call), .refill_response_ready(mb_recv_0_rdy), .refill_response(mb_recv_0_msg),
        .cache_hit(cache_hit), .cache_miss(cache_miss), .cache_fill_wait(cache_fill_wait)
    );

    if (DATA_SKID) begin : skid_request
        reg pending;
        reg [135:0] payload;
        wire forward = data_call && data_ready;

        // Pass an unblocked request through on the same cycle. Save one
        // request when the cache stalls so its ready path ends here.
        assign data_ready = !pending && !fence_request && !data_writeback_fault;
        assign cache_request = pending ? payload : data_request;
        assign cache_request_call = cache_request_ready && (pending || forward);
        assign cache_fence_request = fence_request && !pending;

        always @(posedge clk) begin
            if (reset) begin
                pending <= 0;
            end else if (pending) begin
                if (cache_request_call)
                    pending <= 0;
            end else if (forward && !cache_request_call) begin
                pending <= 1;
                payload <= data_request;
            end
        end
    end else if (DATA_PIPE[0]) begin : pipe_request
        wire space, pending;
        assign data_ready = space && !fence_request && !data_writeback_fault;
        assign cache_request_call = pending && cache_request_ready;
        // Older committed stores may still be buffered when FENCE reaches
        // the head of the ROB. Drain them before starting the cache scan.
        assign cache_fence_request = fence_request && !pending;
        lizard_data_fifo #(.WIDTH(136)) requests (
            .clk(clk), .reset(reset), .push(data_call && data_ready),
            .input_data(data_request), .space(space),
            .pop(cache_request_call), .output_data(cache_request), .pending(pending)
        );
    end else begin : direct_request
        assign data_ready = cache_request_ready;
        assign cache_request_call = data_call;
        assign cache_request = data_request;
        assign cache_fence_request = fence_request;
    end

    if (DATA_PIPE[1]) begin : pipe_response
        wire space;
        assign cache_response_call = cache_response_ready && space;
        lizard_data_fifo #(.WIDTH(76)) responses (
            .clk(clk), .reset(reset), .push(cache_response_call),
            .input_data(cache_response), .space(space),
            .pop(data_response_call), .output_data(data_response), .pending(data_response_ready)
        );
    end else if (STORE_ACK_PIPE) begin : pipe_store_ack
        reg valid;
        reg [74:0] payload;
        wire store_reply = cache_response[72];
        wire take_store_reply = cache_response_ready && store_reply && !valid;
        assign cache_response_call = take_store_reply ||
                                     (!valid && !store_reply && data_response_call);
        assign data_response_ready = valid || (cache_response_ready && !store_reply);
        assign data_response = valid ? {payload[74:72], 1'b1, payload[71:0]} :
                               {cache_response[75:73], 1'b0, cache_response[71:0]};

        always @(posedge clk) begin
            if (reset) begin
                valid <= 0;
            end else if (take_store_reply) begin
                valid <= 1;
                payload <= {cache_response[75:73], cache_response[71:0]};
            end else if (valid && data_response_call) begin
                valid <= 0;
            end
        end
    end else begin : direct_response
        assign cache_response_call = data_response_call;
        assign data_response_ready = cache_response_ready;
        assign data_response = cache_response;
    end

    lizard_dcache #(.INDEX_BITS(DCACHE_INDEX_BITS)) dcache (
        .clk(clk), .reset(reset), .fence_request(cache_fence_request), .fence_done(fence_done),
        .request_call(cache_request_call), .request_ready(cache_request_ready), .request(cache_request),
        .response_call(cache_response_call), .response_ready(cache_response_ready), .response(cache_response),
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

// Registered data and backpressure. The spare entry absorbs a stall
// without putting the downstream pop signal on the upstream ready path.
module lizard_data_fifo #(parameter integer WIDTH = 1) (
    input wire clk, reset,
    input wire push,
    input wire [WIDTH-1:0] input_data,
    output wire space,
    input wire pop,
    output reg [WIDTH-1:0] output_data,
    output reg pending
);
    reg spare_valid;
    reg [WIDTH-1:0] spare_data;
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
