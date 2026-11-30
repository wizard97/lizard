module lizard_i9_dram (
    input wire clk,
    output wire led_n, dram_clk,
    output wire [2:0] dram_command,
    output wire [1:0] dram_bank,
    output wire [10:0] dram_addr,
    inout wire [31:0] dram_dq
);
    wire sys_clk, locked;
    i9_pll_40 pll (.ref_clk(clk), .sys_clk(sys_clk), .locked(locked));
    (* async_reg = "true" *) reg [3:0] reset_sync = 0;
    always @(posedge sys_clk or negedge locked)
        if (!locked)
            reset_sync <= 0;
        else
            reset_sync <= {reset_sync[2:0], 1'b1};
    wire reset = !reset_sync[3];

    ODDRX1F forward_dram_clk (
        .SCLK(sys_clk), .RST(1'b0), .D0(1'b0), .D1(1'b1), .Q(dram_clk)
    );
    wire valid, write, ready, done, oe, progress;
    wire [22:0] address;
    wire [7:0] mask;
    wire [63:0] wdata;
    wire [127:0] rdata;
    wire [31:0] dq_out;

    assign dram_dq = oe ? dq_out : 32'bz;
    assign led_n = !progress;

    lizard_uncached core (
        .clk(sys_clk), .reset(reset), .mem_valid(valid), .mem_write(write),
        .mem_address(address), .mem_mask(mask), .mem_wdata(wdata),
        .mem_ready(ready), .mem_done(done), .mem_error(1'b0),
        .mem_rdata(address[3] ? rdata[127:64] : rdata[63:0]), .progress(progress)
    );
    // Preserve the 210 us startup delay and 12 us refresh interval at 40 MHz.
    i9_sdram #(.STARTUP_CYCLES(8400), .REFRESH_CYCLES(480)) memory (
        .clk(sys_clk), .reset(reset), .valid(valid), .write(write),
        .addr(address[22:3]), .mask(mask), .wdata(wdata), .ready(ready),
        .done(done), .rdata(rdata), .command(dram_command), .bank(dram_bank),
        .address(dram_addr), .dq_oe(oe), .dq_out(dq_out), .dq_in(dram_dq)
    );
endmodule
