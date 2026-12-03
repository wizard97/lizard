// Single transaction at a time. The 512-bit hard DDR port carries a
// complete 64-byte cache line in one AXI transfer.
module ti375_axi_line (
    input wire clk, reset,
    input wire command, write,
    input wire [32:0] address,
    input wire [511:0] write_data,
    output wire ready,
    output reg done, failed,
    output reg [511:0] read_data,
    output reg [32:0] awaddr, araddr,
    output reg awvalid, arvalid, wvalid,
    output reg [511:0] wdata,
    output wire bready, rready,
    input wire awready, arready, wready, bvalid, rvalid, rlast,
    input wire [1:0] bresp, rresp,
    input wire [511:0] rdata
);
    localparam [1:0] IDLE=0, READING=1, WRITING=2;
    reg [1:0] state;
    assign ready = state == IDLE;
    assign bready = state == WRITING && !awvalid && !wvalid;
    assign rready = state == READING && !arvalid;

    always @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            awvalid <= 0;
            arvalid <= 0;
            wvalid <= 0;
            done <= 0;
            failed <= 0;
        end else begin
            done <= 0;
            if (awvalid && awready) awvalid <= 0;
            if (wvalid && wready) wvalid <= 0;
            if (arvalid && arready) arvalid <= 0;
            case (state)
                IDLE: if (command) begin
                    if (write) begin
                        awaddr <= address;
                        wdata <= write_data;
                        awvalid <= 1;
                        wvalid <= 1;
                        state <= WRITING;
                    end else begin
                        araddr <= address;
                        arvalid <= 1;
                        state <= READING;
                    end
                end
                WRITING: if (bready && bvalid) begin
                    done <= 1;
                    failed <= bresp != 0;
                    state <= IDLE;
                end
                READING: if (rready && rvalid) begin
                    read_data <= rdata;
                    done <= 1;
                    failed <= rresp != 0 || !rlast;
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
