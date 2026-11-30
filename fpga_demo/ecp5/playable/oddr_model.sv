// Captures both bits on the rising edge, then drives them on opposite phases.
module ODDRX1F (
    input wire SCLK, RST, D0, D1,
    output wire Q
);
    reg high_half, low_half;
    always @(posedge SCLK) begin
        high_half <= !RST && D0;
        low_half <= !RST && D1;
    end
    assign Q = SCLK ? high_half : low_half;
endmodule
