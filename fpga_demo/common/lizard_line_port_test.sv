module lizard_line_port_test;
    reg clk=0;
    always #5 clk=~clk;
    reg reset=1;
    reg cache_call=0, cache_take=0;
    reg [135:0] cache_request=0;
    wire cache_ready, cache_reply_ready, memory_call, memory_take;
    wire [135:0] memory_request;
    wire [75:0] cache_reply;
    reg memory_ready=0, memory_reply_ready=0;
    reg [75:0] memory_reply=0;
    lizard_line_port dut (.*);

    task automatic send(
        input [3:0] op, expected_op, input [63:0] address, data,
        input bit issue_memory
    );
        @(negedge clk);
        cache_request={op, 1'b0, address, 3'b0, data};
        #1;
        assert(cache_ready);
        cache_call=1;
        #1;
        assert(memory_call == issue_memory);
        if (issue_memory)
            assert(memory_request == {expected_op, cache_request[131:0]});
        @(negedge clk);
        cache_call=0;
    endtask

    task automatic take(
        input [3:0] op, input [63:0] expected_data,
        input bit downstream, input [1:0] status=0
    );
        @(negedge clk);
        #1;
        assert(cache_reply_ready);
        assert(cache_reply == {op, 3'b0, status, 3'b0, expected_data});
        assert(!memory_take);
        cache_take=1;
        #1;
        assert(memory_take == downstream);
        @(negedge clk);
        cache_take=0;
        memory_reply_ready=0;
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset=0;
        #1;
        assert(!cache_ready);
        memory_ready=1;
        for (int i=0;i<8;i++) begin
            send(0,2,64'h200 + 8*64'(i),0,i==0);
            memory_reply={4'd2,8'b0,64'(i+17)};
            memory_reply_ready=1;
            take(0,64'(i+17),1);
        end
        for (int i=0;i<8;i++) begin
            send(1,i==0 ? 4'd3 : 4'd4,64'h400 + 8*64'(i),64'(i+41),1);
            if (i!=7)
                take(1,0,0);
        end
        #1;
        assert(!cache_reply_ready);
        memory_reply={4'd3,72'b0};
        memory_reply_ready=1;
        take(1,0,1);

        send(0,2,64'h800,0,1);
        memory_reply={4'd2,3'b0,2'd2,3'b0,64'b0};
        memory_reply_ready=1;
        take(0,0,1,2);
        send(0,0,64'h10000000,0,1);
        memory_reply=76'd52;
        memory_reply_ready=1;
        take(0,52,1);
        $display("PASS: line read, streamed line write, held reply, error, and scalar bypass");
        $finish;
    end
endmodule
