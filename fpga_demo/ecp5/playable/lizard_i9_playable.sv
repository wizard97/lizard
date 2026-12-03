module lizard_i9_playable #(
    parameter integer DIRECTION_INDEX_BITS = 8,
    parameter integer SYS_MHZ = 30,
    parameter integer ICACHE_INDEX_BITS = 10,
    parameter integer DCACHE_INDEX_BITS = 11,
    parameter [1:0] DATA_PIPE = 2'b01,
    parameter bit REQUEST_FIFO_BYPASS = 0,
    parameter integer SYS_KHZ = 1000 * SYS_MHZ
) (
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
    , input wire sim_sys_clk, sim_serial_clk,
    output wire sim_flash_sck, sim_booted, sim_debug_call,
    output wire [63:0] sim_debug,
    output wire [47:0] sim_microseconds,
    output wire [6:0] sim_profile,
    output wire [3:0] sim_branch_event,
    output wire sim_frame_present, sim_frame_dma, sim_data_fence,
    input wire [31:0] sim_dram_in,
    output wire [31:0] sim_dram_out,
    output wire sim_dram_oe
`endif
);
    wire sys_clk, sys_lock, serial_clk, video_lock;
`ifdef I9_SIM
    assign sys_clk = sim_sys_clk;
    assign serial_clk = sim_serial_clk;
    assign sys_lock = 1;
    assign video_lock = 1;
`else
    if (SYS_MHZ == 35 || SYS_KHZ != 1000 * SYS_MHZ) begin : clock35
        i9_pll_35 #(.CLOCK_KHZ(SYS_KHZ)) core_pll
            (.ref_clk(clk), .sys_clk(sys_clk), .locked(sys_lock));
    end else if (SYS_MHZ == 33) begin : clock33
        i9_pll_33 core_pll (.ref_clk(clk), .sys_clk(sys_clk), .locked(sys_lock));
    end else begin : clock30
        i9_pll_30 core_pll (.ref_clk(clk), .feedback_out(), .sys_clk(sys_clk), .locked(sys_lock));
    end
    i9_video_pll video_pll (.ref_clk(clk), .serial_clk(serial_clk), .locked(video_lock));
`endif

    (* async_reg = "true" *) reg [1:0] sys_running = 0;
    always @(posedge sys_clk or negedge sys_lock)
        if (!sys_lock)
            sys_running <= 0;
        else
            sys_running <= {sys_running[0], 1'b1};

    reg [3:0] startup = 0;
    wire reset = !sys_running[1] || !(&startup);
    always @(posedge sys_clk)
        if (!sys_running[1])
            startup <= 0;
        else if (reset)
            startup <= startup + 1'b1;

    (* async_reg = "true" *) reg [1:0] pixels_running = 0;
    always @(posedge clk or posedge reset)
        if (reset)
            pixels_running <= 0;
        else
            pixels_running <= {pixels_running[0], 1'b1};
    wire pixel_reset = !pixels_running[1];
    wire serializer_enable = video_lock && !pixel_reset;
    (* async_reg = "true" *) reg [1:0] video_running = 0;
    always @(posedge serial_clk or negedge serializer_enable)
        if (!serializer_enable)
            video_running <= 0;
        else
            video_running <= {video_running[0], 1'b1};

    ODDRX1F forward_dram_clk (
        .SCLK(sys_clk), .RST(1'b0), .D0(1'b0), .D1(1'b1), .Q(dram_clk)
    );

    wire booted, debug_call;
    wire [63:0] debug_value;
    reg active;
    always @(posedge sys_clk)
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
    wire instruction_wait, data_wait, retired, data_fence;
`ifdef LIZARD_LINE_TRANSFERS
    wire [1:0] cache_call, cache_ready, cache_take, cache_reply_ready;
    wire [135:0] cache_request [0:1];
    wire [75:0] cache_reply [0:1];
    lizard_line_port instruction_line (
        .clk(sys_clk), .reset(!booted), .cache_call(cache_call[0]), .cache_take(cache_take[0]),
        .cache_request(cache_request[0]), .cache_ready(cache_ready[0]),
        .cache_reply_ready(cache_reply_ready[0]), .cache_reply(cache_reply[0]),
        .memory_call(request_call[0]), .memory_take(response_call[0]),
        .memory_request(request0), .memory_ready(request_ready[0]),
        .memory_reply_ready(response_ready[0]), .memory_reply(response)
    );
    lizard_line_port data_line (
        .clk(sys_clk), .reset(!booted), .cache_call(cache_call[1]), .cache_take(cache_take[1]),
        .cache_request(cache_request[1]), .cache_ready(cache_ready[1]),
        .cache_reply_ready(cache_reply_ready[1]), .cache_reply(cache_reply[1]),
        .memory_call(request_call[1]), .memory_take(response_call[1]),
        .memory_request(request1), .memory_ready(request_ready[1]),
        .memory_reply_ready(response_ready[1]), .memory_reply(response)
    );
`endif
    lizard_cached #(.DATA_PIPE(DATA_PIPE), .ICACHE_INDEX_BITS(ICACHE_INDEX_BITS),
`ifndef I9_SPLIT_CACHE
                    .REQUEST_FIFO_BYPASS(REQUEST_FIFO_BYPASS),
`endif
                    .DCACHE_INDEX_BITS(DCACHE_INDEX_BITS),
                    .DIRECTION_INDEX_BITS(DIRECTION_INDEX_BITS)) core (
        .clk(sys_clk), .reset(!booted),
`ifdef LIZARD_LINE_TRANSFERS
        .mb_recv_0_call(cache_take[0]),
        .mb_recv_0_msg(cache_reply[0]),
        .mb_recv_0_rdy(cache_reply_ready[0]),
        .mb_send_0_call(cache_call[0]),
        .mb_send_0_msg(cache_request[0]),
        .mb_send_0_rdy(cache_ready[0]),
        .mb_recv_1_call(cache_take[1]),
        .mb_recv_1_msg(cache_reply[1]),
        .mb_recv_1_rdy(cache_reply_ready[1]),
        .mb_send_1_call(cache_call[1]),
        .mb_send_1_msg(cache_request[1]),
        .mb_send_1_rdy(cache_ready[1]),
`else
        .mb_send_0_call(request_call[0]), .mb_send_0_rdy(request_ready[0]),
        .mb_send_0_msg(request0),
        .mb_recv_0_call(response_call[0]), .mb_recv_0_rdy(response_ready[0]),
        .mb_recv_0_msg(response),
        .mb_send_1_call(request_call[1]), .mb_send_1_rdy(request_ready[1]),
        .mb_send_1_msg(request1),
        .mb_recv_1_call(response_call[1]), .mb_recv_1_rdy(response_ready[1]),
        .mb_recv_1_msg(response),
`endif
        .db_send_call(debug_call), .db_send_rdy(1'b1), .db_send_msg(debug_value),
        .db_recv_call(), .db_recv_rdy(1'b0), .db_recv_msg(64'b0),
        .cache_hit(), .cache_miss(), .cache_fill_wait(instruction_wait), .cache_requests(),
        .cache_request_lost(), .retired(retired),
        .data_hit(), .data_miss(), .data_bypass(), .data_refill(), .data_writeback(),
        .data_fill_wait(data_wait), .data_writeback_fault(), .data_fence_active(data_fence),
        .data_hit_under_refill(), .data_hit_under_writeback()
`ifdef VERILATOR
        , .disable_core_turnover(1'b0), .inspect_address(23'b0), .inspect_byte(),
        .live_loads(), .data_request_accepted()
`ifdef I9_SPLIT_CACHE
        , .ideal_i_enable(1'b0), .ideal_i_ready(1'b0), .ideal_i_reply_valid(1'b0),
        .ideal_i_reply(76'b0), .ideal_d_enable(1'b0), .split_data_enable(1'b0),
        .split_load_ready(1'b0), .split_store_ready(1'b0), .model_fence_done(1'b0),
        .ideal_d_ready(1'b0), .ideal_d_reply_valid(1'b0), .ideal_d_reply(76'b0),
        .oracle_enable(1'b0), .oracle_target(64'b0)
`endif
`endif
    );

    wire ram_valid, ram_write, ram_ready, ram_done, dram_dq_oe;
    wire [22:3] ram_addr, flash_addr;
    wire [7:0] ram_mask, buttons, palette_addr;
    wire [63:0] ram_wdata, flash_data, video_wdata;
    wire [127:0] ram_rdata;
    wire [31:0] dram_dq_out;
    wire flash_valid, flash_ready, flash_done, flash_sck;
    wire [47:0] microseconds;
    wire pixels_we, palette_we, present, video_busy;
    wire [12:0] pixels_addr;

`ifdef LIZARD_LINE_TRANSFERS
    i9_game_bus #(.LINE_TRANSFERS(1)) bus (
`else
    i9_game_bus bus (
`endif
        .clk(sys_clk), .reset(reset), .booted(booted),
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
    i9_sdram #(.STARTUP_CYCLES((210*SYS_KHZ + 999)/1000),
               .REFRESH_CYCLES(12*SYS_KHZ/1000)) memory (
        .clk(sys_clk), .reset(reset), .valid(ram_valid), .write(ram_write),
        .addr(ram_addr), .mask(ram_mask), .wdata(ram_wdata), .ready(ram_ready),
        .done(ram_done), .rdata(ram_rdata), .command(dram_command),
        .bank(dram_bank), .address(dram_addr), .dq_oe(dram_dq_oe),
        .dq_out(dram_dq_out), .dq_in(dram_dq_in)
    );

    i9_spi_read flash (
        .clk(sys_clk), .reset(reset), .valid(flash_valid), .addr(flash_addr),
        .ready(flash_ready), .done(flash_done), .data(flash_data),
        .cs_n(flash_cs_n), .sck(flash_sck), .mosi(flash_mosi), .miso(flash_miso)
    );
`ifdef I9_SIM
    assign sim_flash_sck = flash_sck;
    assign sim_booted = booted;
    assign sim_debug = debug_value;
    assign sim_microseconds = microseconds;
    wire bus_active = bus.state > 4;
    wire ram_active = bus_active && !(|bus.addr[63:23]);
    assign sim_profile = {bus_active && bus.addr[31:28] == 2,
                          bus_active && bus.addr[31:28] == 1,
                          ram_active && bus.data_port, ram_active && !bus.data_port,
                          data_wait, instruction_wait, retired};
`ifdef LIZARD_VEX
    assign sim_branch_event = 0;
`else
    wire branch_resolved = core.cpu.branch$btb_write_call;
    wire conditional_resolved = branch_resolved && core.cpu.branch_conditional;
    wire branch_missed = branch_resolved && core.cpu.cflow.branch_redirect_;
    assign sim_branch_event = {conditional_resolved && branch_missed, conditional_resolved,
                               branch_missed, branch_resolved};
`endif
    assign sim_frame_present = present;
    assign sim_frame_dma = bus_active && bus.addr == 64'h20000018 && !bus.response_ready[1];
    assign sim_data_fence = data_fence;
    assign sim_debug_call = debug_call;
`else
    USRMCLK flash_clock (.USRMCLKI(flash_sck), .USRMCLKTS(1'b0));
`endif

    i9_game_io #(.CLOCK_KHZ(SYS_KHZ)) gpio (
        .clk(sys_clk), .reset(reset), .buttons_n(buttons_n),
        .buttons(buttons), .microseconds(microseconds)
    );
    i9_video video (
        .clk(sys_clk), .reset(reset), .pixels_we(pixels_we), .palette_we(palette_we),
        .present(present), .pixels_addr(pixels_addr), .palette_addr(palette_addr),
        .wdata(video_wdata), .busy(video_busy), .pixel_clk(clk), .pixel_reset(pixel_reset),
        .serial_clk(serial_clk),
        .video_reset(!video_running[1]), .tmds(tmds)
    );
endmodule
