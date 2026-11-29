`timescale 1ns/1ps
module lizard_fast_m_tb #(parameter integer MUL_STAGES = 2);
    reg clk = 0;
    always #5 clk = ~clk;
    reg reset = 1;
    reg [261:0] message = 0;
    reg offer = 0, take = 0;
    reg [4:0] kill = 0;
    wire accepted, ready;
    wire [156:0] response;
    lizard_short_multiply #(.STAGES(MUL_STAGES)) multiplier (
        .clk(clk), .reset(reset), .in_peek_msg(message), .in_peek_rdy(offer),
        .in_take_call(accepted), .kill_notify_msg(kill), .peek_msg(response),
        .peek_rdy(ready), .take_call(take)
    );

    reg div_call = 0, div_sign = 0, preempt = 0, div_take = 0;
    reg [63:0] dividend = 0, divisor = 0;
    wire div_ready, result_ready;
    wire [63:0] quotient, remainder;
    lizard_radix16_divider divider (
        .clk(clk), .reset(reset), .div_call(div_call), .div_signed(div_sign),
        .preempt_call(preempt), .result_call(div_take), .div_dividend(dividend),
        .div_divisor(divisor), .div_rdy(div_ready), .result_rdy(result_ready),
        .result_quotient(quotient), .result_rem(remainder)
    );

    task automatic mul_offer(input [63:0] a, b, input [1:0] mask);
        message[144:81] = a;
        message[209:146] = b;
        message[79:78] = mask;
        offer = 1;
        #1;
        if (!accepted) $fatal(1, "Multiply could not accept a request");
    endtask

    integer divide_count = 0;
    integer digit_total = 0, digit_max = 0;
    integer case_count [0:20];
    task automatic check_divide(
        input [63:0] a, b, input bit signed_op, input integer expected_latency
    );
        reg [63:0] expected_q, expected_r;
        integer cycles, digits;
        if (b == 0) begin
            expected_q = '1;
            expected_r = a;
        end else if (signed_op && a == 64'h8000000000000000 && b == '1) begin
            expected_q = a;  // RISC-V defines signed division overflow.
            expected_r = 0;
        end else if (signed_op) begin
            expected_q = $signed(a) / $signed(b);
            expected_r = $signed(a) % $signed(b);
        end else begin
            expected_q = a / b;
            expected_r = a % b;
        end
        if (!div_ready) $fatal(1, "Divider could not accept an idle request");
        dividend = a;
        divisor = b;
        div_sign = signed_op;
        div_call = 1;
        @(negedge clk);
        div_call = 0;
        cycles = 0;
        digits = 0;
        while (!result_ready && cycles < 21) begin
            if (divider.state == 4) digits++;
            @(negedge clk);
            cycles++;
        end
        if (!result_ready || quotient !== expected_q || remainder !== expected_r)
            $fatal(1, "Bad divide: %h / %h (signed %b) => %h,%h expected %h,%h",
                   a, b, signed_op, quotient, remainder, expected_q, expected_r);
        if (cycles > 20 || digits > 16 || (expected_latency >= 0 && cycles != expected_latency))
            $fatal(1, "Unexpected divide latency: %0d cycles, %0d digits", cycles, digits);
        divide_count++;
        digit_total += digits;
        case_count[cycles]++;
        if (digits > digit_max) digit_max = digits;
        div_take = 1;
        @(negedge clk);
        div_take = 0;
    endtask

    initial begin
        foreach (case_count[i]) case_count[i] = 0;
        repeat (3) @(negedge clk);
        reset = 0;
        take = 1;
        for (integer i = 0; i < 6 + MUL_STAGES; i++) begin
            if (i >= MUL_STAGES) begin
                integer expected;
                expected = (i-MUL_STAGES+3) * 7;
                if (!ready || response[151:88] != 64'(expected))
                    $fatal(1, "Multiplier lost a result in a full-rate stream");
            end else if (ready) $fatal(1, "Multiply result arrived early");
            if (i < 6) mul_offer(64'(i+3), 7, 0);
            else offer = 0;
            @(negedge clk);
        end
        if (ready) $fatal(1, "Unexpected multiply result after the stream");
        take = 0;

        mul_offer(7, 9, 1);
        @(negedge clk);
        offer = 0;
        kill = 5'b00010;
        #1;
        if (ready) $fatal(1, "Squashed multiply reached writeback");
        @(negedge clk);
        kill = 0;
        repeat (3) @(negedge clk);
        if (ready) $fatal(1, "Squashed multiply survived");

        mul_offer(17, 21, 1);
        @(negedge clk);
        offer = 0;
        kill = 5'b01000;
        @(negedge clk);
        kill = 5'b00010;
        repeat (3) @(negedge clk);
        if (!ready || response[151:88] != 357 || response[79:78] != 0)
            $fatal(1, "Resolved branch ID reuse changed a blocked result");
        take = 1;
        kill = 0;
        @(negedge clk);
        take = 0;

        check_divide(64'hffffffffffffffff, 3, 0, 20);
        check_divide(1234, 7, 0, 7);
        check_divide(0, 3, 0, 3);
        check_divide(2, 3, 0, 3);
        check_divide(3, 3, 0, 3);
        check_divide(123456, 8, 0, 4);
        check_divide(64'(-12345), 8, 1, 4);
        check_divide(64'h8000000000000000, '1, 1, 4);
        check_divide(64'h8000000000000000, 0, 1, 0);
        check_divide(64'hb000000000000000, 64'ha000000000000000, 0, 5);
        for (integer i = 0; i < 4000; i++) begin
            reg [63:0] a, b;
            a = {$urandom, $urandom} >> (i % 64);
            b = {$urandom, $urandom} >> ((i*11) % 64);
            if (i[0] && i[1]) a = -a;
            if (i[0] && i[2]) b = -b;
            check_divide(a, b, i[0], -1);
        end
        dividend = '1;
        divisor = 3;
        div_sign = 0;
        div_call = 1;
        @(negedge clk);
        div_call = 0;
        repeat (7) @(negedge clk);
        preempt = 1;
        @(negedge clk);
        preempt = 0;
        if (!div_ready || result_ready) $fatal(1, "Divider did not discard preempted work");

        dividend = 22;
        divisor = 7;
        div_call = 1;
        @(negedge clk);
        div_call = 0;
        repeat (8) @(negedge clk);
        if (!result_ready || quotient != 3 || remainder != 1)
            $fatal(1, "Blocked divide result was lost");
        div_take = 1;
        div_call = 1;
        dividend = 9;
        divisor = 0;
        @(negedge clk);
        div_take = 0;
        div_call = 0;
        if (!result_ready || quotient != '1 || remainder != 9)
            $fatal(1, "Divide-by-zero turnover failed");
        $display("PASS: %0d-cycle multiplier at one per cycle, %0d divides, max %0d radix digits",
                 MUL_STAGES, divide_count, digit_max);
        $display("Random and directed suite total radix digits: %0d", digit_total);
        for (integer i = 0; i <= 20; i++)
            if (case_count[i] != 0) $display("Divide latency %0d: %0d cases", i, case_count[i]);
        $finish;
    end
endmodule
