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
`ifdef LIZARD_DCACHE_WB_QUEUE
    , input wire secondary_write_valid,
    output wire secondary_write_ready,
    output reg secondary_write_done, secondary_write_failed,
    input wire [32:0] secondary_write_address,
    input wire [511:0] secondary_write_data
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
    , input wire secondary_read_valid,
    output wire secondary_read_ready,
    output reg secondary_read_done, secondary_read_failed,
    input wire [32:0] secondary_read_address,
    output reg [511:0] secondary_read_data
`endif
);
`ifdef LIZARD_DCACHE_WB_QUEUE
    // Boot owns the primary port alone. In the game, the primary port
    // supplies reads and the D-cache owns the independent write channel.
    reg reading, writing, secondary_owner;
    wire take_primary_read = command && !write && ready;
    wire take_primary_write = command && write && !writing && !reading;
    assign ready = !reading && !arvalid && (!writing || secondary_owner);
    assign secondary_write_ready = !writing && !take_primary_write;
    wire take_secondary_write = secondary_write_valid && secondary_write_ready;
    assign bready = writing && !awvalid && !wvalid;
`ifdef LIZARD_DCACHE_MISS_SLOT
    // One outstanding request per reader. Both use the same AXI ID, so
    // the bus returns them in order. Keep AR ownership until handshake.
    reg reading_side, head_is_side, ar_is_side;
    assign secondary_read_ready = !reading_side && !arvalid && !take_primary_read;
    wire take_secondary_read = secondary_read_valid && secondary_read_ready;
    assign rready = (head_is_side ? reading_side : reading) &&
                    !(arvalid && ar_is_side == head_is_side);
`else
    assign rready = reading && !arvalid;
`endif

    always @(posedge clk) begin
        if (reset) begin
            reading <= 0;
            writing <= 0;
            secondary_owner <= 0;
            awvalid <= 0;
            arvalid <= 0;
            wvalid <= 0;
            done <= 0;
            failed <= 0;
            secondary_write_done <= 0;
            secondary_write_failed <= 0;
`ifdef LIZARD_DCACHE_MISS_SLOT
            reading_side <= 0;
            head_is_side <= 0;
            ar_is_side <= 0;
            secondary_read_done <= 0;
            secondary_read_failed <= 0;
`endif
        end else begin
            done <= 0;
            secondary_write_done <= 0;
`ifdef LIZARD_DCACHE_MISS_SLOT
            secondary_read_done <= 0;
`endif
            if (awvalid && awready) awvalid <= 0;
            if (wvalid && wready) wvalid <= 0;
            if (arvalid && arready) arvalid <= 0;
            if (take_primary_read) begin
                araddr <= address;
                arvalid <= 1;
                reading <= 1;
`ifdef LIZARD_DCACHE_MISS_SLOT
                ar_is_side <= 0;
                if (!reading_side)
                    head_is_side <= 0;
`endif
            end
`ifdef LIZARD_DCACHE_MISS_SLOT
            if (take_secondary_read) begin
                araddr <= secondary_read_address;
                arvalid <= 1;
                reading_side <= 1;
                ar_is_side <= 1;
                if (!reading)
                    head_is_side <= 1;
            end
`endif
            if (take_primary_write || take_secondary_write) begin
                awaddr <= take_primary_write ? address : secondary_write_address;
                wdata <= take_primary_write ? write_data : secondary_write_data;
                awvalid <= 1;
                wvalid <= 1;
                writing <= 1;
                secondary_owner <= take_secondary_write;
            end
            if (rready && rvalid) begin
`ifdef LIZARD_DCACHE_MISS_SLOT
                head_is_side <= !head_is_side;
                if (head_is_side) begin
                    secondary_read_data <= rdata;
                    secondary_read_done <= 1;
                    secondary_read_failed <= rresp != 0 || !rlast;
                    reading_side <= 0;
                end else begin
`endif
                read_data <= rdata;
                done <= 1;
                failed <= rresp != 0 || !rlast;
                reading <= 0;
`ifdef LIZARD_DCACHE_MISS_SLOT
                end
`endif
            end
            if (bready && bvalid) begin
                writing <= 0;
                if (secondary_owner) begin
                    secondary_write_done <= 1;
                    secondary_write_failed <= bresp != 0;
                end else begin
                    done <= 1;
                    failed <= bresp != 0;
                end
            end
        end
    end
`else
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
`endif
endmodule
