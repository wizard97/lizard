module ti375_uart #(
    parameter integer CLOCKS_PER_BIT=100
) (
    input wire clk, reset, rx,
    output reg [7:0] received,
    output reg receive_valid, framing_error,
    input wire transmit,
    input wire [7:0] transmit_data,
    output wire transmit_ready,
    output wire tx
);
    localparam integer TW = $clog2(CLOCKS_PER_BIT);
    localparam [TW-1:0] PERIOD = TW'(CLOCKS_PER_BIT-1);
    (* async_reg = "true" *) reg [1:0] rx_sync = 2'b11;
    reg [TW-1:0] rx_timer, tx_timer;
    reg [3:0] rx_bit, tx_count;
    reg [7:0] rx_data;
    reg [9:0] tx_data;
    reg rx_active;
    assign transmit_ready = tx_count == 0;
    assign tx = tx_data[0];

    always @(posedge clk) begin
        rx_sync <= {rx_sync[0], rx};
        if (reset) begin
            rx_active <= 0;
            rx_bit <= 0;
            receive_valid <= 0;
            framing_error <= 0;
            tx_count <= 0;
            tx_data <= '1;
        end else begin
            receive_valid <= 0;
            framing_error <= 0;
            if (!rx_active) begin
                if (!rx_sync[1]) begin
                    rx_active <= 1;
                    rx_bit <= 0;
                    rx_timer <= TW'(CLOCKS_PER_BIT / 2 - 1);
                end
            end else if (rx_timer != 0)
                rx_timer <= rx_timer - 1'b1;
            else begin
                rx_timer <= PERIOD;
                if (rx_bit == 0 && rx_sync[1])
                    rx_active <= 0;
                else if (rx_bit == 9) begin
                    rx_active <= 0;
                    received <= rx_data;
                    receive_valid <= rx_sync[1];
                    framing_error <= !rx_sync[1];
                end else begin
                    if (rx_bit != 0)
                        rx_data <= {rx_sync[1], rx_data[7:1]};
                    rx_bit <= rx_bit + 1'b1;
                end
            end

            if (transmit_ready) begin
                if (transmit) begin
                    tx_data <= {1'b1, transmit_data, 1'b0};
                    tx_count <= 10;
                    tx_timer <= PERIOD;
                end
            end else if (tx_timer != 0)
                tx_timer <= tx_timer - 1'b1;
            else begin
                tx_timer <= PERIOD;
                tx_count <= tx_count - 1'b1;
                tx_data <= {1'b1, tx_data[9:1]};
            end
        end
    end
endmodule
