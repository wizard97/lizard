module i9_game_bus_tb;
    reg clk = 0;
    always #5 clk = !clk;
    reg reset = 1;
    wire booted;
    reg [1:0] request_call = 0, response_call = 0;
    wire [1:0] request_ready, response_ready;
    reg [135:0] request [0:1];
    wire [75:0] response;
    wire ram_valid, ram_write, ram_ready, ram_done;
    wire [22:3] ram_addr;
    wire [7:0] ram_mask;
    wire [63:0] ram_wdata;
    reg [127:0] ram_rdata;
    wire flash_valid;
    reg flash_done = 0;
    wire pixels_we, present;
    wire [12:0] pixels_addr;
    wire [63:0] video_wdata;
    integer pixels_written = 0, frames_presented = 0;

    function automatic [63:0] pixel_word(input integer index);
        return {32'hc0decafe, 32'(index)};
    endfunction
    integer startup = 0, countdown = 0, reads = 0;
    reg [22:3] pending_addr;
    reg [7:0] pending_mask;
    reg [63:0] pending_data;
    reg pending_write;
    reg [127:0] ram [0:524287];
    assign ram_ready = startup >= 2100 && countdown == 0;
    assign ram_done = countdown == 1;

    i9_game_bus #(.APP_LAST(23'h200)) dut (
        .clk(clk), .reset(reset), .booted(booted),
        .request_call(request_call), .request_ready(request_ready),
        .request0(request[0]), .request1(request[1]),
        .response_call(response_call), .response_ready(response_ready), .response(response),
        .ram_valid(ram_valid), .ram_write(ram_write), .ram_addr(ram_addr),
        .ram_mask(ram_mask), .ram_wdata(ram_wdata), .ram_ready(ram_ready),
        .ram_done(ram_done), .ram_rdata(ram_rdata),
        .flash_valid(flash_valid), .flash_addr(), .flash_ready(1'b1),
        .flash_done(flash_done), .flash_data(64'b0), .buttons(8'b0), .microseconds(48'b0),
        .video_busy(1'b0), .pixels_we(pixels_we), .palette_we(), .present(present),
        .pixels_addr(pixels_addr), .palette_addr(), .video_wdata(video_wdata)
    );

    always @(posedge clk) begin
        if (pixels_we) begin
            assert(pixels_addr == 13'(pixels_written));
            assert(video_wdata == pixel_word(pixels_written));
            pixels_written <= pixels_written + 1;
        end
        if (present) begin
            assert(pixels_written == 8000);
            frames_presented <= frames_presented + 1;
        end
        if (reset) begin
            startup <= 0;
            countdown <= 0;
            flash_done <= 0;
        end else begin
            startup <= startup + 1;
            flash_done <= flash_valid;
            if (ram_valid && ram_ready) begin
                pending_addr <= ram_addr;
                pending_mask <= ram_mask;
                pending_data <= ram_wdata;
                pending_write <= ram_write;
                ram_rdata <= ram[ram_addr[22:4]];
                if (!ram_write)
                    reads <= reads + 1;
                countdown <= 7;
            end else if (countdown != 0) begin
                countdown <= countdown - 1;
                if (ram_done && pending_write)
                    for (integer i = 0; i < 8; i = i + 1)
                        if (pending_mask[i])
                            ram[pending_addr[22:4]][64*int'(pending_addr[3]) + 8*i +: 8]
                                <= pending_data[8*i +: 8];
            end
        end
    end

    task automatic access(input integer port, input bit write,
                          input [63:0] addr, input [2:0] size,
                          input [63:0] data, expected, input [1:0] status = 0);
        while (!request_ready[port])
            @(negedge clk);
        request[port] = {3'b0, write, 1'b1, addr, size, data};
        request_call[port] = 1;
        @(negedge clk);
        request_call[port] = 0;
        while (!response_ready[port])
            @(negedge clk);
        assert(response == {3'b0, write, 1'b1, 2'b0, status, write ? 3'b0 : size, expected})
            else $fatal(1, "Bad reply for port %0d addr %h: %h", port, addr, response);
        response_call[port] = 1;
        @(negedge clk);
        response_call[port] = 0;
    endtask

    initial begin
        // The two lines hash to the same index.
        ram[19'h00100] = 128'h1122334455667788_0123456789abcdef;
        ram[19'h00501] = 128'hc0ffee9900002222_8765432100001111;
        for (integer line = 0; line < 4000; line = line + 1)
            ram[19'h01000 + 19'(line)] = {pixel_word(2*line + 1), pixel_word(2*line)};
        repeat (4) @(negedge clk);
        reset = 0;
        while (!booted)
            @(negedge clk);
        access(0, 0, 64'h1000, 0, 0, 64'h0123456789abcdef);
        access(0, 0, 64'h1008, 0, 0, 64'h1122334455667788);
        assert(reads == 1);

        access(1, 1, 64'h1008, 0, 64'hfeed5bad12345678, 0);
        assert(!ram_ready);
        access(0, 0, 64'h1008, 0, 0, 64'hfeed5bad12345678);
        assert(reads == 1);

        access(1, 1, 64'h100a, 2, 64'h9876, 0);
        access(1, 0, 64'h1008, 0, 0, 64'hfeed5bad98765678);
        assert(reads == 2);

        access(0, 0, 64'h5018, 0, 0, 64'hc0ffee9900002222);
        access(1, 0, 64'h1000, 0, 0, 64'h0123456789abcdef);
        assert(reads == 4);

        reset = 1;
        repeat (4) @(negedge clk);
        reset = 0;
        ram[19'h00100][63:0] = 64'h5ea15ea15ea15ea1;
        while (!booted)
            @(negedge clk);
        access(0, 0, 64'h1000, 0, 0, 64'h5ea15ea15ea15ea1);
        assert(reads == 5);

        access(1, 1, 64'h20000018, 0, 64'h10008, 0, 2);
        access(1, 1, 64'h20000018, 0, 64'h7fff00, 0, 2);
        assert(pixels_written == 0 && frames_presented == 0);
        access(1, 1, 64'h20000018, 0, 64'h10000, 0);
        assert(pixels_written == 8000 && frames_presented == 1 && reads == 4005);
        access(1, 0, 64'h20000020, 0, 0, 0);

        $display("PASS: SDRAM line reuse, write-through, masked write, alias, reset and frame DMA");
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1, "Timed out");
    end
endmodule
