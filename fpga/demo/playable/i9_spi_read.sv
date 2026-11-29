// Serial READ (0x03), eight consecutive bytes, most significant bit first.
// A deterministic idle CS interval also separates FPGA configuration from reads.
module i9_spi_read (
    input wire clk, reset,
    input wire valid,
    input wire [22:3] addr,
    output wire ready,
    output reg done,
    output reg [63:0] data,
    output reg cs_n, sck,
    output wire mosi,
    input wire miso
);
    reg [31:0] command;
    reg [6:0] bit_number;
    reg [7:0] byte_shift;
    // After the 32 command/address bits, place incoming bytes in little-endian order.
    wire [5:0] byte_offset = {~bit_number[5], bit_number[4:3], 3'b000};
    assign ready = cs_n && !done && !reset;
    assign mosi = command[31];

    always @(posedge clk) begin
        if (reset) begin
            cs_n <= 1;
            sck <= 0;
            done <= 0;
        end else begin
            done <= 0;
            if (ready && valid) begin
                command <= {8'h03, 1'b0, addr, 3'b000};
                bit_number <= 0;
                cs_n <= 0;
            end else if (!cs_n) begin
                if (!sck) begin
                    sck <= 1;
                    byte_shift <= {byte_shift[6:0], miso};
                    if (bit_number >= 32 && (&bit_number[2:0]))
                        data[byte_offset +: 8] <=
                            {byte_shift[6:0], miso};
                end else begin
                    sck <= 0;
                    if (bit_number == 95) begin
                        cs_n <= 1;
                        done <= 1;
                    end else begin
                        command <= {command[30:0], 1'b0};
                        bit_number <= bit_number + 1'b1;
                    end
                end
            end
        end
    end
endmodule
