module icache_test #(
    parameter integer ICACHE_INDEX_BITS = 11
);
    localparam integer CONFLICT_STRIDE = 1 << (ICACHE_INDEX_BITS + 2);
    localparam integer SETS = CONFLICT_STRIDE >> `LIZARD_ICACHE_LINE_BITS;
    reg clk = 0;
    always #1 clk = !clk;
    reg reset = 1, invalidate = 0, request_call = 0;
    reg [135:0] request = 0;
    wire request_ready, response_ready, refill_call, refill_response_call;
    wire [75:0] response;
    wire [135:0] refill_request;
    reg fill_valid = 0;
    reg [75:0] refill_response = 0;
    integer refills = 0;
    reg [31:0] data_generation = 0;

    function automatic [31:0] data_at(input [31:0] address);
        return address ^ 32'h12345678 ^ data_generation;
    endfunction

    lizard_icache #(.INDEX_BITS(ICACHE_INDEX_BITS)) dut (
        .clk(clk), .reset(reset), .invalidate(invalidate),
        .request_call(request_call), .request_ready(request_ready), .request(request),
        .response_call(1'b1), .response_ready(response_ready), .response(response),
        .refill_call(refill_call), .refill_ready(!fill_valid), .refill_request(refill_request),
        .refill_response_call(refill_response_call), .refill_response_ready(fill_valid),
        .refill_response(refill_response), .cache_hit(), .cache_miss(), .cache_fill_wait()
    );

    always @(posedge clk) begin
        if (refill_response_call)
            fill_valid <= 0;
        if (refill_call) begin
            fill_valid <= 1;
            refill_response <= {12'b0, data_at(refill_request[98:67]+4),
                                          data_at(refill_request[98:67])};
            refills <= refills + 1;
        end
    end

    task automatic fetch(input [31:0] address, input bit miss);
        integer begin_refills;
        begin_refills = refills;
        @(negedge clk);
        assert(request_ready) else $fatal(1, "request port not ready");
        request = {5'b0, 32'b0, address, 3'd4, 64'b0};
        request_call = 1;
        @(negedge clk);
        request_call = 0;
        if (!miss)
            assert(response_ready) else $fatal(1, "hit took more than one cycle");
        while (!response_ready)
            @(negedge clk);
        assert(response[31:0] == data_at(address)) else $fatal(1, "fetch data differs");
        assert(refills - begin_refills == (miss ? (1 << (`LIZARD_ICACHE_LINE_BITS-3)) : 0))
            else $fatal(1, "refill count differs");
        @(negedge clk);
    endtask

    task automatic flush();
        @(negedge clk);
        invalidate = 1;
        @(negedge clk);
        invalidate = 0;
    endtask

    task automatic fetch_consecutive(input [31:0] first, second);
        integer begin_refills;
        begin_refills = refills;
        @(negedge clk);
        assert(request_ready) else $fatal(1, "request port not ready");
        request = {5'b0, 32'b0, first, 3'd4, 64'b0};
        request_call = 1;
        @(negedge clk);
        assert(request_ready && response_ready && response[31:0] == data_at(first))
            else $fatal(1, "could not replace the first hit on the next cycle");
        request = {5'b0, 32'b0, second, 3'd4, 64'b0};
        @(negedge clk);
        request_call = 0;
        assert(response_ready && response[31:0] == data_at(second) && refills == begin_refills)
            else $fatal(1, "second consecutive hit differed");
        @(negedge clk);
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset = 0;
        repeat (SETS + 2) @(negedge clk);
        for (int way = 0; way < 4; way++)
            fetch(32'h130 + way * CONFLICT_STRIDE, 1);
        for (int way = 0; way < 4; way++)
            fetch(32'h13c + way * CONFLICT_STRIDE, 0);
        fetch_consecutive(32'h130 + 2 * CONFLICT_STRIDE, 32'h13c + 3 * CONFLICT_STRIDE);
        fetch(32'h130 + 4 * CONFLICT_STRIDE, 1);
        fetch(32'h13c + 4 * CONFLICT_STRIDE, 0);
        fetch(32'h0130, 1);
        flush();
        fetch(32'h130, 1);
        repeat (254) flush();
        data_generation = 32'hfacefeed;
        fetch(32'h130 + CONFLICT_STRIDE, 1);
        fetch(32'h13c + CONFLICT_STRIDE, 0);
        $display("PASS: four-way conflict, replacement, one-cycle hits, invalidation and epoch wrap");
        $finish;
    end

    initial begin
        #100000;
        $fatal(1, "cache test timed out");
    end
endmodule
