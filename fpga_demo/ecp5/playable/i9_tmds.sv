// DVI video over the HDMI connector, one symbol per pixel clock.
// Pipeline transition minimization and running-disparity adjustment.
module i9_tmds (
    input wire clk, reset,
    input wire active,
    input wire [1:0] control,
    input wire [7:0] data,
    output reg [9:0] symbol
);
    function automatic [3:0] ones(input [7:0] bits);
        reg [1:0] a, b, c, d;
        begin
            a = {1'b0, bits[0]} + {1'b0, bits[1]};
            b = {1'b0, bits[2]} + {1'b0, bits[3]};
            c = {1'b0, bits[4]} + {1'b0, bits[5]};
            d = {1'b0, bits[6]} + {1'b0, bits[7]};
            ones = (4'(a) + 4'(b)) + (4'(c) + 4'(d));
        end
    endfunction

    reg [8:0] qm;
    reg [1:0] ctl;
    reg enabled;
    reg signed [4:0] disparity;
    wire [3:0] source_ones = ones(data);
    wire xnor_mode = source_ones > 4 || (source_ones == 4 && !data[0]);
    wire [7:0] transitions;
    assign transitions[0] = data[0];
    for (genvar bit_idx = 1; bit_idx < 8; bit_idx = bit_idx + 1) begin : prefix
        assign transitions[bit_idx] = (^data[bit_idx:0]) ^ (xnor_mode && (bit_idx % 2 != 0));
    end
    // Track half the signed ones-minus-zeros disparity.
    wire signed [4:0] balance = $signed({1'b0, ones(qm[7:0])}) - 5'sd4;
    wire invert_payload = disparity == 0 || balance == 0 ? !qm[8] :
                          disparity[4] == balance[4];

    always @(posedge clk) begin
        qm <= {!xnor_mode, transitions};
        ctl <= control;
        enabled <= active && !reset;
        if (reset) begin
            disparity <= 0;
            symbol <= 10'b1101010100;
        end else begin
            if (!enabled) begin
                disparity <= 0;
                case (ctl)
                    2'b00: symbol <= 10'b1101010100;
                    2'b01: symbol <= 10'b0010101011;
                    2'b10: symbol <= 10'b0101010100;
                    2'b11: symbol <= 10'b1010101011;
                endcase
            end else if (invert_payload) begin
                symbol <= {1'b1, qm[8], ~qm[7:0]};
                disparity <= disparity - balance + (qm[8] ? 5'sd1 : 5'sd0);
            end else begin
                symbol <= {1'b0, qm[8], qm[7:0]};
                disparity <= disparity + balance - (qm[8] ? 5'sd0 : 5'sd1);
            end
        end
    end
endmodule
