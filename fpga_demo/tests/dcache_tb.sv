// Stall every channel independently. Conflict addresses share low index bits.
// Returned data varies by address and transaction, making stale words visible.
module tb;
    `include "mem_msg.svh"

    localparam int UNCACHED_BIT = 28;
`ifdef TEST_LINE_BITS
    localparam int ADDR_BITS = `TEST_LINE_BITS;
`else
    localparam int ADDR_BITS = 23;
`endif
    logic clk = 0, reset = 1, fence_request = 0;
    logic request_call, load_call, store_call, response_call, store_ack_call;
    request_t request, load_request, store_request;
    wire request_ready, load_ready, store_ready, response_ready, store_ack_ready;
    wire response_t response;
    wire memory_call, memory_response_call, fence_done, writeback_fault;
    wire cache_hit, cache_miss, cache_bypass, cache_refill, cache_writeback;
    wire cache_fill_wait, hit_under_refill, hit_under_writeback;
    wire request_t memory_request;
    logic memory_ready, memory_response_ready;
    response_t memory_response;
    wire line_write_valid, line_read_valid, load_hint_admit, load_hint_valid;
    wire [1:0] load_hint_tag;
    wire [ADDR_BITS-1:0] line_write_address, line_read_address;
    wire [511:0] line_write_data;
    logic line_write_ready, line_read_ready, line_write_done, line_read_done;
    logic line_write_failed, line_read_failed;
    logic [511:0] line_read_data;
    logic [ADDR_BITS-1:0] inspect_address;
    wire [8:0] inspect_byte;
    checked_cache pair(.*);

    int beats = 0, reads = 0, writes = 0, delay_count = 0;
    int hits = 0, misses = 0, bypasses = 0, writebacks = 0, fences = 0;
    int overlap = 0, secondary = 0, replies = 0, faults = 0;
    request_t pending;
    logic [63:0] word;
    logic [1:0] status;
    function automatic request_t transaction(input bit store);
        logic [63:0] address;
        logic [2:0] size;
        size = 3'(1 << $urandom_range(3));
        address = 64'($urandom_range(15)) * 8 + 64'($urandom_range(3)) * 65536;
        if (ADDR_BITS > 23) address[24:23] = 2'($urandom);
        if (size != 0) address += 64'($urandom_range(7)) & ~(64'(size)-1);
        if ($urandom_range(25) == 0) address[UNCACHED_BIT] = 1;
        if ($urandom_range(26) == 0) address[0] = 1;
        transaction = {3'b0, store, 1'($urandom), address, size,
                       store ? {$urandom, $urandom} : 64'($urandom_range(1))};
    endfunction

    initial begin
        for (int cycle=0; cycle<80000; cycle++) begin
            reset = cycle < 3;
            if (cycle % 12000 == 10000) fence_request = 1;
            response_call = $urandom_range(4) != 0;
            store_ack_call = $urandom_range(4) != 0;
            memory_ready = beats == 0 && $urandom_range(3) != 0;
            memory_response_ready = beats > 0 && delay_count == 0 && $urandom_range(3) != 0;
            word = pending.addr ^ (64'(replies) << 32) ^ 64'(beats)*64'h1324597680abcdef;
            memory_response = {pending.opcode, pending.opaque, 2'b0, status, pending.length, word};
            line_write_ready = writes == 0 && $urandom_range(3) != 0;
            line_read_ready = reads == 0 && $urandom_range(3) != 0;
            line_write_done = writes == 1;
            line_read_done = reads == 1;
            line_write_failed = cycle > 78000 && line_write_done;
            line_read_failed = line_read_done && $urandom_range(37) == 0;
            if (line_read_done)
                for (int b=0; b<16; b++) line_read_data[b*32 +: 32] = $urandom;
            inspect_address = ADDR_BITS'($urandom_range(3))*65536 + ADDR_BITS'($urandom_range(127));
            request = transaction(1'($urandom));
            load_request = transaction(0);
            store_request = transaction(1);
            if ($urandom_range(3) == 0) store_request.addr = load_request.addr;
            #1;
`ifdef QUEUED
            load_call = load_ready && $urandom_range(3) != 0;
            store_call = store_ready && $urandom_range(2) == 0;
`else
            request_call = request_ready && $urandom_range(4) != 0;
`endif
            #1;
            if (cache_hit) hits++;
            if (cache_miss) misses++;
            if (cache_bypass) bypasses++;
            if (cache_writeback) writebacks++;
            if (hit_under_refill || hit_under_writeback) overlap++;
            if (response_ready && response_call) replies++;
            if (writeback_fault) faults++;
            if (fence_done) fences++;
            if (delay_count > 0) delay_count--;
            if (memory_response_call) beats--;
            if (memory_call) begin
                assert (beats == 0);
                pending = memory_request;
                delay_count = $urandom_range(6);
                status = 0;
                beats = 1;
`ifdef QUEUED
                if (cache_refill) beats = 8;
`else
                if (cycle > 78000 && cache_writeback) status = 2;

                if (cache_refill && pending.opcode == READ && $urandom_range(63) == 0) begin
                    status = 2;
                    beats = 1;
                end
`endif
            end
`ifdef QUEUED
            if (writes > 0) writes--;
            if (reads > 0) reads--;
            if (line_write_valid && line_write_ready) writes = $urandom_range(15, 3);
            if (line_read_valid && line_read_ready) begin
                reads = $urandom_range(20, 3);
                secondary++;
            end
`endif
            clk = 1;
            #1;
            clk = 0;
            if (fence_done) fence_request = 0;
            #1;
        end
        $display("D-cache hits=%0d misses=%0d bypasses=%0d writebacks=%0d fences=%0d overlap=%0d secondary=%0d replies=%0d",
                 hits, misses, bypasses, writebacks, fences, overlap, secondary, replies);
        assert (hits > 100 && misses > 100 && bypasses > 10 && writebacks > 100);
        assert (fences >= 6 && overlap > 0 && replies > 100 && faults > 0);
`ifdef QUEUED
        assert (secondary > 10);
`endif
        $display("PASS D-cache");
        $finish;
    end
endmodule
