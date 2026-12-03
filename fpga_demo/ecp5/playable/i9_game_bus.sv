// Arbitrates the instruction and data ports. Memory ports use aligned 64-bit
// beats; keep the core's opaque bit and apply subword extraction at the edge.
module i9_game_bus #(
    parameter [22:0] APP_FLASH = 23'h100000,
    parameter [22:0] WAD_FLASH = 23'h200000,
    parameter [22:0] APP_LAST = 23'h0801f8,
    parameter bit LINE_TRANSFERS = 0
) (
    input wire clk, reset,
    output wire booted,
    input wire [1:0] request_call,
    output wire [1:0] request_ready,
    input wire [135:0] request0, request1,
    input wire [1:0] response_call,
    output wire [1:0] response_ready,
    output wire [75:0] response,
    output wire ram_valid, ram_write,
    output wire [22:3] ram_addr,
    output wire [7:0] ram_mask,
    output wire [63:0] ram_wdata,
    input wire ram_ready, ram_done,
    input wire [127:0] ram_rdata,
    output wire flash_valid,
    output wire [22:3] flash_addr,
    input wire flash_ready, flash_done,
    input wire [63:0] flash_data,
    input wire [7:0] buttons,
    input wire [47:0] microseconds,
    input wire video_busy,
    output wire pixels_we, palette_we, present,
    output wire [12:0] pixels_addr,
    output wire [7:0] palette_addr,
    output wire [63:0] video_wdata
);
    localparam [4:0] BOOT_FLASH=0, BOOT_READ=1, BOOT_RAM=2, BOOT_WRITE=3,
        IDLE=4, DECODE=5, RAM_WAIT=7, FLASH_SEND=8,
        FLASH_WAIT=9, READ_REPLY=10, REPLY=11, DMA_READ=6,
        DMA_WAIT=12, DMA_LOW=13, DMA_HIGH=14, DMA_PRESENT=15,
        LINE_LOOKUP=16, LINE_READ=17, LINE_WAIT=18, LINE_LOW=19, LINE_HIGH=20,
        LINE_WRITE=21, LINE_WRITE_WAIT=22, LINE_WRITE_NEXT=23, LINE_WRITE_REPLY=24;
    localparam [3:0] READ_LINE=2, WRITE_LINE=3;

    reg line_hit;

    localparam integer STATE_BITS = 5;
    reg [STATE_BITS-1:0] state;
    reg [22:3] boot_addr;
    reg [63:0] boot_word;
    reg [63:0] request_word;
    reg [63:0] addr;
    reg [2:0] length;
    reg [3:0] operation;
    reg opaque, data_port, prefer_data;
    reg [63:0] read_word, reply_word;
    reg [1:0] status;
    reg flash_cached;
    reg [22:3] cached_addr;
    reg [63:0] cached_word;
    reg [22:4] dma_source;
    reg [12:1] dma_line;

    // Write-through second-level cache. One SDRAM read fills both beats of
    // an L1 cache line. Hash the physical page bits into the set index to
    // reduce aliases between code, the stack and the heap.
    localparam integer L2_SETS = 1024;
    reg [9:0] l2_tags [0:L2_SETS-1];
    reg [63:0] l2_low [0:L2_SETS-1], l2_high [0:L2_SETS-1];
    reg [9:0] l2_index, clear_index;
    reg clearing;
    reg [9:0] lookup_tag;
    reg [63:0] lookup_low, lookup_high;
    wire l2_hit = lookup_tag == {1'b1, addr[22:14]};

    assign booted = state >= IDLE;
    // The core's call outputs depend on ready. Grants never depend on call.
    wire taking_reply = state == REPLY && response_call[data_port];
    wire can_accept = state == IDLE || taking_reply;
    wire line_write_next = LINE_TRANSFERS && state == LINE_WRITE_NEXT;
    assign request_ready[0] = (can_accept && !prefer_data) || (line_write_next && !data_port);
    assign request_ready[1] = (can_accept && prefer_data) || (line_write_next && data_port);
    wire line_read_reply = LINE_TRANSFERS && (state == LINE_LOW || state == LINE_HIGH);
    wire line_write_reply = LINE_TRANSFERS && state == LINE_WRITE_REPLY;
    wire [63:0] line_low = line_hit ? lookup_low : ram_rdata[63:0];
    wire [63:0] line_high = line_hit ? lookup_high : ram_rdata[127:64];
    assign response_ready = state == REPLY || line_read_reply || line_write_reply ?
                            (data_port ? 2'b10 : 2'b01) : 2'b00;
    assign response = {operation, opaque, 2'b0, status,
                       operation == 0 ? length : 3'b0,
                       line_read_reply ? (state == LINE_LOW ? line_low : line_high) : reply_word};

    wire [135:0] incoming = request_call[1] && request_ready[1] ? request1 : request0;
    wire [2:0] offset = addr[2:0];
    reg [7:0] mask;
    always @* begin
        case (length)
            0: mask = 8'hff;
            1: mask = 8'h01;
            2: mask = 8'h03;
            4: mask = 8'h0f;
            default: mask = 0;
        endcase
    end
    wire misaligned = |(offset & {mask[7], mask[3], mask[1]});
    wire [63:0] dram_beat = addr[3] ? ram_rdata[127:64] : ram_rdata[63:0];
    wire [63:0] cached_beat = addr[3] ? lookup_high : lookup_low;
    wire [63:0] shifted_read = read_word >> {offset, 3'b000};
    wire [63:0] masked_read;
    for (genvar lane = 0; lane < 8; lane = lane + 1) begin : lanes
        assign masked_read[8*lane +: 8] = mask[lane] ? shifted_read[8*lane +: 8] : 8'b0;
    end

    wire [22:3] game_flash_addr = WAD_FLASH[22:3] + addr[22:3];
    wire [22:3] boot_flash_addr = APP_FLASH[22:3] + boot_addr - 20'h40;
    wire ram_access = state == DECODE && !(|addr[63:23]) &&
                      mask != 0 && operation <= 1 && !misaligned;
    wire accept_write = ram_access && operation == 1 && ram_ready;
    wire accept_read_hit = ram_access && operation == 0 && l2_hit;
    wire line_read_send = LINE_TRANSFERS && state == LINE_READ && !l2_hit;
    wire line_write_send = LINE_TRANSFERS && state == LINE_WRITE;
    wire fill_l2 = (state == RAM_WAIT || (LINE_TRANSFERS && state == LINE_WAIT)) && ram_done;
    assign ram_valid = state == BOOT_RAM || state == DMA_READ || line_read_send || line_write_send ||
                       (ram_access && (operation == 1 || !l2_hit));
    assign ram_write = state == BOOT_RAM || line_write_send || (state == DECODE && operation == 1);
    assign ram_addr = state == BOOT_RAM ? boot_addr :
                      state == DMA_READ ? {dma_source, 1'b0} : addr[22:3];
    assign ram_mask = state == BOOT_RAM || line_write_send ? 8'hff : mask << offset;
    assign ram_wdata = state == BOOT_RAM ? boot_word :
                       line_write_send ? request_word : request_word << {offset, 3'b000};
    assign flash_valid = (state == BOOT_FLASH && ram_ready) || state == FLASH_SEND;
    assign flash_addr = state == BOOT_FLASH ? boot_flash_addr : game_flash_addr;

    wire pixels_region = addr[63:16] == 48'h0000_0000_2001;
    wire palette_region = addr[63:10] == 54'(64'h20020000 >> 10);
    wire video_store = state == DECODE && operation == 1 && !video_busy;
    wire dma_pixels = state == DMA_LOW || state == DMA_HIGH;
    assign pixels_we = dma_pixels || (video_store && pixels_region && length == 0 && offset == 0);
    assign palette_we = video_store && palette_region && length == 4 && addr[1:0] == 0;
    assign present = state == DMA_PRESENT || (video_store && addr == 64'h20000010 && length == 0);
    assign pixels_addr = dma_pixels ? {dma_line, state == DMA_HIGH} : addr[15:3];
    assign palette_addr = addr[9:2];
    assign video_wdata = state == DMA_LOW ? ram_rdata[63:0] :
                         state == DMA_HIGH ? ram_rdata[127:64] : request_word;

    wire request_accepted = |(request_ready & request_call);
    wire [22:0] input_address = incoming[67 +: 23];
    wire [9:0] input_index = input_address[13:4] ^ {1'b0, input_address[22:14]};
    wire [9:0] ram_index = addr[13:4] ^ {1'b0, addr[22:14]};
    wire line_lookup = LINE_TRANSFERS && state == LINE_LOOKUP;
    wire line_invalidate = line_write_send && ram_ready && !addr[3];
    wire update_l2 = accept_write && l2_hit && length == 0;
    always @(posedge clk) begin
        if (reset) begin
            clear_index <= 0;
            clearing <= 1;
        end else if (clearing) begin
            clear_index <= clear_index + 1'b1;
            if (&clear_index)
                clearing <= 0;
        end

        // The instruction/data ports are held in reset while this 1024-cycle
        // tag sweep overlaps the SDRAM power-up delay.
        if (clearing)
            l2_tags[clear_index] <= 0;
        else if (fill_l2)
            l2_tags[l2_index] <= {1'b1, addr[22:14]};
        else if (line_invalidate)
            l2_tags[ram_index] <= 0;
        else if (accept_write && l2_hit && length != 0)
            l2_tags[l2_index] <= 0;

        if (fill_l2 || (update_l2 && !addr[3]))
            l2_low[l2_index] <= fill_l2 ? ram_rdata[63:0] : request_word;
        if (fill_l2 || (update_l2 && addr[3]))
            l2_high[l2_index] <= fill_l2 ? ram_rdata[127:64] : request_word;

        if (request_accepted || line_lookup) begin
            l2_index <= line_lookup ? ram_index : input_index;
            lookup_tag <= l2_tags[line_lookup ? ram_index : input_index];
            lookup_low <= l2_low[line_lookup ? ram_index : input_index];
            lookup_high <= l2_high[line_lookup ? ram_index : input_index];
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            state <= BOOT_FLASH;
            boot_addr <= 20'h40;
            data_port <= 0;
            prefer_data <= 0;
            flash_cached <= 0;
        end else begin
            case (state)
                BOOT_FLASH: if (flash_ready && ram_ready) state <= BOOT_READ;
                BOOT_READ: if (flash_done) begin
                    boot_word <= flash_data;
                    state <= BOOT_RAM;
                end
                BOOT_RAM: if (ram_ready) state <= BOOT_WRITE;
                BOOT_WRITE: if (ram_done) begin
                    boot_addr <= boot_addr + 1'b1;
                    state <= boot_addr == APP_LAST[22:3] ? IDLE : BOOT_FLASH;
                end
                IDLE, REPLY: if (can_accept) begin
                    if (request_accepted) begin
                        data_port <= prefer_data;
                        prefer_data <= !prefer_data;
                        {operation, opaque, addr, length, request_word} <= incoming;
                        state <= DECODE;
                    end else begin
                        // The other port had first choice on the reply edge.
                        // The replying port can send a second beat next cycle.
                        prefer_data <= taking_reply ? data_port : !prefer_data;
                        state <= IDLE;
                    end
                end
                DECODE: begin
                    reply_word <= 0;
                    status <= 0;
                    state <= REPLY;
                    if (LINE_TRANSFERS && (operation == READ_LINE || operation == WRITE_LINE) &&
                        !(|addr[63:23]) && addr[5:0] == 0 && length == 0) begin
                        state <= operation == READ_LINE ? LINE_READ : LINE_WRITE;
                    end else if (mask == 0 || operation > 1) begin
                        status <= 2;
                    end else if (misaligned) begin
                        status <= 1;
                    end else if (!(|addr[63:23])) begin
                        if (accept_read_hit) begin
                            if (length == 0)
                                reply_word <= cached_beat;
                            else begin
                                read_word <= cached_beat;
                                state <= READ_REPLY;
                            end
                        end else if (!ram_ready) begin
                            state <= DECODE;
                        end else if (operation == 0) begin
                            state <= RAM_WAIT;
                        end
                        // At this point a store has been accepted by the
                        // SDRAM controller. A read miss waits for it to drain.
                        // Hit data is already updated or invalidated above.
                    end else if (addr >= 64'h10000000 && addr < 64'h10600000 && operation == 0) begin
                        if (flash_cached && cached_addr == game_flash_addr) begin
                            read_word <= cached_word;
                            state <= READ_REPLY;
                        end else begin
                            state <= FLASH_SEND;
                        end
                    end else if (operation == 0 && addr == 64'h20000000 && length == 0) begin
                        reply_word <= {56'b0, buttons};
                    end else if (operation == 0 && addr == 64'h20000008 && length == 0) begin
                        reply_word <= {16'b0, microseconds};
                    end else if (operation == 0 && addr == 64'h20000010 && length == 0) begin
                        reply_word <= {63'b0, video_busy};
                    end else if (operation == 0 && addr == 64'h20000020 && length == 0) begin
                        // A blocking read behind the DMA command lets the
                        // guest reuse its source buffer once the copy drains.
                        reply_word <= 0;
                    end else if (operation == 1 && addr == 64'h20000018 && length == 0) begin
                        if (request_word[3:0] != 0 || request_word > (64'h800000 - 64000)) begin
                            status <= 2;
                        end else if (video_busy) begin
                            state <= DECODE;
                        end else begin
                            dma_source <= request_word[22:4];
                            dma_line <= 0;
                            state <= DMA_READ;
                        end
                    end else if (operation == 1 &&
                               ((pixels_region && length == 0) ||
                                (palette_region && length == 4) ||
                                (addr == 64'h20000010 && length == 0))) begin
                        if (video_busy) state <= DECODE;
                    end else begin
                        status <= 2;
                    end
                end
                RAM_WAIT: if (ram_done) begin
                    if (length == 0) begin
                        reply_word <= dram_beat;
                        state <= REPLY;
                    end else begin
                        read_word <= dram_beat;
                        state <= READ_REPLY;
                    end
                end
                // Both halves of the SDRAM's native 16 B read can
                // drain through the cache port before the next sub-burst.
                LINE_LOOKUP: state <= LINE_READ;
                LINE_READ: if (l2_hit || ram_ready) begin
                    line_hit <= l2_hit;
                    state <= l2_hit ? LINE_LOW : LINE_WAIT;
                end
                LINE_WAIT: if (ram_done) state <= LINE_LOW;
                LINE_LOW: if (response_call[data_port]) state <= LINE_HIGH;
                LINE_HIGH: if (response_call[data_port]) begin
                    if (&addr[5:4]) state <= IDLE;
                    else begin
                        addr[5:4] <= addr[5:4] + 1'b1;
                        state <= LINE_LOOKUP;
                    end
                end
                LINE_WRITE: if (ram_ready) state <= LINE_WRITE_WAIT;
                LINE_WRITE_WAIT: if (ram_done)
                    state <= (&addr[5:3]) ? LINE_WRITE_REPLY : LINE_WRITE_NEXT;
                LINE_WRITE_NEXT: if (request_accepted) begin
                    request_word <= incoming[63:0];
                    addr[5:3] <= addr[5:3] + 1'b1;
                    state <= LINE_WRITE;
                end
                LINE_WRITE_REPLY: if (response_call[data_port]) state <= IDLE;
                DMA_READ: if (ram_ready) state <= DMA_WAIT;
                DMA_WAIT: if (ram_done) state <= DMA_LOW;
                DMA_LOW: state <= DMA_HIGH;
                DMA_HIGH: begin
                    dma_source <= dma_source + 1'b1;
                    dma_line <= dma_line + 1'b1;
                    state <= dma_line == 3999 ? DMA_PRESENT : DMA_READ;
                end
                DMA_PRESENT: state <= REPLY;
                FLASH_SEND: if (flash_ready) state <= FLASH_WAIT;
                FLASH_WAIT: if (flash_done) begin
                    flash_cached <= 1;
                    cached_addr <= game_flash_addr;
                    cached_word <= flash_data;
                    read_word <= flash_data;
                    state <= READ_REPLY;
                end
                READ_REPLY: begin reply_word <= masked_read; state <= REPLY; end
                default: state <= BOOT_FLASH;
            endcase
        end
    end
endmodule
