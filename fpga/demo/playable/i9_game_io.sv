module i9_game_io #(
    parameter integer CLOCK_MHZ = 25,
    parameter integer CLOCK_KHZ = 1000 * CLOCK_MHZ
) (
    input wire clk, reset,
    input wire [7:0] buttons_n,
    output reg [7:0] buttons,
    output reg [47:0] microseconds
);
    (* async_reg = "true" *) reg [7:0] button_meta, button_sync;
    function automatic integer gcd(input integer a, b);
        integer remainder;
        begin
            while (b != 0) begin
                remainder = a % b;
                a = b;
                b = remainder;
            end
            gcd = a;
        end
    endfunction

    // Keep the fractional part of each microsecond when the clock is not a whole MHz.
    localparam integer US_DIVIDER_SCALE = gcd(CLOCK_KHZ, 1000);
    localparam integer US_DIVIDER_STEP = 1000 / US_DIVIDER_SCALE;
    localparam integer US_DIVIDER_WRAP = (CLOCK_KHZ / US_DIVIDER_SCALE) - US_DIVIDER_STEP;
    localparam integer US_DIVIDER_BITS = $clog2(CLOCK_KHZ / US_DIVIDER_SCALE);
    reg [US_DIVIDER_BITS-1:0] us_divider;
    wire us_tick = US_DIVIDER_STEP == 1 ? us_divider == US_DIVIDER_BITS'(US_DIVIDER_WRAP) :
                                         us_divider >= US_DIVIDER_BITS'(US_DIVIDER_WRAP);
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
            if (us_tick) begin
                if (US_DIVIDER_STEP == 1)
                    us_divider <= 0;
                else
                    us_divider <= us_divider - US_DIVIDER_BITS'(US_DIVIDER_WRAP);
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
                us_divider <= us_divider + US_DIVIDER_BITS'(US_DIVIDER_STEP);
            end
        end
    end
endmodule
