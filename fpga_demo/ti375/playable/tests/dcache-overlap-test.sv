module dcache_overlap_test;
    reg clk=0, reset=1;
    always #5 clk=~clk;
    reg fence_request=0, load_call=0, store_call=0, response_call=0;
    reg [135:0] load_request=0, store_request=0;
    wire fence_done, load_ready, store_ready, response_ready;
    wire [75:0] response;
`ifdef LIZARD_SPLIT_DATA_PORTS
    reg store_ack_call=0;
    wire store_ack_ready;
`endif
    wire memory_call, memory_response_call, writeback_fault;
    wire [135:0] memory_request;
    wire line_write_valid, line_read_valid;
    reg line_write_done=0, line_read_done=0;
    wire [22:0] line_write_address, line_read_address;
    wire [511:0] line_write_data;
    reg [511:0] line_read_data;
    reg [63:0] backing [0:4095];
    reg primary_busy=0, write_busy=0, side_busy=0;
    reg hold_write=0, hold_primary=0;
    reg [22:0] primary_address=0, victim_address=0, side_address=0;
    reg [511:0] victim;
    reg [2:0] read_word=0;
    int read_wait=0, write_wait=0, side_wait=0;
    int overlapping_reads=0, side_reads=0;
    wire memory_ready = !primary_busy;
    wire memory_response_ready = primary_busy && read_wait==0 && !hold_primary;
    wire [11:0] read_index = primary_address[14:3] + 12'(read_word);
    wire [75:0] memory_response = {12'b0, backing[read_index]};
    wire line_write_ready = !write_busy && !line_write_done;
    wire line_read_ready = !side_busy && !line_read_done;

    lizard_dcache #(.INDEX_BITS(9), .WAYS(2)) dut(
        .clk, .reset, .fence_request, .fence_done, .load_call, .store_call, .load_ready, .store_ready,
        .load_request, .store_request, .response_call, .response_ready, .response,
        .memory_call, .memory_ready, .memory_request, .memory_response_call, .memory_response_ready, .memory_response,
        .cache_hit(), .cache_miss(), .cache_bypass(), .cache_refill(), .cache_writeback(), .cache_fill_wait(),
        .writeback_fault, .hit_under_refill(), .hit_under_writeback(),
        .line_write_valid, .line_write_ready, .line_write_done, .line_write_failed(1'b0),
        .line_write_address, .line_write_data, .line_read_valid, .line_read_ready, .line_read_done,
        .line_read_failed(1'b0), .line_read_address, .line_read_data, .inspect_address(23'b0), .inspect_byte()
`ifdef LIZARD_SPLIT_DATA_PORTS
        , .store_ack_call, .store_ack_ready
`endif
    );

    always @(posedge clk) if (!reset) begin
        line_write_done <= 0;
        line_read_done <= 0;
        assert (!writeback_fault);
        if (memory_call) begin
            assert (!primary_busy);
            assert (!(write_busy && memory_request[89:67] == victim_address));
            if (write_busy || (line_write_valid && line_write_ready))
                overlapping_reads <= overlapping_reads + 1;
            primary_busy <= 1;
            primary_address <= memory_request[89:67];
            read_word <= 0;
            read_wait <= 6;
        end else if (read_wait != 0)
            read_wait <= read_wait - 1;
        if (memory_response_call) begin
            assert (memory_response_ready);
            read_word <= read_word + 1'b1;
            if (&read_word) primary_busy <= 0;
        end
        if (line_write_valid && line_write_ready) begin
            write_busy <= 1;
            victim_address <= line_write_address;
            victim <= line_write_data;
            write_wait <= 7;
        end else if (write_busy && write_wait != 0)
            write_wait <= write_wait - 1;
        else if (write_busy && !hold_write) begin
            for (int i=0; i<8; i++)
                backing[int'(victim_address[14:3])+i] <= victim[i*64 +: 64];
            write_busy <= 0;
            line_write_done <= 1;
        end
        if (line_read_valid && line_read_ready) begin
            assert (!(write_busy && line_read_address == victim_address));
            side_busy <= 1;
            side_address <= line_read_address;
            side_wait <= 6;
            side_reads <= side_reads + 1;
        end else if (side_busy && side_wait != 0)
            side_wait <= side_wait - 1;
        else if (side_busy) begin
            for (int i=0; i<8; i++)
                line_read_data[i*64 +: 64] <= backing[int'(side_address[14:3])+i];
            side_busy <= 0;
            line_read_done <= 1;
        end
    end

    task automatic send(input bit store, input [63:0] address, data, input bit tag=0);
        @(negedge clk);
        while (store ? !store_ready : !load_ready) @(negedge clk);
        if (store) begin
            store_request = {3'b0, 1'b1, 1'b0, address, 3'b0, data};
            store_call = 1;
        end else begin
            load_request = {3'b0, 1'b0, tag, address, 3'b0, 64'b0};
            load_call = 1;
        end
        @(negedge clk);
        load_call=0;
        store_call=0;
    endtask

    task automatic take(input bit store, input [63:0] data, input bit tag=0);
        @(negedge clk);
`ifdef LIZARD_SPLIT_DATA_PORTS
        if (store) begin
            while (!store_ack_ready) @(negedge clk);
            store_ack_call=1;
            @(negedge clk);
            store_ack_call=0;
            return;
        end
`endif
        while (!response_ready) @(negedge clk);
        assert (response[68:67]==0 && response[72]==store && response[63:0]==data &&
                (store || response[71]==tag))
            else $fatal(1, "bad response %h, expected data %h", response, data);
        response_call=1;
        @(negedge clk);
        response_call=0;
    endtask


    localparam [63:0] A=64'h1000, B=64'h2000, C=64'h3000, D=64'h4040, E=64'h4080;
    reg [63:0] saved_victim, expected_victim;
    initial begin
        for (int i=0; i<4096; i++) backing[i]=64'hfeed0000+64'(i);
        repeat (2) @(negedge clk);
        reset=0;
        send(1,A,64'h1111);
        take(1,0);
        wait ((|dut.occupied)==0 && dut.idle);
        send(1,B,64'h2222);
        take(1,0);
        wait ((|dut.occupied)==0 && dut.idle);
`ifdef LIZARD_SPLIT_DATA_PORTS
        @(negedge clk);
        assert (load_ready && store_ready);
        store_request = {3'b0, 1'b1, 1'b0, A, 3'b0, 64'h1111};
        load_request = {3'b0, 1'b0, 1'b1, B, 3'b0, 64'b0};
        store_call=1;
        load_call=1;
        @(negedge clk);
        store_call=0;
        load_call=0;
        while (!store_ack_ready || !response_ready) @(negedge clk);
        repeat (3) begin
            @(negedge clk);
            assert (store_ack_ready && response_ready);
            assert (!response[72] && response[71] && response[63:0]==64'h2222);
        end
        store_ack_call=1;
        response_call=1;
        @(negedge clk);
        store_ack_call=0;
        response_call=0;
        assert (!store_ack_ready && !response_ready);
        wait ((|dut.occupied)==0 && dut.idle);
        $display("PASS independent load reply and store acknowledgment");
`endif
        hold_write=1;
        send(0,C,0);
        wait (write_busy);
        saved_victim=64'(victim_address);
        expected_victim=saved_victim==A ? 64'h1111 : 64'h2222;
        send(0,saved_victim,0,1);
        take(0,backing[C>>3]);
        assert (overlapping_reads>0 && write_busy);
        repeat (12) @(negedge clk);
        assert (!response_ready && backing[saved_victim>>3]!=expected_victim);
        hold_write=0;
        take(0,expected_victim,1);
        wait ((|dut.occupied)==0 && dut.idle);

        hold_primary=1;
        send(0,D,0);
        wait (primary_busy);
        send(0,E,0,1);
        wait (side_reads>0);
        hold_primary=0;
        take(0,backing[D>>3]);
        take(0,backing[E>>3],1);
        @(negedge clk);
        fence_request=1;
        wait (fence_done);
        assert (backing[A>>3]==64'h1111 && backing[B>>3]==64'h2222 && !write_busy);
        $display("PASS dirty writeback overlap, same-line alias wait, second miss and fence");
        $finish;
    end
    initial begin
        #50000;
        $fatal(1,"cache overlap test timed out");
    end
endmodule
