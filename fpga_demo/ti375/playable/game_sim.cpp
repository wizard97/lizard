#include "Vti375_game.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <memory>
#include <set>
#include <vector>

static std::vector<uint8_t> read_bytes(const char *path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error(path);
    return {std::istreambuf_iterator<char>(input), {}};
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    std::vector<uint8_t> ddr(16 * 1024 * 1024);
    const auto elf = read_bytes(argv[1]);
    const auto wad = read_bytes(argv[2]);
    std::copy(elf.begin(), elf.end(), ddr.begin() + 0x200);
    std::copy(wad.begin(), wad.end(), ddr.begin() + 0x800000);

    auto cpu = std::make_unique<Vti375_game>();
    std::array<uint8_t, 64000> pixels{};
    unsigned reads = 0, writes = 0, pixel_writes = 0, frames = 0, palette_writes = 0;
    int next_reply = 0;
    bool started = false, moved = false;
    uint64_t start_pos = 0;
    for (uint64_t cycle = 0; cycle < 100000000; ++cycle) {
        cpu->clk = 0;
        cpu->reset = cycle < 4;
        cpu->ready = next_reply == 0;
        cpu->done = next_reply == 1;
        cpu->failed = 0;
        cpu->video_busy = 0;
        cpu->buttons = frames >= 1 ? 1 : 0;
        cpu->eval();
        if (next_reply) --next_reply;
        if (cpu->command) {
            const auto address = cpu->address;
            if (address + 64 > ddr.size() || (address & 63)) {
                std::cerr << "Bad DDR address " << std::hex << address << "\n";
                return 1;
            }
            if (cpu->write) {
                ++writes;
                for (unsigned n = 0; n < 64; ++n)
                    ddr[address + n] = cpu->write_data[n / 4] >> (8 * (n % 4));
            } else {
                ++reads;
                for (unsigned word = 0; word < 16; ++word) {
                    uint32_t value = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        value |= uint32_t(ddr[address + 4 * word + byte]) << (8 * byte);
                    cpu->read_data[word] = value;
                }
            }
            next_reply = 8;
        }
        if (cpu->pixels_we) {
            const auto offset = 8 * cpu->pixels_addr;
            if (offset + 8 > pixels.size()) return 1;
            for (unsigned n = 0; n < 8; ++n)
                pixels[offset + n] = cpu->video_wdata >> (8 * n);
            ++pixel_writes;
        }
        if (cpu->palette_we) ++palette_writes;
        if (cpu->present) {
            const std::set<uint8_t> colors(pixels.begin(), pixels.end());
            ++frames;
            std::cout << "FRAME " << frames << " cycle=" << cycle << " colors=" << colors.size()
                      << " pixel_writes=" << pixel_writes << " palette_writes=" << palette_writes << std::endl;
            if (!started || pixel_writes != 8000 || palette_writes != 256 || colors.size() < 16)
                return 1;
            pixel_writes = 0;
            palette_writes = 0;
            if (frames >= 4 && moved) {
                std::cout << "PASS DDR line reads=" << reads << " writes=" << writes
                          << " and Doom moved with forward held\n";
                return 0;
            }
        }
        if (cpu->debug_valid) {
            const auto tag = cpu->debug_data >> 56;
            const auto value = cpu->debug_data & 0x00ffffffffffffffULL;
            if (tag == 0x10) std::cerr << char(value);
            else if (tag == 0x11) {
                started = true;
                std::cout << "\nDoom initialized at cycle " << cycle << std::endl;
            } else if (tag == 0x23) {
                if (!frames) start_pos = value;
                else moved |= value != start_pos;
            } else if (tag >= 0xef) {
                std::cerr << "Game boot trapped or stopped, tag=0x" << std::hex << tag
                          << " payload=0x" << value << " cycle=" << std::dec << cycle << "\n";
                return 1;
            }
        }
        cpu->clk = 1;
        cpu->eval();
    }
    std::cerr << "Timed out waiting for four frames and movement\n";
    return 1;
}
