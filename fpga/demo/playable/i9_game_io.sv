module i9_game_io #(
    parameter integer CLOCK_MHZ = 25
) (
    input wire clk, reset,
    input wire [7:0] buttons_n,
    output reg [7:0] buttons,
    output reg [47:0] microseconds
);
    (* async_reg = "true" *) reg [7:0] button_meta, button_sync;
    localparam integer US_DIVIDER_BITS = $clog2(CLOCK_MHZ);
    reg [US_DIVIDER_BITS-1:0] us_divider;
    reg [9:0] ms_divider;
    reg [6:0] history [0:7];

    always @(posedge clk) begin
        if (reset) begin
            button_meta <= 0;
            button_sync <= 0;
            us_divider <= 0;
            ms_divider <= 0;
            microseconds <= 0;
            buttons <= 0;
            for (integer bit_idx = 0; bit_idx < 8; bit_idx = bit_idx + 1)
                history[bit_idx] <= 0;
        end else begin
            button_meta <= ~buttons_n;
            button_sync <= button_meta;
            if (us_divider == US_DIVIDER_BITS'(CLOCK_MHZ - 1)) begin
                us_divider <= 0;
                microseconds <= microseconds + 1'b1;
                if (ms_divider == 999) begin
                    ms_divider <= 0;
                    for (integer bit_idx = 0; bit_idx < 8; bit_idx = bit_idx + 1) begin
                        history[bit_idx] <= {history[bit_idx][5:0], button_sync[bit_idx]};
                        if (&{history[bit_idx], button_sync[bit_idx]})
                            buttons[bit_idx] <= 1;
                        else if (!(|{history[bit_idx], button_sync[bit_idx]}))
                            buttons[bit_idx] <= 0;
                    end
                end else begin
                    ms_divider <= ms_divider + 1'b1;
                end
            end else begin
                us_divider <= us_divider + 1'b1;
            end
        end
    end
endmodule
