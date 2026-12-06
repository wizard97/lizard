// One AXI transaction at a time. The lane select and strobes map a core
// word to the hard DDR interface's aligned 64-byte transaction.
module lizard_ti375_word_port (
    input wire clk, reset, valid, write,
    input wire [32:0] address,
    input wire [7:0] mask,
    input wire [63:0] wdata,
    output wire ready,
    output reg done, failed,
    output reg [63:0] rdata,
    output reg [32:0] awaddr, araddr,
    output reg awvalid, arvalid, wvalid,
    output reg [511:0] axi_wdata,
    output reg [63:0] wstrb,
    output wire bready, rready,
    input wire awready, arready, wready, bvalid, rvalid, rlast,
    input wire [1:0] bresp, rresp,
    input wire [511:0] axi_rdata
);
    reg writing, reading;
    reg [2:0] lane;
    assign ready = !reset && !writing && !reading;
    assign bready = writing && !awvalid && !wvalid;
    assign rready = reading && !arvalid;

    always @(posedge clk) begin
        if (reset) begin
            writing <= 0;
            reading <= 0;
            awvalid <= 0;
            arvalid <= 0;
            wvalid <= 0;
            done <= 0;
            failed <= 0;
        end else begin
            done <= 0;
            if (awvalid && awready) awvalid <= 0;
            if (arvalid && arready) arvalid <= 0;
            if (wvalid && wready) wvalid <= 0;
            if (ready && valid) begin
                if (write) begin
                    writing <= 1;
                    awvalid <= 1;
                    wvalid <= 1;
                    awaddr <= {address[32:6], 6'b0};
                    axi_wdata <= {448'b0, wdata} << {address[5:3], 6'b0};
                    wstrb <= {56'b0, mask} << {address[5:3], 3'b0};
                end else begin
                    reading <= 1;
                    arvalid <= 1;
                    araddr <= {address[32:6], 6'b0};
                    lane <= address[5:3];
                end
            end
            if (bready && bvalid) begin
                writing <= 0;
                done <= 1;
                failed <= bresp != 0;
            end
            if (rready && rvalid) begin
                reading <= 0;
                done <= 1;
                failed <= rresp != 0 || !rlast;
                rdata <= axi_rdata[64*lane +: 64];
            end
        end
    end
endmodule
