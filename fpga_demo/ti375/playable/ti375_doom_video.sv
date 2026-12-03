// Dual-clock indexed framebuffer derived from the i9 page-flip design.
// Convert the guest RGB palette to the verified ADV7511 YCbCr input format.
module ti375_doom_video (
    input wire clk, reset,
    input wire pixels_we, palette_we, present,
    input wire [12:0] pixels_addr,
    input wire [7:0] palette_addr,
    input wire [63:0] wdata,
    output wire busy,
    input wire pixel_clk,
    output reg frame_displayed = 0,
    output wire hdmi_clk,
    output reg [15:0] hdmi_data,
    output reg hdmi_de, hdmi_hsync, hdmi_vsync
);
    (* ram_style = "block" *) reg [63:0] pixels [0:16383];
    (* ram_style = "block" *) reg [23:0] palette [0:511];
    reg published, front = 0;
    (* async_reg = "true" *) reg [1:0] publish_sync = 0, front_sync;
    (* async_reg = "true" *) reg [1:0] reset_sync = 2'b11;
    assign busy = published != front_sync[1];

    wire signed [8:0] r = {1'b0, wdata[23:16]};
    wire signed [8:0] g = {1'b0, wdata[15:8]};
    wire signed [8:0] b = {1'b0, wdata[7:0]};
    wire signed [17:0] y_scaled = 18'sd47 * r + 18'sd157 * g + 18'sd16 * b + 18'sd4224;
    wire signed [17:0] cb_scaled = -18'sd26 * r - 18'sd87 * g + 18'sd112 * b + 18'sd32896;
    wire signed [17:0] cr_scaled = 18'sd112 * r - 18'sd102 * g - 18'sd10 * b + 18'sd32896;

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
            palette[{!published, palette_addr}] <= {y_scaled[15:8], cb_scaled[15:8], cr_scaled[15:8]};
    end

    reg [10:0] x = 0;
    reg [9:0] y = 0;
    reg [15:0] row_start = 0;
    wire [10:0] col = x - 11'd320;
    wire [15:0] pixel_address = row_start + {6'b0, col[10:1]};
    reg [15:0] read_address;
    reg [63:0] pixel_word;
    reg [2:0] pixel_lane;
    reg [7:0] palette_index;
    reg [23:0] color;
    reg [4:0] control0 = 0, control1 = 0, control2 = 0, control3 = 0;

    assign hdmi_clk = pixel_clk;
    always @(posedge pixel_clk) begin
        reset_sync <= {reset_sync[0], reset};
        publish_sync <= {publish_sync[0], published};
        read_address <= pixel_address;
        pixel_word <= pixels[{front, read_address[15:3]}];
        pixel_lane <= read_address[2:0];
        palette_index <= pixel_word[{pixel_lane, 3'b0} +: 8];
        color <= palette[{front, palette_index}];
        control0 <= {x < 1280 && y < 720,
                     frame_displayed && x >= 320 && x < 960 && y >= 160 && y < 560,
                     x >= 1390 && x < 1430, y >= 725 && y < 730, x[0]};
        control1 <= control0;
        control2 <= control1;
        control3 <= control2;

        if (reset_sync[1]) begin
            front <= 0;
            frame_displayed <= 0;
        end else if (x == 0 && y == 720 && publish_sync[1] != front) begin
            front <= publish_sync[1];
            frame_displayed <= 1;
        end
        if (x == 1649) begin
            x <= 0;
            y <= y == 749 ? 10'd0 : y + 1'b1;
            if (y == 749)
                row_start <= 0;
            else if (y >= 160 && y < 559 && y[0])
                row_start <= row_start + 16'd320;
        end else
            x <= x + 1'b1;
    end

    always @(negedge pixel_clk) begin
        hdmi_de <= control3[4];
        hdmi_hsync <= control3[2];
        hdmi_vsync <= control3[1];
        hdmi_data <= control3[3] ? {control3[0] ? color[7:0] : color[15:8], color[23:16]} : 16'h8010;
    end
endmodule
