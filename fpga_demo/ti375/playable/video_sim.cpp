#include "Vti375_doom_video.h"
#include <cassert>
#include <iostream>

int main() {
    Vti375_doom_video video;
    video.reset = 1;
    video.clk = 0;
    video.pixel_clk = 0;
    video.eval();
    auto tick = [&] {
        video.clk = video.pixel_clk = 1;
        video.eval();
        video.clk = video.pixel_clk = 0;
        video.eval();
    };
    for (int i=0; i<5; ++i) tick();
    video.reset = 0;
    video.palette_we = 1;
    video.palette_addr = 1;
    video.wdata = 0xff0000;
    tick();
    video.palette_we = 0;
    video.pixels_we = 1;
    video.wdata = 0x0101010101010101ULL;
    for (int i=0; i<8000; ++i) {
        video.pixels_addr = i;
        tick();
    }
    video.pixels_we = 0;
    video.present = 1;
    tick();
    video.present = 0;
    assert(video.busy);
    while (!video.frame_displayed) tick();
    for (int i=0; i<5; ++i) tick();
    assert(!video.busy);

    constexpr int frame = 1650 * 750;
    int colored = 0, active = 0, hsync = 0, vsync = 0;
    for (int i=0; i<frame; ++i) {
        tick();
        if (video.hdmi_de && video.hdmi_data != 0x8010) {
            const unsigned chroma = colored % 2 ? 240 : 102;
            assert(video.hdmi_data == (chroma << 8 | 63));
            ++colored;
        }
        active += video.hdmi_de;
        hsync += video.hdmi_hsync;
        vsync += video.hdmi_vsync;
    }
    assert(colored == 640 * 400);
    assert(active == 1280 * 720 && hsync == 40 * 750 && vsync == 5 * 1650);
    std::cout << "PASS 720p60 scanout, double-buffer handoff, 640x400 image, and BT.709 chroma order\n";
}
