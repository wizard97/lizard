module lizard_i9_playable (
    input wire clk,
    input wire [7:0] buttons_n,
    output wire led_n,
    output wire dram_clk,
    output wire [2:0] dram_command,
    output wire [1:0] dram_bank,
    output wire [10:0] dram_addr,
    inout wire [31:0] dram_dq,
    output wire flash_cs_n, flash_mosi,
    input wire flash_miso,
    output wire [3:0] tmds
`ifdef I9_SIM
    , input wire sim_serial_clk,
    output wire sim_flash_sck, sim_booted, sim_debug_call,
    output wire [63:0] sim_debug,
    input wire [31:0] sim_dram_in,
    output wire [31:0] sim_dram_out,
    output wire sim_dram_oe
`endif
);
    wire serial_clk, pll_lock;
`ifdef I9_SIM
    assign serial_clk = sim_serial_clk;
    assign pll_lock = 1;
`else
    i9_video_pll video_pll (.ref_clk(clk), .serial_clk(serial_clk), .locked(pll_lock));
`endif

    reg [3:0] startup = 0;
    wire reset = !(&startup);
    always @(posedge clk)
        if (reset)
            startup <= startup + 1'b1;

    (* async_reg = "true" *) reg [1:0] video_running = 0;
    always @(posedge serial_clk or negedge pll_lock)
        if (!pll_lock)
            video_running <= 0;
        else
            video_running <= {video_running[0], !reset};

    ODDRX1F forward_dram_clk (
        .SCLK(clk), .RST(1'b0), .D0(1'b0), .D1(1'b1), .Q(dram_clk)
    );

    wire booted, debug_call;
    wire [63:0] debug_value;
    reg active;
    always @(posedge clk)
        if (reset)
            active <= 0;
        else if (debug_call) begin
            if (debug_value[63:56] == 8'h11)
                active <= 1;
            if (debug_value[63:56] == 8'hef || debug_value[63:60] == 4'hf)
                active <= 0;
        end
    assign led_n = !active;

    wire [1:0] request_call, request_ready, response_call, response_ready;
    wire [135:0] request0, request1;
    wire [75:0] response;
    lizard_cached #(.DATA_PIPE(2'b01), .DCACHE_INDEX_BITS(9)) core (
        .clk(clk), .reset(!booted),
        .mb_send_0_call(request_call[0]), .mb_send_0_rdy(request_ready[0]),
        .mb_send_0_msg(request0),
        .mb_recv_0_call(response_call[0]), .mb_recv_0_rdy(response_ready[0]),
        .mb_recv_0_msg(response),
        .mb_send_1_call(request_call[1]), .mb_send_1_rdy(request_ready[1]),
        .mb_send_1_msg(request1),
        .mb_recv_1_call(response_call[1]), .mb_recv_1_rdy(response_ready[1]),
        .mb_recv_1_msg(response),
        .db_send_call(debug_call), .db_send_rdy(1'b1), .db_send_msg(debug_value),
        .db_recv_call(), .db_recv_rdy(1'b0), .db_recv_msg(64'b0),
        .cache_hit(), .cache_miss(), .cache_fill_wait(), .cache_requests(),
        .cache_request_lost(), .retired(),
        .data_hit(), .data_miss(), .data_bypass(), .data_refill(), .data_writeback(),
        .data_fill_wait(), .data_writeback_fault(), .data_fence_active(),
        .data_hit_under_refill(), .data_hit_under_writeback()
`ifdef VERILATOR
        , .disable_core_turnover(1'b0), .inspect_address(23'b0), .inspect_byte(),
        .live_loads(), .data_request_accepted()
`endif
    );

    wire ram_valid, ram_write, ram_ready, ram_done, dram_dq_oe;
    wire [22:3] ram_addr, flash_addr;
    wire [7:0] ram_mask, buttons, palette_addr;
    wire [63:0] ram_wdata, ram_rdata, flash_data, video_wdata;
    wire [31:0] dram_dq_out;
    wire flash_valid, flash_ready, flash_done, flash_sck;
    wire [47:0] microseconds;
    wire pixels_we, palette_we, present, video_busy;
    wire [12:0] pixels_addr;

    i9_game_bus bus (
        .clk(clk), .reset(reset), .booted(booted),
        .request_call(request_call), .request_ready(request_ready),
        .request0(request0), .request1(request1), .response_call(response_call),
        .response_ready(response_ready), .response(response),
        .ram_valid(ram_valid), .ram_write(ram_write), .ram_addr(ram_addr),
        .ram_mask(ram_mask), .ram_wdata(ram_wdata), .ram_ready(ram_ready),
        .ram_done(ram_done), .ram_rdata(ram_rdata), .flash_valid(flash_valid),
        .flash_addr(flash_addr), .flash_ready(flash_ready), .flash_done(flash_done),
        .flash_data(flash_data), .buttons(buttons), .microseconds(microseconds),
        .video_busy(video_busy), .pixels_we(pixels_we), .palette_we(palette_we),
        .present(present), .pixels_addr(pixels_addr), .palette_addr(palette_addr),
        .video_wdata(video_wdata)
    );

    wire [31:0] dram_dq_in;
`ifdef I9_SIM
    assign dram_dq_in = sim_dram_in;
    assign sim_dram_out = dram_dq_out;
    assign sim_dram_oe = dram_dq_oe;
`else
    assign dram_dq = dram_dq_oe ? dram_dq_out : 32'bz;
    assign dram_dq_in = dram_dq;
`endif
    i9_sdram memory (
        .clk(clk), .reset(reset), .valid(ram_valid), .write(ram_write),
        .addr(ram_addr), .mask(ram_mask), .wdata(ram_wdata), .ready(ram_ready),
        .done(ram_done), .rdata(ram_rdata), .command(dram_command),
        .bank(dram_bank), .address(dram_addr), .dq_oe(dram_dq_oe),
        .dq_out(dram_dq_out), .dq_in(dram_dq_in)
    );

    i9_spi_read flash (
        .clk(clk), .reset(reset), .valid(flash_valid), .addr(flash_addr),
        .ready(flash_ready), .done(flash_done), .data(flash_data),
        .cs_n(flash_cs_n), .sck(flash_sck), .mosi(flash_mosi), .miso(flash_miso)
    );
`ifdef I9_SIM
    assign sim_flash_sck = flash_sck;
    assign sim_booted = booted;
    assign sim_debug = debug_value;
    assign sim_debug_call = debug_call;
`else
    USRMCLK flash_clock (.USRMCLKI(flash_sck), .USRMCLKTS(1'b0));
`endif

    i9_game_io gpio (
        .clk(clk), .reset(reset), .buttons_n(buttons_n),
        .buttons(buttons), .microseconds(microseconds)
    );
    i9_video video (
        .clk(clk), .reset(reset), .pixels_we(pixels_we), .palette_we(palette_we),
        .present(present), .pixels_addr(pixels_addr), .palette_addr(palette_addr),
        .wdata(video_wdata), .busy(video_busy), .serial_clk(serial_clk),
        .video_reset(!video_running[1]), .tmds(tmds)
    );
endmodule
