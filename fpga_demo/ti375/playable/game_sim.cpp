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

static void read_line(const std::vector<uint8_t>& ddr, size_t address, VlWide<16>& data) {
    for (unsigned word = 0; word < 16; ++word) {
        uint32_t value = 0;
        for (unsigned byte = 0; byte < 4; ++byte)
            value |= uint32_t(ddr[address + 4 * word + byte]) << (8 * byte);
        data[word] = value;
    }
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
#ifdef CACHE_WB_QUEUE
    int next_write = 0;
    size_t write_address = 0;
    std::array<uint32_t, 16> victim{};
#endif
#ifdef CACHE_SECOND_MISS
    int next_side = 0;
    size_t side_address = 0;
#endif
    bool started = false, moved = false;
    uint64_t start_pos = 0;
    for (uint64_t cycle = 0; cycle < 100000000; ++cycle) {
        cpu->clk = 0;
        cpu->reset = cycle < 4;
        cpu->ready = next_reply == 0;
        cpu->done = next_reply == 1;
        cpu->failed = 0;
#ifdef CACHE_WB_QUEUE
        cpu->ddr_write_ready = next_write == 0;
        cpu->ddr_write_done = next_write == 1;
        cpu->ddr_write_failed = 0;
        if (cpu->ddr_write_done)
            for (unsigned byte = 0; byte < 64; ++byte)
                ddr[write_address + byte] = victim[byte / 4] >> (8 * (byte % 4));
#endif
#ifdef CACHE_SECOND_MISS
        cpu->ddr_read_ready = next_side == 0;
        cpu->ddr_read_done = next_side == 1;
        cpu->ddr_read_failed = 0;
        if (cpu->ddr_read_done)
            read_line(ddr, side_address, cpu->ddr_read_data);
#endif
        cpu->video_busy = 0;
        cpu->buttons = frames >= 1 ? 1 : 0;
        cpu->eval();
        if (cpu->core_error) return 1;
#ifdef CACHE_WB_QUEUE
        if (next_write) --next_write;
        if (cpu->ddr_write_valid && cpu->ddr_write_ready) {
            write_address = cpu->ddr_write_address;
            if (write_address + 64 > ddr.size() || (write_address & 63)) return 1;
            for (unsigned word = 0; word < victim.size(); ++word)
                victim[word] = cpu->ddr_write_data[word];
            next_write = 8;
            ++writes;
        }
#endif
#ifdef CACHE_SECOND_MISS
        if (next_side) --next_side;
        if (cpu->ddr_read_valid && cpu->ddr_read_ready) {
            side_address = cpu->ddr_read_address;
            if (side_address + 64 > ddr.size() || (side_address & 63) ||
                (next_write && side_address == write_address)) return 1;
            next_side = 8;
            ++reads;
        }
#endif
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
                read_line(ddr, address, cpu->read_data);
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
