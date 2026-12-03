module axi_overlap_test;
    reg clk=0, reset=1;
    reg command=0, write=0, secondary_write_valid=0, secondary_read_valid=0;
    reg [32:0] address=0, secondary_write_address=0, secondary_read_address=0;
    reg [511:0] write_data=0, secondary_write_data=0, rdata=0;
    reg awready=0, arready=0, wready=0, bvalid=0, rvalid=0, rlast=1;
    reg [1:0] bresp=0, rresp=0;
    wire ready, done, failed, secondary_write_ready, secondary_write_done, secondary_write_failed;
    wire secondary_read_ready, secondary_read_done, secondary_read_failed;
    wire awvalid, arvalid, wvalid, bready, rready;
    wire [32:0] awaddr, araddr;
    wire [511:0] wdata, read_data, secondary_read_data;
    ti375_axi_line dut (.*);

    task automatic tick;
        #1; clk=1; #1; clk=0; #1;
    endtask

    initial begin
        tick();
        reset=0;
        command=1; write=1; address=33'h40; write_data=512'h111;
        tick();
        command=0; write=0;
        assert (awvalid && wvalid && awaddr==33'h40 && wdata==512'h111 && !ready);
        awready=1;
        tick();
        awready=0;
        assert (!awvalid && wvalid && !bready);
        wready=1;
        tick();
        wready=0;
        assert (bready);
        bvalid=1;
        tick();
        bvalid=0;
        assert (done && !failed && !secondary_write_done && ready);

        command=1; address=33'h80;
        secondary_write_valid=1; secondary_write_address=33'h180; secondary_write_data=512'h222;
        secondary_read_valid=1; secondary_read_address=33'h280;
        tick();
        command=0; secondary_write_valid=0;
        assert (arvalid && araddr==33'h80 && awvalid && awaddr==33'h180 && wdata==512'h222);
        awready=1; arready=1; wready=1;
        tick();
        awready=0; arready=0; wready=0;
        assert (rready && bready && secondary_read_ready);
        tick();
        secondary_read_valid=0;
        assert (arvalid && araddr==33'h280 && rready);

        rdata=512'h333; rvalid=1; bvalid=1;
        tick();
        rvalid=0; bvalid=0;
        assert (done && read_data==512'h333 && !secondary_read_done && secondary_write_done);
        assert (arvalid && araddr==33'h280 && !rready);
        arready=1;
        tick();
        arready=0;
        command=1; address=33'h380;
        tick();
        command=0;
        assert (arvalid && araddr==33'h380 && rready);
        arready=1; rvalid=1; rdata=512'h444; rresp=2;
        tick();
        arready=0; rvalid=0; rresp=0;
        assert (secondary_read_done && secondary_read_failed && secondary_read_data==512'h444 && !done);
        assert (rready);
        rvalid=1; rdata=512'h555;
        tick();
        assert (done && !failed && read_data==512'h555 && !secondary_read_done);
        $display("PASS independent DDR reads and writes, backpressure and response ownership");
        $finish;
    end
endmodule
