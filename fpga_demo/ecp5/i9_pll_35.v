// CLKOS supplies internal feedback, leaving the same CLKOP pin driving
// the processor and SDRAM for every clock. Each divider combination keeps
// the phase detector at 12.5 or 25 MHz and the VCO between 400 and 800 MHz.
module i9_pll_35 #(
    parameter integer CLOCK_KHZ = 35000
)
(
    input ref_clk, // 25 MHz, 0 deg
    output sys_clk,
    output locked
);
localparam integer REF_DIV = CLOCK_KHZ == 31500 ? 2 : 1;
localparam integer FEEDBACK_DIV = CLOCK_KHZ == 31500 ? 7 :
                                  CLOCK_KHZ == 33750 ? 3 :
                                  CLOCK_KHZ == 32500 || CLOCK_KHZ == 34375 ? 2 : 4;
localparam integer INT_CLK_DIV = CLOCK_KHZ == 31500 || CLOCK_KHZ == 33750 ? 9 :
                                 CLOCK_KHZ == 32500 ? 13 :
                                 CLOCK_KHZ == 34375 ? 11 : 7;
localparam integer SYS_CLK_DIV = CLOCK_KHZ == 31500 ? 25 :
                                 CLOCK_KHZ == 34375 ? 16 : 20;
wire clkfb;
(* FREQUENCY_PIN_CLKI="25" *)
(* ICP_CURRENT="12" *) (* LPF_RESISTOR="8" *) (* MFG_ENABLE_FILTEROPAMP="1" *) (* MFG_GMCREF_SEL="2" *)
EHXPLLL #(
        .PLLRST_ENA("DISABLED"),
        .INTFB_WAKE("DISABLED"),
        .STDBY_ENABLE("DISABLED"),
        .DPHASE_SOURCE("DISABLED"),
        .OUTDIVIDER_MUXA("DIVA"),
        .OUTDIVIDER_MUXB("DIVB"),
        .OUTDIVIDER_MUXC("DIVC"),
        .OUTDIVIDER_MUXD("DIVD"),
        .CLKI_DIV(REF_DIV),
        .CLKOP_ENABLE("ENABLED"),
        .CLKOP_DIV(SYS_CLK_DIV),
        .CLKOP_CPHASE(SYS_CLK_DIV - 1),
        .CLKOP_FPHASE(0),
        .CLKOS_ENABLE("ENABLED"),
        .CLKOS_DIV(INT_CLK_DIV),
        .CLKOS_CPHASE(INT_CLK_DIV - 1),
        .CLKOS_FPHASE(0),
        .FEEDBK_PATH("INT_OS"),
        .CLKFB_DIV(FEEDBACK_DIV)
    ) pll_i (
        .RST(1'b0),
        .STDBY(1'b0),
        .CLKI(ref_clk),
        .CLKOP(sys_clk),
        .CLKOS(),
        .CLKOS2(),
        .CLKOS3(),
        .CLKFB(clkfb),
        .CLKINTFB(clkfb),
        .PHASESEL0(1'b0),
        .PHASESEL1(1'b0),
        .PHASEDIR(1'b1),
        .PHASESTEP(1'b1),
        .PHASELOADREG(1'b1),
        .PLLWAKESYNC(1'b0),
        .ENCLKOP(1'b0),
        .LOCK(locked),
        .ENCLKOS(),
        .ENCLKOS2(),
        .ENCLKOS3(),
        .INTLOCK(),
        .REFCLK()
	);
endmodule
