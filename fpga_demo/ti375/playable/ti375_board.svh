    wire clk = axi0_ACLK;
    wire reset;
`ifdef LIZARD_TI375_AXI_PLL
    assign axi_pll_refclk = axi_ref_clk;
    assign axi_pll_resetn = ddr_pll_lock;
`endif
    // Keep the hard controller's reference design's startup sequence.
    assign cfg_sel = 0;
    assign cfg_reset = 0;
    assign cfg_start = ddr_pll_lock;
    assign phy_rstn = ddr_pll_lock;
    assign ctrl_rstn = ddr_pll_lock;
    assign ddr_pll_rstn = 1;
`ifdef LIZARD_TI375_AXI_PLL
    wire axi_locked = ddr_pll_lock && axi_pll_lock;
    (* async_reg = "true" *) reg [2:0] axi_reset_pipe = 0;
    always @(posedge clk or negedge axi_locked)
        if (!axi_locked)
            axi_reset_pipe <= 0;
        else
            axi_reset_pipe <= {axi_reset_pipe[1:0], 1'b1};
    assign axi0_ARESETn = axi_reset_pipe[2];
`else
    assign axi0_ARESETn = ddr_pll_lock;
`endif
    assign regARESETn = ddr_pll_lock;
    assign {regARADDR, regARID, regARLEN, regARSIZE, regARBURST, regARVALID} = '0;
    assign {regAWADDR, regAWID, regAWLEN, regAWSIZE, regAWBURST, regAWVALID} = '0;
    assign {regWDATA, regWSTRB, regWLAST, regWVALID, regBREADY, regRREADY} = '0;

    (* async_reg = "true" *) reg [2:0] memory_up = 0;
    always @(posedge clk)
        memory_up <= {memory_up[1:0], cfg_done && axi0_ARESETn};
    assign reset = !memory_up[2];

    assign {axi0_ARQOS, axi0_AWQOS, axi0_AWID, axi0_ARID, axi0_AWLEN,
            axi0_ARLEN, axi0_AWCACHE, axi0_AWCOBUF, axi0_AWLOCK, axi0_AWAPCMD,
            axi0_ARLOCK, axi0_ARAPCMD} = '0;
    assign axi0_AWSIZE = 6;
    assign axi0_ARSIZE = 6;
    assign axi0_AWBURST = 1;
    assign axi0_ARBURST = 1;
    assign axi0_AWALLSTRB = 1;
    assign axi0_WSTRB = '1;
    assign axi0_WLAST = 1;

    wire tx_ready, boot_tx, rx_valid, rx_error;
    wire [7:0] rx_data, boot_tx_data;
    wire command, write, ready, done, failed;
    wire [32:0] address;
    wire [511:0] write_data, read_data;
    wire boot_command, boot_write, booted, boot_error;
    wire [32:0] boot_address;
    wire [511:0] boot_data;
`ifdef LIZARD_DCACHE_WB_QUEUE
    wire ddr_write_valid, ddr_write_ready, ddr_write_done, ddr_write_failed;
    wire [32:0] ddr_write_address;
    wire [511:0] ddr_write_data;
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
    wire ddr_read_valid, ddr_read_ready, ddr_read_done, ddr_read_failed;
    wire [32:0] ddr_read_address;
    wire [511:0] ddr_read_data;
`endif
    wire [7:0] buttons;
    wire [7:0] report;
    wire boot_tx_ready = tx_ready && boot_tx;

    ti375_uart #(.CLOCKS_PER_BIT(CPU_MHZ)) serial (
        .clk(clk), .reset(reset), .rx(uart_rx), .received(rx_data),
        .receive_valid(rx_valid), .framing_error(rx_error), .transmit(boot_tx || report != 0),
        .transmit_data(boot_tx ? boot_tx_data : report), .transmit_ready(tx_ready), .tx(uart_tx)
    );
    ti375_boot #(.GAME_LINES(GAME_LINES), .WAD_LINES(WAD_LINES)) boot (
        .clk(clk), .reset(reset), .rx_data(rx_data), .rx_valid(rx_valid), .rx_error(rx_error),
        .tx_ready(boot_tx_ready), .tx_valid(boot_tx), .tx_data(boot_tx_data),
        .loaded(booted), .boot_error(boot_error), .buttons(buttons),
        .command(boot_command), .write(boot_write), .address(boot_address),
        .write_data(boot_data), .ready(ready), .done(done), .failed(failed), .read_data(read_data)
    );
    ti375_axi_line ddr (
        .clk(clk), .reset(reset), .command(command), .write(write), .address(address),
        .write_data(write_data), .ready(ready), .done(done), .failed(failed), .read_data(read_data),
        .awaddr(axi0_AWADDR), .araddr(axi0_ARADDR), .awvalid(axi0_AWVALID),
        .arvalid(axi0_ARVALID), .wvalid(axi0_WVALID), .wdata(axi0_WDATA),
        .bready(axi0_BREADY), .rready(axi0_RREADY), .awready(axi0_AWREADY),
        .arready(axi0_ARREADY), .wready(axi0_WREADY), .bvalid(axi0_BVALID),
        .rvalid(axi0_RVALID), .rlast(axi0_RLAST), .bresp(axi0_BRESP),
        .rresp(axi0_RRESP), .rdata(axi0_RDATA)
`ifdef LIZARD_DCACHE_WB_QUEUE
        , .secondary_write_valid(booted && ddr_write_valid),
        .secondary_write_ready(ddr_write_ready), .secondary_write_done(ddr_write_done),
        .secondary_write_failed(ddr_write_failed), .secondary_write_address(ddr_write_address),
        .secondary_write_data(ddr_write_data)
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
        , .secondary_read_valid(booted && ddr_read_valid),
        .secondary_read_ready(ddr_read_ready), .secondary_read_done(ddr_read_done),
        .secondary_read_failed(ddr_read_failed), .secondary_read_address(ddr_read_address),
        .secondary_read_data(ddr_read_data)
`endif
    );
    wire game_command, game_write;
    wire [32:0] game_address;
    wire [511:0] game_data;
    assign command = booted ? game_command : boot_command;
    assign write = booted ? game_write : boot_write;
    assign address = booted ? game_address : boot_address;
    assign write_data = booted ? game_data : boot_data;

    wire hdmi_retry, video_clock_led;
    wire cpu_reset = reset || !booted;
    wire pixels_we, palette_we, present, video_busy, frame_displayed;
    wire [12:0] pixels_addr;
    wire [7:0] palette_addr;
    wire [63:0] pixel_write_data;
    wire game_error, game_debug;
    wire [63:0] game_debug_data;
    (* async_reg = "true" *) reg [1:0] displayed = 0;
    reg frame_reported, error_reported, initialized;
    reg [7:0] report_byte = 0;
    assign report = report_byte;
    assign led_clock = displayed[1] || (video_clock_led && booted);
    assign led_retry = hdmi_retry || boot_error || game_error;
    always @(posedge clk) begin
        displayed <= {displayed[0], frame_displayed};
        if (cpu_reset) begin
            report_byte <= 0;
            frame_reported <= 0;
            error_reported <= 0;
            initialized <= 0;
        end else if (report_byte == 0) begin
            if (game_error && !error_reported) begin
                report_byte <= "T";
                error_reported <= 1;
            end else if (displayed[1] && !frame_reported) begin
                report_byte <= "F";
                frame_reported <= 1;
            end else if (game_debug && game_debug_data[63:56] == 8'h11 && !initialized) begin
                report_byte <= "D";
                initialized <= 1;
            end
        end else if (tx_ready && !boot_tx)
            report_byte <= 0;
    end
    ti375_game #(.CLOCK_MHZ(CPU_MHZ)) game (
        .clk(clk), .reset(cpu_reset), .buttons(buttons), .video_busy(video_busy),
        .pixels_we(pixels_we), .palette_we(palette_we), .present(present),
        .pixels_addr(pixels_addr), .palette_addr(palette_addr), .video_wdata(pixel_write_data),
        .command(game_command), .write(game_write), .address(game_address), .write_data(game_data),
        .ready(ready), .done(done), .failed(failed), .read_data(read_data), .core_error(game_error),
        .debug_valid(game_debug), .debug_data(game_debug_data)
`ifdef LIZARD_DCACHE_WB_QUEUE
        , .ddr_write_valid(ddr_write_valid), .ddr_write_ready(ddr_write_ready),
        .ddr_write_done(ddr_write_done), .ddr_write_failed(ddr_write_failed),
        .ddr_write_address(ddr_write_address), .ddr_write_data(ddr_write_data)
`endif
`ifdef LIZARD_DCACHE_MISS_SLOT
        , .ddr_read_valid(ddr_read_valid), .ddr_read_ready(ddr_read_ready),
        .ddr_read_done(ddr_read_done), .ddr_read_failed(ddr_read_failed),
        .ddr_read_address(ddr_read_address), .ddr_read_data(ddr_read_data)
`endif
    );
    ti375_doom_video video (
        .clk(clk), .reset(cpu_reset), .pixel_clk(pixel_clk),
        .pixels_we(pixels_we), .palette_we(palette_we), .present(present),
        .pixels_addr(pixels_addr), .palette_addr(palette_addr), .wdata(pixel_write_data),
        .busy(video_busy), .frame_displayed(frame_displayed),
        .hdmi_clk(hdmi_clk), .hdmi_data(hdmi_data), .hdmi_de(hdmi_de),
        .hdmi_hsync(hdmi_hsync), .hdmi_vsync(hdmi_vsync)
    );
    reg [25:0] video_heartbeat = 0;
    always @(posedge pixel_clk) video_heartbeat <= video_heartbeat + 1'b1;
    assign video_clock_led = video_heartbeat[25];

    assign hdmi_scl_out = 1'b0;
    assign hdmi_sda_out = 1'b0;
    adv7511_config config_tx (
        .clk(pixel_clk), .scl_in(hdmi_scl_in), .sda_in(hdmi_sda_in), .scl_low(hdmi_scl_oe),
        .sda_low(hdmi_sda_oe), .configured(led_configured), .nack_seen(hdmi_retry)
    );
