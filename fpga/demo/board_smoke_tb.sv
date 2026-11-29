`timescale 1ns/1ps
module board_smoke_tb #(
    parameter integer BTB_INDEX_BITS = 6,
    parameter integer ICACHE_INDEX_BITS = 10,
    parameter [1:0] DATA_PIPE = 2'b00,
    parameter bit ADDRESS_PIPE = 0,
    parameter integer DCACHE_INDEX_BITS = 8,
    parameter bit STORE_ACK_PIPE = 0,
    parameter bit USE_PLL_30 = 0
);
    reg clk = 0;
    wire led_n;
    lizard_i9_cached #(.BTB_INDEX_BITS(BTB_INDEX_BITS), .ICACHE_INDEX_BITS(ICACHE_INDEX_BITS),
                       .DATA_PIPE(DATA_PIPE), .ADDRESS_PIPE(ADDRESS_PIPE),
                       .DCACHE_INDEX_BITS(DCACHE_INDEX_BITS), .STORE_ACK_PIPE(STORE_ACK_PIPE),
                       .USE_PLL_30(USE_PLL_30))
        dut (.clk(clk), .led_n(led_n));
    always #20 clk = ~clk;

    integer cycles = 0, retired = 0, hits = 0, misses = 0, beats = 0;
    integer data_hits = 0, data_misses = 0;
    always @(posedge dut.sys_clk) begin
        if (!dut.reset) begin
            if (dut.core.cache_request_lost)
                $fatal(1, "Instruction cache lost a fetch request");
            if (dut.core.data_writeback_fault)
                $fatal(1, "Data cache writeback failed");
            retired <= retired + int'(dut.core.retired);
            hits <= hits + int'(dut.core.cache_hit);
            misses <= misses + int'(dut.core.cache_miss);
            beats <= beats + int'(dut.request_call[0]);
            data_hits <= data_hits + int'(dut.core.data_hit);
            data_misses <= data_misses + int'(dut.core.data_miss);
        end
    end

    if (USE_PLL_30) begin : check_pll_boot
        initial begin
            repeat (8) @(negedge clk);
            if (dut.clock_ready !== 1'b0 || dut.reset !== 1'b1)
                $fatal(1, "CPU left reset before PLL lock");
            @(posedge dut.clock_ready);
            repeat (14) @(negedge dut.sys_clk);
            if (dut.reset !== 1'b1)
                $fatal(1, "CPU startup reset released too early");
        end
    end

    initial begin
        while (cycles < 10000 && led_n !== 1'b0) begin
            @(negedge dut.sys_clk);
            cycles = cycles + 1;
        end
        if (led_n !== 1'b0 || retired < 400 || hits == 0 || misses == 0 || beats != 2 * misses)
            $fatal(1, "Smoke failure at cycle %0d, LED %b, retired %0d, hits %0d, misses %0d, beats %0d",
                   cycles, led_n, retired, hits, misses, beats);
        if (data_hits == 0 || data_misses == 0)
            $fatal(1, "Smoke test did not exercise data cache responses");
        $display("PASS: %0d cycles, %0d retired, I-cache %0d hits/%0d misses/%0d beats, D-cache %0d hits/%0d misses, LED A5",
                 cycles, retired, hits, misses, beats, data_hits, data_misses);
        $finish;
    end
endmodule
