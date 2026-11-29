`timescale 1ns/1ps

module btb_tb #(
    parameter integer INDEX_BITS = 6
);
    localparam [63:0] PC = 64'h100;
    localparam [63:0] COLLISION = PC ^ (64'b1 << (2 + 2*INDEX_BITS));
    localparam [63:0] OUTSIDE = PC | (64'b1 << 23);
    localparam [63:0] TARGET_A = 64'h200, TARGET_B = 64'h344;

    reg clk = 0, reset = 1, clear_call = 0;
    reg write_call = 0, write_remove = 0;
    reg [63:0] read_key = PC, write_key = 0, write_value = 0;
    wire read_valid;
    wire [63:0] read_value;

    always #5 clk = ~clk;
    lizard_btb #(.INDEX_BITS(INDEX_BITS)) dut (.*);

    task automatic update(input [63:0] key, target, input bit remove);
        write_key = key;
        write_value = target;
        write_remove = remove;
        write_call = 1;
        @(negedge clk);
        write_call = 0;
    endtask

    task automatic expect_lookup(input [63:0] key, target, input bit hit);
        read_key = key;
        #1;
        if (read_valid !== hit || (hit && read_value !== target))
            $fatal(1, "Unexpected lookup for %h, valid %b, target %h", key, read_valid, read_value);
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset = 0;
        expect_lookup(PC, 0, 0);
        update(PC, TARGET_A, 0);
        expect_lookup(PC, TARGET_A, 1);
        expect_lookup(COLLISION, 0, 0);
        expect_lookup(OUTSIDE, 0, 0);
        expect_lookup(PC + 1, 0, 0);
        update(OUTSIDE, TARGET_B, 0);
        update(COLLISION, 0, 1);
        expect_lookup(PC, TARGET_A, 1);
        update(COLLISION, TARGET_B, 0);
        expect_lookup(PC, 0, 0);
        expect_lookup(COLLISION, TARGET_B, 1);
        update(COLLISION, OUTSIDE, 0);
        expect_lookup(COLLISION, 0, 0);
        update(PC, TARGET_B, 0);
        expect_lookup(PC, TARGET_B, 1);
        update(PC, 0, 1);
        expect_lookup(PC, 0, 0);
        update(PC, TARGET_B, 0);
        clear_call = 1;
        update(PC, TARGET_A, 0);
        clear_call = 0;
        expect_lookup(PC, 0, 0);
        $display("PASS: %0d-entry BTB lookup, collision, invalidation, and address bounds", 1 << INDEX_BITS);
        $finish;
    end
endmodule
