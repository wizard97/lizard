`timescale 1ns/1ps
// Digital test model for the startup sequence. Use i9_pll_30.v for synthesis.
module i9_pll_30 (
    input wire ref_clk,
    output reg sys_clk = 0,
    output reg locked = 0
);
    always #16.667 sys_clk = ~sys_clk;

    initial begin
        repeat (10) @(posedge ref_clk);
        locked <= 1;
    end
endmodule
