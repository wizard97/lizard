module i9_video (
    input wire clk, reset,
    input wire pixels_we, palette_we, present,
    input wire [12:0] pixels_addr,
    input wire [7:0] palette_addr,
    input wire [63:0] wdata,
    output wire busy,
    input wire pixel_clk, pixel_reset,
    input wire serial_clk, video_reset,
    output wire [3:0] tmds
);
    // Each bank receives 64-bit stores and supplies one indexed pixel
    // per pixel clock. Switch both the pixels and palette during blanking.
    reg [63:0] pixels [0:16383];
    reg [23:0] palette [0:511];
    reg published, front, visible_frame;
    (* async_reg = "true" *) reg [1:0] publish_sync, front_sync;
    assign busy = published != front_sync[1];

    always @(posedge clk) begin
        if (reset) begin
            published <= 0;
            front_sync <= 0;
        end else begin
            front_sync <= {front_sync[0], front};
            if (!busy && present)
                published <= !published;
        end
        if (!reset && !busy && pixels_we)
            pixels[{!published, pixels_addr}] <= wdata;
        if (!reset && !busy && palette_we)
            palette[{!published, palette_addr}] <= wdata[23:0];
    end

    // 640x480 raster at 25 MHz. The 320x200 image is doubled, with
    // 40 black lines above and below.
    reg [9:0] x, y;
    reg [15:0] row_start;
    wire [15:0] pixel_address = row_start + {7'b0, x[9:1]};
    reg [15:0] read_address;
    reg [63:0] pixel_word;
    reg [2:0] pixel_lane;
    reg [7:0] palette_index;
    reg [23:0] rgb;
    reg [3:0] control0, control1, control2, control3;

    always @(posedge pixel_clk) begin
        // Pipeline the raster address, EBR read, palette lookup, and
        // control flags so only serialized bits run on the fast clock.
        read_address <= pixel_address;
        pixel_word <= pixels[{front, read_address[15:3]}];
        pixel_lane <= read_address[2:0];
        palette_index <= pixel_word[{pixel_lane, 3'b0} +: 8];
        rgb <= palette[{front, palette_index}];
        if (pixel_reset) begin
            x <= 0;
            y <= 0;
            row_start <= 0;
            front <= 0;
            publish_sync <= 0;
            visible_frame <= 0;
            control0 <= 4'b0011;
            control1 <= 4'b0011;
            control2 <= 4'b0011;
            control3 <= 4'b0011;
        end else begin
            publish_sync <= {publish_sync[0], published};
            control0 <= {x < 640 && y < 480,
                         visible_frame && x < 640 && y >= 40 && y < 440,
                         !(y >= 490 && y < 492), !(x >= 656 && x < 752)};
            control1 <= control0;
            control2 <= control1;
            control3 <= control2;
            if (x == 0 && y == 480 && publish_sync[1] != front) begin
                front <= publish_sync[1];
                visible_frame <= 1;
            end
            if (x == 799) begin
                x <= 0;
                y <= y == 524 ? 10'd0 : y + 1'b1;
                if (y == 524)
                    row_start <= 0;
                else if (y >= 40 && y < 439 && y[0])
                    row_start <= row_start + 16'd320;
            end else begin
                x <= x + 1'b1;
            end
        end
    end

    wire [9:0] symbols [0:3];
    assign symbols[3] = 10'b0000011111;
    for (genvar lane = 0; lane < 3; lane = lane + 1) begin : encoders
        i9_tmds encoder (
            .clk(pixel_clk), .reset(pixel_reset),
            .active(control3[3]), .control(lane == 0 ? control3[1:0] : 2'b0),
            .data(control3[2] ? rgb[8*lane +: 8] : 8'b0), .symbol(symbols[lane])
        );
    end

    // The PLL locks serial_clk to exactly five times pixel_clk. Qualify an
    // initial symbol boundary with two synchronizer stages, then keep
    // that phase by counting five fast clocks per symbol. The parallel
    // bus has settled for at least two fast clocks before it is sampled.
    reg pixel_toggle;
    always @(posedge pixel_clk)
        if (pixel_reset)
            pixel_toggle <= 0;
        else
            pixel_toggle <= !pixel_toggle;

    (* async_reg = "true" *) reg [1:0] toggle_sync;
    reg phased, saw_high;
    reg [2:0] phase;
    wire load = phased ? phase == 0 : saw_high && !toggle_sync[1];
    always @(posedge serial_clk) begin
        if (video_reset) begin
            toggle_sync <= 0;
            phased <= 0;
            saw_high <= 0;
            phase <= 0;
        end else begin
            toggle_sync <= {toggle_sync[0], pixel_toggle};
            saw_high <= saw_high || toggle_sync[1];
            if (phased)
                phase <= phase == 4 ? 3'd0 : phase + 1'b1;
            else if (load) begin
                phased <= 1;
                phase <= 1;
            end
        end
    end

    for (genvar lane = 0; lane < 4; lane = lane + 1) begin : serializers
        reg [9:0] shifter;
        always @(posedge serial_clk) begin
            if (video_reset)
                shifter <= 0;
            else if (load)
                shifter <= symbols[lane];
            else
                shifter <= {2'b0, shifter[9:2]};
        end
        ODDRX1F output_ddr (
            .SCLK(serial_clk), .RST(video_reset),
            .D0(shifter[0]), .D1(shifter[1]), .Q(tmds[lane])
        );
    end
endmodule
