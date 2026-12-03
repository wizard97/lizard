module cache_test;
    reg clk=0;
    always #5 clk = ~clk;
    reg reset=1, fence_request=0;
    wire fence_done;
    reg load_call=0, store_call=0;
    wire load_ready, store_ready;
    reg [135:0] load_request=0, store_request=0;
    reg response_call=0;
    wire response_ready;
    wire [75:0] response;
    wire memory_call, memory_response_call;
    wire [135:0] memory_request;
    reg memory_response_ready=0;
    reg [75:0] memory_response=0;
    reg [63:0] backing [0:8191];
    reg [135:0] in_flight;
    int delay_cycles=0;
    wire memory_ready = delay_cycles == 0 && !memory_response_ready;
    wire cache_hit, cache_miss, cache_bypass, cache_refill, cache_writeback, cache_fill_wait;
    wire writeback_fault, hit_under_refill, hit_under_writeback;
    reg hold_memory=0;
    int forwarded=0, overlapped_refill=0, overlapped_victim=0, writeback_hit=0;
    wire [8:0] ignored;
    int bypass_refill = 0, fast_hazard = 0;

    lizard_dcache dut(.clk, .reset, .fence_request, .fence_done,
        .load_call, .store_call, .load_ready, .store_ready, .load_request, .store_request,
        .response_call, .response_ready, .response, .memory_call, .memory_ready, .memory_request,
        .memory_response_call, .memory_response_ready, .memory_response,
        .cache_hit, .cache_miss, .cache_bypass, .cache_refill, .cache_writeback, .cache_fill_wait,
        .writeback_fault, .hit_under_refill, .hit_under_writeback,
        .inspect_address(23'b0), .inspect_byte(ignored));

    always @(posedge clk) begin
        if (memory_call) begin
            assert(memory_ready);
            in_flight <= memory_request;
            delay_cycles <= 6;
        end else if (delay_cycles > 1) begin
            delay_cycles <= delay_cycles - 1;
        end else if (delay_cycles == 1 && !hold_memory) begin
            delay_cycles <= 0;
            if (in_flight[132])
                backing[in_flight[82:70]] <= in_flight[63:0];
            memory_response <= {in_flight[135:131], 4'b0, in_flight[66:64],
                                in_flight[132] ? 64'b0 : backing[in_flight[82:70]]};
            memory_response_ready <= 1;
        end else if (memory_response_call) begin
            memory_response_ready <= 0;
        end
        if (!reset) begin
            assert (!writeback_fault);
            if (dut.lp_forward) forwarded <= forwarded + 1;
            if (dut.fast_load && dut.cache_fill_wait)
                bypass_refill <= bypass_refill + 1;
            if (dut.fast_load && dut.replay_fast_load)
                fast_hazard <= fast_hazard + 1;
            if (dut.fill_write && dut.load_array_read && dut.engine_bank == dut.load_array_bank)
                overlapped_refill <= overlapped_refill + 1;
            if (dut.victim_read && dut.store_write && dut.engine_bank == dut.sp_bank)
                overlapped_victim <= overlapped_victim + 1;
            if (hit_under_writeback) writeback_hit <= writeback_hit + 1;
        end
    end

    function automatic [135:0] req(input bit store, input [63:0] address,
        input [2:0] size, input [63:0] data, input [1:0] tag);
        req = {3'b0, store, tag[0], address, size, store ? data : {63'b0, tag[1]}};
    endfunction

    task automatic issue(input bit ld, st, input [135:0] l, s);
        @(negedge clk);
        while ((ld && !load_ready) || (st && !store_ready))
            @(negedge clk);
        load_request = l;
        store_request = s;
        load_call = ld;
        store_call = st;
        @(negedge clk);
        load_call = 0;
        store_call = 0;
    endtask

    task automatic take(input bit store, input [1:0] tag, input [63:0] value, input [1:0] status=0);
        @(negedge clk);
        while (!response_ready)
            @(negedge clk);
        assert (response[68:67] == status && response[72] == store &&
                (store || {response[69], response[71]} == tag) &&
                response[63:0] == value)
            else $fatal(1, "unexpected reply %h store=%b tag=%b data=%h", response, store, tag, value);
        response_call = 1;
        @(negedge clk);
        response_call = 0;
    endtask

    task automatic drain;
        @(negedge clk);
        while (|dut.occupied)
            @(negedge clk);
    endtask

    localparam [63:0] A=64'h1020, B=64'h1220, C=64'h1040, D=64'h9020, U=64'h10e0;
    localparam [63:0] E=A+64'h4000;
    int before_forward;
    reg [75:0] saved_reply;
    initial begin
        for (int i=0; i<8192; i++) backing[i] = 64'hbbaa998877665544 ^ 64'(i);
        repeat (2) @(negedge clk);
        reset = 0;

        issue(1, 0, req(0,A,0,0,0), 0);
        take(0, 0, backing[A>>3]);
        issue(1, 0, req(0,B,0,0,0), 0);
        take(0, 0, backing[B>>3]);
        issue(1, 0, req(0,C,0,0,0), 0);
        take(0, 0, backing[C>>3]);

        // Keep an independent miss outstanding to exercise the queued path.
        hold_memory = 1;
        issue(1, 0, req(0,U,0,0,3), 0);
        wait (dut.state == dut.FILL_RECV && delay_cycles==1);
        // Two older byte stores together cover the whole halfword load.
        before_forward = forwarded;
        issue(0, 1, 0, req(1,A,1,64'h27,0));
        load_request = req(0,A,2,0,1);
        store_request = req(1,A+1,1,64'h59,0);
        load_call = 1;
        store_call = 1;
        @(negedge clk);
        load_call = 0;
        store_call = 0;
        take(1,0,0);
        take(1,0,0);
        take(0,1,64'h5927);
        hold_memory = 0;
        take(0,3,backing[U>>3]);
        drain();
        assert(forwarded > before_forward) else $fatal(1, "no multi-store forwarding");

        // With no older unfinished work, a load probes on admission and
        // directly offers its reply before the next rising edge.
        issue(1, 0, req(0,B,0,0,2), 0);
        assert(dut.ld_probe && dut.hit_reply_live) else $fatal(1, "empty queue did not bypass");
        take(0,2,backing[B>>3]);
        drain();

        issue(1, 0, req(0,B+1,2,0,1), 0);
        take(0,1,0,1);
        drain();

        // A partial older store must finish before the uncovered byte is read.
        before_forward = forwarded;
        issue(1, 1, req(0,A,2,0,2), req(1,A,1,64'h14,0));
        take(1,0,0);
        take(0,2,64'h5914);
        drain();
        assert(forwarded == before_forward) else $fatal(1, "unexpected partial forwarding");

        if (dut.WAYS == 2) begin
            // A and E share a set. Both must bypass in the response cycle.
            issue(1, 0, req(0,E,0,0,0), 0);
            take(0,0,backing[E>>3]);
            drain();
            issue(1, 0, req(0,A,2,0,2), 0);
            assert(dut.hit_reply_live && !dut.ld_hit_way && response[63:0] == 64'h5914)
                else $fatal(1, "way 0 hit added latency or selected the wrong data");
            take(0,2,64'h5914);
            drain();
            issue(1, 0, req(0,E,0,0,3), 0);
            assert(dut.hit_reply_live && dut.ld_hit_way && response[63:0] == backing[E>>3])
                else $fatal(1, "way 1 hit added latency or selected the wrong data");
            take(0,3,backing[E>>3]);
            drain();
        end

        // Hold the first dirty-victim write response until a store probe
        // lines up with the next victim read in the same bank.
        hold_memory = 1;
        issue(1, 0, req(0,D,0,0,1), 0);
        wait (dut.state == dut.WB_RECV && delay_cycles==1);
        issue(1, 1, req(0,C,0,0,2), req(1,B,0,64'h4243444546474849,0));
        hold_memory = 0;
        take(1,0,0);
        take(0,2,backing[C>>3]);
        take(0,1,backing[D>>3]);
        drain();
        assert (writeback_hit != 0) else $fatal(1, "miss blocked independent hit");
        assert (overlapped_victim != 0) else $fatal(1, "no same-bank store during victim read");
        assert (backing[A>>3][15:0] == 16'h5914);

        // B remains in the same bank as A/D. Let the refill and B's read
        // use opposite ports, then exercise backpressure on B's reply.
        @(negedge clk);
        hold_memory = 1;
        issue(1, 0, req(0,A,0,0,1), 0);
        wait (dut.state == dut.FILL_RECV && delay_cycles==1);
        @(negedge clk);
        hold_memory = 0;
        @(negedge clk);
        load_request = req(0,B,0,0,2);
        load_call = 1;
        @(negedge clk);
        load_call = 0;
        wait (response_ready);
        @(negedge clk);
        saved_reply = response;
        repeat(3) begin
            @(negedge clk);
            assert(response_ready && response == saved_reply);
        end
        take(0,2,64'h4243444546474849);
        take(0,1,backing[A>>3]);
        drain();
        assert (overlapped_refill != 0) else $fatal(1, "no same-bank load during refill write");
        assert (bypass_refill != 0) else $fatal(1, "no admission-time load probe during refill");

        // A load admitted after an older pending store can probe, but
        // must never expose stale data from that probe.
        issue(0, 1, 0, req(1,C,1,64'h87,0));
        load_request = req(0,C,1,0,1);
        load_call = 1;
        @(negedge clk);
        load_call = 0;
        take(1,0,0);
        take(0,1,64'h87);
        drain();
        assert(fast_hazard != 0) else $fatal(1, "no store-hazard replay");

        if (dut.WAYS == 2) begin
            // D and A now occupy both ways at the same index.
            issue(0, 1, 0, req(1,D,0,64'hdeed,0));
            take(1,0,0);
            drain();
            issue(0, 1, 0, req(1,A,0,64'hfeed,0));
            take(1,0,0);
            drain();
        end
        @(negedge clk);
        fence_request=1;
        wait(fence_done);
        @(negedge clk);
        assert(backing[B>>3] == 64'h4243444546474849);
        if (dut.WAYS == 2)
            assert(backing[A>>3] == 64'hfeed && backing[D>>3] == 64'hdeed)
                else $fatal(1, "fence did not write back both dirty ways");
        fence_request=0;
        $display("PASS: forwarding, dependency wait, same-bank port overlap, held replies, fence (%0d ways)", dut.WAYS);
        $finish;
    end
    initial begin
        #120000;
        $fatal(1, "timeout");
    end
endmodule
