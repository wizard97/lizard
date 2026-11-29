// Arbitrates the instruction and data ports. Memory ports use aligned 64-bit
// beats; keep the core's opaque bit and apply subword extraction at the edge.
module i9_game_bus #(
    parameter [22:0] APP_FLASH = 23'h100000,
    parameter [22:0] WAD_FLASH = 23'h200000,
    parameter [22:0] APP_LAST = 23'h0801f8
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
    input wire [63:0] ram_rdata,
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
    localparam [3:0] BOOT_FLASH=0, BOOT_READ=1, BOOT_RAM=2, BOOT_WRITE=3,
        IDLE=4, DECODE=5, RAM_SEND=6, RAM_WAIT=7, FLASH_SEND=8,
        FLASH_WAIT=9, READ_REPLY=10, REPLY=11;

    reg [3:0] state;
    reg [22:3] boot_addr;
    reg [63:0] write_word;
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

    assign booted = state >= IDLE;
    // The core's call outputs depend on ready. Grants never depend on call.
    assign request_ready[0] = state == IDLE && !prefer_data;
    assign request_ready[1] = state == IDLE && prefer_data;
    assign response_ready = state != REPLY ? 2'b00 : data_port ? 2'b10 : 2'b01;
    assign response = {operation, opaque, 2'b0, status,
                       operation == 0 ? length : 3'b0, reply_word};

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
    wire [63:0] shifted_read = read_word >> {offset, 3'b000};
    wire [63:0] masked_read;
    for (genvar lane = 0; lane < 8; lane = lane + 1) begin : lanes
        assign masked_read[8*lane +: 8] = mask[lane] ? shifted_read[8*lane +: 8] : 8'b0;
    end

    wire [22:3] game_flash_addr = WAD_FLASH[22:3] + addr[22:3];
    wire [22:3] boot_flash_addr = APP_FLASH[22:3] + boot_addr - 20'h40;
    assign ram_valid = state == BOOT_RAM || state == RAM_SEND;
    assign ram_write = state == BOOT_RAM || operation == 1;
    assign ram_addr = state == BOOT_RAM ? boot_addr : addr[22:3];
    assign ram_mask = state == BOOT_RAM ? 8'hff : mask << offset;
    assign ram_wdata = write_word;
    assign flash_valid = (state == BOOT_FLASH && ram_ready) || state == FLASH_SEND;
    assign flash_addr = state == BOOT_FLASH ? boot_flash_addr : game_flash_addr;

    wire pixels_region = addr[63:16] == 48'h0000_0000_2001;
    wire palette_region = addr[63:10] == 54'(64'h20020000 >> 10);
    wire video_store = state == DECODE && operation == 1 && !video_busy;
    assign pixels_we = video_store && pixels_region && length == 0 && offset == 0;
    assign palette_we = video_store && palette_region && length == 4 && addr[1:0] == 0;
    assign present = video_store && addr == 64'h20000010 && length == 0;
    assign pixels_addr = addr[15:3];
    assign palette_addr = addr[9:2];
    assign video_wdata = request_word;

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
                    write_word <= flash_data;
                    state <= BOOT_RAM;
                end
                BOOT_RAM: if (ram_ready) state <= BOOT_WRITE;
                BOOT_WRITE: if (ram_done) begin
                    boot_addr <= boot_addr + 1'b1;
                    state <= boot_addr == APP_LAST[22:3] ? IDLE : BOOT_FLASH;
                end
                IDLE: begin
                    prefer_data <= !prefer_data;
                    if (|(request_ready & request_call)) begin
                        data_port <= prefer_data;
                        {operation, opaque, addr, length, request_word} <= incoming;
                        state <= DECODE;
                    end
                end
                DECODE: begin
                    reply_word <= 0;
                    status <= 0;
                    state <= REPLY;
                    if (mask == 0 || operation > 1) begin
                        status <= 2;
                    end else if (misaligned) begin
                        status <= 1;
                    end else if (!(|addr[63:23])) begin
                        write_word <= request_word << {offset, 3'b000};
                        state <= RAM_SEND;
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
                    end else if (operation == 1 &&
                               ((pixels_region && length == 0) ||
                                (palette_region && length == 4) ||
                                (addr == 64'h20000010 && length == 0))) begin
                        if (video_busy) state <= DECODE;
                    end else begin
                        status <= 2;
                    end
                end
                RAM_SEND: if (ram_ready) state <= RAM_WAIT;
                RAM_WAIT: if (ram_done) begin
                    read_word <= ram_rdata;
                    state <= operation == 0 ? READ_REPLY : REPLY;
                end
                FLASH_SEND: if (flash_ready) state <= FLASH_WAIT;
                FLASH_WAIT: if (flash_done) begin
                    flash_cached <= 1;
                    cached_addr <= game_flash_addr;
                    cached_word <= flash_data;
                    read_word <= flash_data;
                    state <= READ_REPLY;
                end
                READ_REPLY: begin reply_word <= masked_read; state <= REPLY; end
                REPLY: if (response_call[data_port]) state <= IDLE;
                default: state <= BOOT_FLASH;
            endcase
        end
    end
endmodule
