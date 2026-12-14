// Run real RV64 code through proc, both caches and a stalled memory model.
module cached_soc_tb;
    `include "mem_msg.svh"
    localparam [3:0] WRITE = 1;
    localparam [63:0] DEVICE = 'h20000000;
    bit clk, reset = 1;
    always #1 clk = !clk;
    int cycle;
    wire debug_valid, fault;
    wire [63:0] debug_value;
    wire [1:0] send, take;
    request_t request [0:1];
    response_t reply [0:1];
    bit [1:0] valid;
    wire [1:0] ready = ~valid & {cycle[1], cycle[0]};
    bit saw_device;

    // Small sparse backing store. Preserve both extra bits of a 25-bit
    // address so a truncated line write cannot appear to succeed.
    logic [63:0] ram [0:32767];
    function automatic [14:0] index_of(input [63:0] addr);
        return {addr[24:23], addr[15:3]};
    endfunction

`ifdef TEST_LINE_BITS
    localparam integer ADDR_BITS = `TEST_LINE_BITS;
    wire [ADDR_BITS-1:0] rd_addr, wr_addr;
    wire [511:0] wr_data;
    logic [511:0] rd_data;
    wire rd_valid, wr_valid;
    bit rd_done, wr_done;
    wire rd_ready = cycle[0] && !rd_done;
    wire wr_ready = cycle[1] && !wr_done;
    logic [2:0] remaining;
    logic [14:0] next_word;
`endif

    lizard_cached dut (
        .clk(clk), .reset(reset),
        .db_recv_msg('0), .db_recv_rdy(1'b0), .db_recv_call(),
        .db_send_msg(debug_value), .db_send_rdy(1'b1), .db_send_call(debug_valid),
        .mb_send_0_call(send[0]), .mb_send_0_rdy(ready[0]), .mb_send_0_msg(request[0]),
        .mb_send_1_call(send[1]), .mb_send_1_rdy(ready[1]), .mb_send_1_msg(request[1]),
        .mb_recv_0_call(take[0]), .mb_recv_0_rdy(valid[0]), .mb_recv_0_msg(reply[0]),
        .mb_recv_1_call(take[1]), .mb_recv_1_rdy(valid[1]), .mb_recv_1_msg(reply[1]),
        .cache_hit(), .cache_miss(), .cache_fill_wait(), .cache_requests(),
        .cache_request_lost(), .retired(), .data_hit(), .data_miss(), .data_bypass(),
        .data_refill(), .data_writeback(), .data_fill_wait(), .data_writeback_fault(fault),
        .data_fence_active(), .data_hit_under_refill(), .data_hit_under_writeback()
`ifdef TEST_LINE_BITS
        , .line_read_valid(rd_valid), .line_read_address(rd_addr), .line_read_data(rd_data),
        .line_read_ready(rd_ready), .line_read_done(rd_done), .line_read_failed(1'b0),
        .line_write_valid(wr_valid), .line_write_address(wr_addr), .line_write_data(wr_data),
        .line_write_ready(wr_ready), .line_write_done(wr_done), .line_write_failed(1'b0)
`endif
    );

    logic [7:0] image [0:4095];
    initial begin
        $readmemh("program.hex", image);
        for (int i = 0; i < 4096; i++) ram[i/8][(i%8)*8 +: 8] = image[i];
        repeat (8) @(negedge clk);
        reset = 0;
    end

    always @(posedge clk) if (!reset) begin
        cycle <= cycle + 1;
        assert (cycle < 50000 && !fault) else $fatal(1, "Timeout or writeback fault");
        assert ((send & ~ready) == 0 && (take & ~valid) == 0);
        for (int p = 0; p < 2; p++) begin
            if (take[p]) valid[p] <= 0;
            if (send[p]) begin
                valid[p] <= 1;
                reply[p] <= {request[p].opcode, request[p].opaque, 4'b0,
                             request[p].length, ram[index_of(request[p].addr)]};
                if (request[p].addr == DEVICE) begin
                    assert (p == 1 && request[p].opcode == READ);
                    saw_device <= 1;
                    reply[p].data <= 'h123;
                end else if (request[p].opcode == WRITE) begin
                    assert (p == 1);
                    ram[index_of(request[p].addr)] <= request[p].data;
                end
            end
        end

`ifdef TEST_LINE_BITS
        // The primary miss consumes eight responses to one request.
        if (send[1] && request[1].addr != DEVICE) begin
            assert (request[1].opcode == READ && request[1].addr[5:0] == 0);
            remaining <= 7;
            next_word <= index_of(request[1].addr) + 1;
        end
        if (take[1] && remaining != 0) begin
            valid[1] <= 1;
            reply[1].data <= ram[next_word];
            next_word <= next_word + 1;
            remaining <= remaining - 1'b1;
        end

        // Secondary fills and dirty writebacks use independent line ports.
        rd_done <= rd_valid && rd_ready;
        wr_done <= wr_valid && wr_ready;
        for (int i = 0; i < 8; i++) begin
            if (rd_valid && rd_ready)
                rd_data[i*64 +: 64] <= ram[index_of(64'(rd_addr)) + 15'(i)];
            if (wr_valid && wr_ready)
                ram[index_of(64'(wr_addr)) + 15'(i)] <= wr_data[i*64 +: 64];
        end
`endif
        if (debug_valid) begin
            assert (debug_value == 1 && saw_device);
            assert (ram[index_of('h1000)] == 'h5555);
            assert (ram[index_of('h5000)] == 'h55 && ram[index_of('h9000)] == 'h55);
`ifdef WIDE_RAM
            assert (ram[index_of('h1801000)] == 'h23);
`endif
            $display("PASS cached SoC in %0d cycles", cycle);
            $finish;
        end
    end
endmodule
