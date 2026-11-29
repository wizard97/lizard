module lizard_short_multiply #(parameter integer STAGES = 2) (
    input wire clk, reset,
    input wire [261:0] in_peek_msg,
    input wire in_peek_rdy,
    output wire in_take_call,
    input wire [4:0] kill_notify_msg,
    output wire [156:0] peek_msg,
    output wire peek_rdy,
    input wire take_call
);
    wire [133:0] operands;
    wire [156:0] incoming;
    MultInputPipelineAdapter_0x2463d7f2d7703534 split (
        .clk(clk), .reset(reset), .split_in_(in_peek_msg),
        .split_internal_in(operands), .split_kill_data(incoming)
    );

    wire [2:0] variant = operands[132:130];
    // The sign bits only affect the upper half. MUL and MULW take low bits.
    wire signed_a = variant == 1 || variant == 2;
    wire signed_b = variant == 1;
    wire signed [64:0] a = {signed_a && operands[63], operands[63:0]};
    wire signed [81:0] rows [0:3];
    for (genvar j = 0; j < 4; j = j + 1) begin : digit
        wire [15:0] b_bits = operands[64+16*j +: 16];
        wire signed [16:0] b = {j == 3 && signed_b && b_bits[15], b_bits};
        assign rows[j] = a * b;
    end

    wire [1:0] squash = kill_notify_msg[2:1], clear = kill_notify_msg[4:3];
    wire kill_all = kill_notify_msg[0];
    function automatic live(input [156:0] meta);
        live = !kill_all && !(|(meta[79:78] & squash));
    endfunction
    function automatic [156:0] cleared(input [156:0] meta);
        cleared = {meta[156:80], meta[79:78] & ~clear, meta[77:0]};
    endfunction

    reg valid;
    reg [156:0] metadata;
    reg [127:0] product;
    assign peek_rdy = valid && live(metadata) && !reset;
    wire advance = !peek_rdy || take_call;
    wire [156:0] next_meta;
    wire next_valid;
    wire signed [81:0] accumulate [0:3];
    if (STAGES == 2) begin : pipeline_rows
        reg valid_rows;
        reg [156:0] rows_meta;
        reg signed [81:0] saved_rows [0:3];
        assign next_valid = valid_rows && live(rows_meta);
        assign next_meta = rows_meta;
        wire advance_rows = !next_valid || advance;
        assign in_take_call = in_peek_rdy && advance_rows && !reset;
        for (genvar j = 0; j < 4; j = j + 1) begin : save
            assign accumulate[j] = saved_rows[j];
            always @(posedge clk)
                if (in_take_call) saved_rows[j] <= rows[j];
        end
        always @(posedge clk) begin
            if (reset)
                valid_rows <= 0;
            else if (advance_rows)
                valid_rows <= in_take_call && live(incoming);
            if (advance_rows)
                rows_meta <= cleared(incoming);
            else
                rows_meta[79:78] <= rows_meta[79:78] & ~clear;
        end
    end else begin : combinational_rows
        assign in_take_call = in_peek_rdy && advance && !reset;
        assign next_valid = in_take_call && live(incoming);
        assign next_meta = incoming;
        for (genvar j = 0; j < 4; j = j + 1) begin : bypass
            assign accumulate[j] = rows[j];
        end
    end

    wire [127:0] r0 = {{46{accumulate[0][81]}}, accumulate[0]};
    wire [127:0] r1 = {{30{accumulate[1][81]}}, accumulate[1], 16'b0};
    wire [127:0] r2 = {{14{accumulate[2][81]}}, accumulate[2], 32'b0};
    wire [127:0] r3 = {accumulate[3][79:0], 48'b0};
    // Compress four aligned partial products into two operands for one final add.
    wire [127:0] sum0 = r0 ^ r1 ^ r2;
    wire [127:0] carry0 = ((r0 & r1) | ((r0 | r1) & r2)) << 1;
    wire [127:0] sum1 = sum0 ^ carry0 ^ r3;
    wire [127:0] carry1 = ((sum0 & carry0) | ((sum0 | carry0) & r3)) << 1;
    always @(posedge clk) begin
        if (reset)
            valid <= 0;
        else if (advance)
            valid <= next_valid;
        if (advance) begin
            metadata <= cleared(next_meta);
            if (next_valid) product <= sum1 + carry1;
        end else begin
            metadata[79:78] <= metadata[79:78] & ~clear;
        end
    end
    MultOutputPipelineAdapter_0x2463d7f2d7703534 fuse (
        .clk(clk), .reset(reset), .fuse_internal_out(product),
        .fuse_kill_data(cleared(metadata)), .fuse_out(peek_msg)
    );
endmodule

module lizard_radix16_divider (
    input wire clk, reset,
    input wire div_call, div_signed, preempt_call, result_call,
    input wire [63:0] div_dividend, div_divisor,
    output wire div_rdy, result_rdy,
    output wire [63:0] result_quotient, result_rem
);
    localparam [2:0] IDLE = 0, ABSOLUTE = 1, CLASSIFY = 2, ALIGN = 3,
                     DIGIT = 4, SIGN = 5, READY = 6;
    reg [2:0] state;
    reg [63:0] dividend, divisor, remainder;
    reg negative_a, negative_b, power_of_two;
    reg [4:0] remaining;
    reg [6:0] shift_bits;
    reg [67:0] mult3, mult5, mult7, mult9, mult11, mult13, mult15;
    wire busy$read_data = state != IDLE;

    assign div_rdy = !busy$read_data || (result_rdy && result_call);
    assign result_rdy = state == READY;
    assign result_quotient = dividend;
    assign result_rem = remainder;

    function automatic [5:0] highest_bit(input [63:0] value);
        reg [31:0] half;
        reg [15:0] quarter;
        reg [7:0] byte_bits;
        reg [3:0] nibble;
        reg [1:0] pair;
        begin
            highest_bit[5] = |value[63:32];
            half = highest_bit[5] ? value[63:32] : value[31:0];
            highest_bit[4] = |half[31:16];
            quarter = highest_bit[4] ? half[31:16] : half[15:0];
            highest_bit[3] = |quarter[15:8];
            byte_bits = highest_bit[3] ? quarter[15:8] : quarter[7:0];
            highest_bit[2] = |byte_bits[7:4];
            nibble = highest_bit[2] ? byte_bits[7:4] : byte_bits[3:0];
            highest_bit[1] = |nibble[3:2];
            pair = highest_bit[1] ? nibble[3:2] : nibble[1:0];
            highest_bit[0] = pair[1];
        end
    endfunction
    function automatic [67:0] add_three(input [67:0] a, b, c);
        add_three = (a ^ b ^ c) + (((a & b) | ((a | b) & c)) << 1);
    endfunction

    wire [5:0] divisor_bit = highest_bit(divisor);
    wire [5:0] bit_difference = highest_bit(dividend) - divisor_bit;
    wire [4:0] required_digits = {1'b0, bit_difference[5:2]} + 1'b1;
    wire [63:0] divisor_mask = divisor - 1'b1;
    wire is_power_of_two = (divisor & divisor_mask) == 0;
    wire [63:0] shifted_right = shift_bits[6] ? 64'b0 : dividend >> shift_bits[5:0];
    wire [5:0] left_shift = -shift_bits[5:0];

    wire [67:0] base = {4'b0, divisor};
    wire [67:0] multiples [0:15];
    assign multiples[0] = 0;
    assign multiples[1] = base;
    assign multiples[3] = mult3;
    assign multiples[5] = mult5;
    assign multiples[7] = mult7;
    assign multiples[9] = mult9;
    assign multiples[11] = mult11;
    assign multiples[13] = mult13;
    assign multiples[15] = mult15;
    wire [67:0] trial = {remainder, dividend[63:60]};
    wire [16:0] fits;
    assign fits[0] = 1;
    assign fits[16] = 0;
    wire [63:0] selected_remainders [0:15];
    wire [3:0] selected_digits [0:15];
    for (genvar d = 0; d < 16; d = d + 1) begin : select_digit
        wire [68:0] difference = {1'b0, trial} - {1'b0, multiples[d]};
        if (d > 0) begin : test_multiple
            assign fits[d] = !difference[68];
            if (d % 2 == 0) assign multiples[d] = multiples[d/2] << 1;
        end
        wire chosen = fits[d] && !fits[d+1];
        assign selected_digits[d] = {4{chosen}} & 4'(d);
        assign selected_remainders[d] = {64{chosen}} & difference[63:0];
    end
    reg [3:0] next_digit;
    reg [63:0] next_remainder;
    always @* begin
        next_digit = 0;
        next_remainder = 0;
        for (integer d = 0; d < 16; d = d + 1) begin
            next_digit = next_digit | selected_digits[d];
            next_remainder = next_remainder | selected_remainders[d];
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else if (div_call) begin
            dividend <= div_dividend;
            divisor <= div_divisor;
            negative_a <= div_signed && div_dividend[63];
            negative_b <= div_signed && div_divisor[63];
            state <= ABSOLUTE;
            if (div_divisor == 0) begin
                dividend <= '1;
                remainder <= div_dividend;
                state <= READY;
            end
        end else if (preempt_call) begin
            state <= IDLE;
        end else begin
            case (state)
                ABSOLUTE: begin
                    if (negative_a) dividend <= -dividend;
                    if (negative_b) divisor <= -divisor;
                    state <= CLASSIFY;
                end
                CLASSIFY: begin
                    if (dividend <= divisor) begin
                        remainder <= dividend == divisor ? 64'b0 : dividend;
                        dividend <= 64'(dividend == divisor);
                        state <= SIGN;
                    end else begin
                        mult3  <= (base << 1) + base;
                        mult5  <= (base << 2) + base;
                        mult7  <= (base << 3) - base;
                        mult9  <= (base << 3) + base;
                        mult11 <= add_three(base << 3, base << 1, base);
                        mult13 <= add_three(base << 3, base << 2, base);
                        mult15 <= (base << 4) - base;
                        // The bit-length difference bounds the quotient width.
                        // Use the skipped leading groups as the initial remainder.
                        remaining <= required_digits;
                        shift_bits <= is_power_of_two ? {1'b0, divisor_bit} : {required_digits, 2'b0};
                        power_of_two <= is_power_of_two;
                        state <= ALIGN;
                    end
                end
                ALIGN: begin
                    if (power_of_two) begin
                        remainder <= dividend & divisor_mask;
                        dividend <= shifted_right;
                        state <= SIGN;
                    end else begin
                        remainder <= shifted_right;
                        dividend <= dividend << left_shift;
                        state <= DIGIT;
                    end
                end
                DIGIT: begin
                    dividend <= {dividend[59:0], next_digit};
                    remainder <= next_remainder;
                    remaining <= remaining - 1'b1;
                    if (remaining == 1) state <= SIGN;
                end
                SIGN: begin
                    if (negative_a ^ negative_b) dividend <= -dividend;
                    if (negative_a) remainder <= -remainder;
                    state <= READY;
                end
                READY: if (result_call) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
