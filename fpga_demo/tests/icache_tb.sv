// Both caches see the same request, memory response and backpressure each cycle.
module tb;
    `include "mem_msg.svh"

    localparam int OUT_OF_RANGE_BIT = 60;
    logic clk = 0, reset = 1, invalidate, request_call, response_call;
    request_t request;
    logic refill_ready, refill_response_ready = 0;
    response_t refill_response;
    wire request_ready, response_ready, refill_call, refill_response_call;
    wire cache_hit, cache_miss, cache_fill_wait;
    wire response_t response;
    wire request_t refill_request;
    checked_cache pair(.*);
    int hits = 0, misses = 0, errors = 0, replies = 0, canceled = 0;
    initial begin
        for (int cycle=0; cycle<40000; cycle++) begin
            reset = cycle < 3;
            // Force epoch wrap, then invalidate while lines are being filled.
            invalidate = (cycle >= 800 && cycle < 1055) || cycle % 431 == 0;
            request_call = $urandom_range(3) != 0;
            response_call = $urandom_range(4) != 0;
            refill_ready = $urandom_range(3) != 0;
            #1;
            if (request_ready && request_call) begin
                // Conflict in one set, including a fifth tag and both word halves.
                request = {4'b0, 1'($urandom), 64'($urandom_range(5))*65536 +
                           64'($urandom_range(3))*4, 3'd4, 64'b0};
                if (replies % 37 == 1) request.addr[0] = 1;
                if (replies % 37 == 2) request.addr[OUT_OF_RANGE_BIT] = 1;
            end
            #1;
            if (cache_hit) hits++;
            if (cache_miss) misses++;
            if (invalidate && cache_fill_wait) canceled++;
            if (response_ready && response_call) begin
                replies++;
                if (response.status != 0) errors++;
            end
            clk = 1;
            #1;
            clk = 0;
            #1;
        end
        assert (hits > 100 && misses > 100 && errors > 10 && canceled > 0);
        $display("PASS I-cache hits=%0d misses=%0d errors=%0d invalidations during fill=%0d",
                 hits, misses, errors, canceled);
        $finish;
    end
    always @(posedge clk) begin
        if (refill_response_call) refill_response_ready <= 0;
        if (refill_call) begin
            assert (!refill_response_ready);
            refill_response_ready <= 1;
            refill_response <= {7'b0, $urandom_range(79) == 0 ? 2'd2 : 2'd0, 3'b0,
                                refill_request.addr[31:0] ^ 32'h12345678, refill_request.addr[31:0]};
        end
    end
endmodule
