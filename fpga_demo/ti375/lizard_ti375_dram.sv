module lizard_ti375_dram (
    output wire led_configured,
    input           axi0_ACLK,
    output          axi0_ARESETn,
    output          axi0_ARQOS,
    output          axi0_AWQOS,
    output [5:0]    axi0_AWID,
    output [32:0]   axi0_AWADDR,
    output [7:0]    axi0_AWLEN,
    output [2:0]    axi0_AWSIZE,
    output [1:0]    axi0_AWBURST,
    output          axi0_AWVALID,
    output [3:0]    axi0_AWCACHE,
    output          axi0_AWCOBUF,
    output          axi0_AWLOCK,
    output          axi0_AWAPCMD,
    output          axi0_AWALLSTRB,
    output [5:0]    axi0_ARID,
    output [32:0]   axi0_ARADDR,
    output [7:0]    axi0_ARLEN,
    output [2:0]    axi0_ARSIZE,
    output [1:0]    axi0_ARBURST,
    output          axi0_ARVALID,
    output          axi0_ARLOCK,
    output          axi0_ARAPCMD,
    output          axi0_WLAST,
    output          axi0_WVALID,
    output [511:0]  axi0_WDATA,
    output [63:0]   axi0_WSTRB,
    output          axi0_BREADY,
    output          axi0_RREADY,
    input           axi0_AWREADY,
    input           axi0_ARREADY,
    input           axi0_WREADY,
    input [5:0]     axi0_BID,
    input [1:0]     axi0_BRESP,
    input           axi0_BVALID,
    input [5:0]     axi0_RID,
    input           axi0_RLAST,
    input           axi0_RVALID,
    input [511:0]   axi0_RDATA,
    input [1:0]     axi0_RRESP,

    output          cfg_sel,
    output          cfg_start,
    output          cfg_reset,
    input           cfg_done,
    output          phy_rstn,
    output          ctrl_rstn,
    input           ddr_pll_lock,
    input           axi_pll_lock, axi_pll_feedback, axi_ref_clk,
    output          axi_pll_refclk, axi_pll_resetn,
    output          ddr_pll_rstn,
    // Hard DDR control-register interface.
    input           regACLK,
    output [14:0]   regARADDR,
    output [5:0]    regARID,
    output [7:0]    regARLEN,
    output [2:0]    regARSIZE,
    output [1:0]    regARBURST,
    output          regARVALID,
    input           regARREADY,
    input [31:0]    regRDATA,
    input           regRVALID,
    input           regRLAST,
    input [1:0]     regRRESP,
    input [5:0]     regRID,
    output          regRREADY,
    output [14:0]   regAWADDR,
    output [5:0]    regAWID,
    output [7:0]    regAWLEN,
    output [2:0]    regAWSIZE,
    output [1:0]    regAWBURST,
    output          regAWVALID,
    input           regAWREADY,

    output [31:0]   regWDATA,
    output [3:0]    regWSTRB,
    output          regWLAST,
    output          regWVALID,
    input           regWREADY,

    output          regBREADY,
    input [5:0]     regBID,
    input [1:0]     regBRESP,
    input           regBVALID,

    output          regARESETn
);
    wire clk = axi0_ACLK;
    assign axi_pll_refclk = axi_ref_clk;
    assign axi_pll_resetn = ddr_pll_lock;
    // Preserve the hard LPDDR4 controller's qualified initialization sequence.
    assign cfg_sel = 0;
    assign cfg_reset = 0;
    assign cfg_start = ddr_pll_lock;
    assign phy_rstn = ddr_pll_lock;
    assign ctrl_rstn = ddr_pll_lock;
    assign ddr_pll_rstn = 1;
    // Release AXI reset synchronously once both PLLs are locked.
    wire axi_locked = ddr_pll_lock && axi_pll_lock;
    (* async_reg = "true" *) reg [2:0] axi_reset_pipe = 0;
    always @(posedge clk or negedge axi_locked)
        if (!axi_locked)
            axi_reset_pipe <= 0;
        else
            axi_reset_pipe <= {axi_reset_pipe[1:0], 1'b1};
    assign axi0_ARESETn = axi_reset_pipe[2];
    assign regARESETn = ddr_pll_lock;
    assign {regARADDR, regARID, regARLEN, regARSIZE, regARBURST, regARVALID} = '0;
    assign {regAWADDR, regAWID, regAWLEN, regAWSIZE, regAWBURST, regAWVALID} = '0;
    assign {regWDATA, regWSTRB, regWLAST, regWVALID, regBREADY, regRREADY} = '0;

    (* async_reg = "true" *) reg [2:0] memory_up = 0;
    always @(posedge clk)
        memory_up <= {memory_up[1:0], cfg_done && axi0_ARESETn};
    wire reset = !memory_up[2];

    assign {axi0_ARQOS, axi0_AWQOS, axi0_AWID, axi0_ARID, axi0_AWLEN,
            axi0_ARLEN, axi0_AWCACHE, axi0_AWCOBUF, axi0_AWLOCK, axi0_AWAPCMD,
            axi0_ARLOCK, axi0_ARAPCMD} = '0;
    assign axi0_AWSIZE = 6;
    assign axi0_ARSIZE = 6;
    assign axi0_AWBURST = 1;
    assign axi0_ARBURST = 1;
    assign axi0_AWALLSTRB = &axi0_WSTRB;
    assign axi0_WLAST = 1;

    wire valid, write, ready, done, failed, progress;
    wire [32:0] address;
    wire [7:0] mask;
    wire [63:0] wdata, rdata;
    assign led_configured = cfg_done ^ progress;

    lizard_uncached #(.ADDRESS_BITS(33)) core (
        .clk(clk), .reset(reset), .mem_valid(valid), .mem_write(write),
        .mem_address(address), .mem_mask(mask), .mem_wdata(wdata),
        .mem_ready(ready), .mem_done(done), .mem_error(failed),
        .mem_rdata(rdata), .progress(progress)
    );
    lizard_ti375_word_port memory (
        .clk(clk), .reset(reset), .valid(valid), .write(write), .address(address),
        .mask(mask), .wdata(wdata), .ready(ready), .done(done), .failed(failed),
        .rdata(rdata),
        .awaddr(axi0_AWADDR), .awvalid(axi0_AWVALID), .awready(axi0_AWREADY),
        .araddr(axi0_ARADDR), .arvalid(axi0_ARVALID), .arready(axi0_ARREADY),
        .wvalid(axi0_WVALID), .axi_wdata(axi0_WDATA), .wstrb(axi0_WSTRB), .wready(axi0_WREADY),
        .bready(axi0_BREADY), .bvalid(axi0_BVALID), .bresp(axi0_BRESP),
        .rready(axi0_RREADY), .rvalid(axi0_RVALID), .rlast(axi0_RLAST),
        .rresp(axi0_RRESP), .axi_rdata(axi0_RDATA)
    );
endmodule
