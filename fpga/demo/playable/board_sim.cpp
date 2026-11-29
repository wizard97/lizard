#include "Vlizard_i9_playable.h"

#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iterator>
#include <set>
#include <vector>

#ifndef I9_CPU_MHZ
#define I9_CPU_MHZ 30
#endif
#ifndef I9_CPU_KHZ
#define I9_CPU_KHZ (1000 * I9_CPU_MHZ)
#endif
constexpr unsigned cpu_khz = I9_CPU_KHZ;
constexpr double cpu_mhz = cpu_khz / 1000.0;
constexpr uint64_t cpu_half = 125000;
constexpr uint64_t pixel_half = 5 * cpu_khz;
constexpr uint64_t serial_half = cpu_khz;
constexpr unsigned dram_row_delay = (21 * cpu_khz + 999999) / 1000000;
constexpr unsigned dram_refresh_delay = (64 * cpu_khz + 999999) / 1000000;

class Sdram {
    std::vector<uint32_t> words = std::vector<uint32_t>(1 << 21, 0x5a5a5a5a);
    std::array<int, 4> row = {-1, -1, -1, -1};
    std::array<uint64_t, 4> activated_at = {};
    std::array<uint64_t, 4> precharged_at = {};
    std::array<uint64_t, 4> written_at = {};
    uint64_t read_at = 0;
    uint64_t last_refresh = 0;
    unsigned read_index = 0;
    unsigned second_write = 0;
    bool writing = false;
    unsigned burst_words = 0;
    bool write_burst = false;
    bool initialized = false;

public:
    unsigned refreshes = 0, reads = 0, writes = 0;

    // Called when the forwarded clock rises, half a processor cycle after
    // the controller changes its command/address. Read data remains valid
    // until the corresponding rising processor edge.
    void edge(Vlizard_i9_playable &top, uint64_t cycle)
    {
        const auto command = top.dram_command;
        const auto bank = top.dram_bank;
        const auto address = top.dram_addr;
        if (initialized)
            assert((cycle - last_refresh) * 10000 < cpu_khz * 156); // 15.6 us
        if (read_at && cycle >= read_at && cycle < read_at + burst_words) {
            assert(command == 7 && !top.sim_dram_oe);
            top.sim_dram_in = words.at(read_index + (cycle - read_at));
        }
        if (writing) {
            assert(command == 7 && top.sim_dram_oe);
            words.at(second_write) = top.sim_dram_out;
            written_at[(second_write >> 8) & 3] = cycle;
            writing = false;
        }
        if (command != 7)
            assert(cycle - last_refresh >= dram_refresh_delay);

        switch (command) {
        case 7: break;
        case 0: // Sequential bursts and CAS2.
            assert(refreshes >= 2 && (address == 0x21 || address == 0x222) && bank == 0);
            burst_words = address == 0x222 ? 4 : 2;
            write_burst = address == 0x21;
            initialized = true;
            break;
        case 1:
            for (unsigned b = 0; b < row.size(); ++b) {
                assert(row[b] < 0);
                assert(cycle - precharged_at[b] >= dram_row_delay);
            }
            last_refresh = cycle;
            ++refreshes;
            break;
        case 2:
            if (!refreshes)
                assert(cycle * 1000 >= 200 * cpu_khz && (address & 0x400));
            for (unsigned b = 0; b < row.size(); ++b) {
                if (b == bank || (address & 0x400)) {
                    assert(row[b] < 0 || (cycle - activated_at[b] >= 2 &&
                                         cycle - written_at[b] >= 2));
                    row[b] = -1;
                    precharged_at[b] = cycle;
                }
            }
            break;
        case 3:
            assert(initialized && row[bank] < 0);
            assert(cycle - precharged_at[bank] >= dram_row_delay);
            row[bank] = address;
            activated_at[bank] = cycle;
            break;
        case 4:
        case 5: {
            assert(initialized && row[bank] >= 0 && cycle - activated_at[bank] >= dram_row_delay);
            assert((address & 0x700) == 0);
            if (command == 5)
                assert((address & (burst_words - 1)) == 0);
            const unsigned index = (unsigned(row[bank]) << 10) | (bank << 8) | address;
            assert(bool(top.sim_dram_oe) == (command == 4));
            if (command == 4) {
                words.at(index) = top.sim_dram_out;
                second_write = index + 1;
                writing = write_burst;
                written_at[bank] = cycle;
                ++writes;
            } else {
                read_index = index;
                read_at = cycle + 2;
                ++reads;
            }
            break;
        }
        default: std::abort();
        }
    }

    bool loaded(const std::vector<uint8_t> &image) const
    {
        for (unsigned byte = 0; byte < 0x80000; ++byte) {
            const unsigned addr = byte + 0x200;
            const auto actual = uint8_t(words[addr / 4] >> (8 * (addr % 4)));
            if (actual != image.at(0x100000 + byte))
                return false;
        }
        return true;
    }
};

class Spi {
    uint32_t command = 0;
    unsigned bits = 0;
    bool old_sck = false;

public:
    const std::vector<uint8_t> image;
    unsigned read_count = 0;

    explicit Spi(const char *path) : image(read_image(path))
    {
        assert(image.size() == 0x800000);
    }

    static std::vector<uint8_t> read_image(const char *path)
    {
        std::ifstream file(path, std::ios::binary);
        return {std::istreambuf_iterator<char>(file), {}};
    }

    void step(Vlizard_i9_playable &top, bool mosi_at_edge)
    {
        const bool sck = top.sim_flash_sck;
        if (top.flash_cs_n) {
            if (bits) {
                assert(bits == 96);
                ++read_count;
            }
            command = 0;
            bits = 0;
        } else if (!old_sck && sck) {
            if (bits < 32)
                command = (command << 1) | mosi_at_edge;
            ++bits;
        } else if (old_sck && !sck && bits >= 32) {
            assert((command >> 24) == 3);
            const unsigned data_bit = bits - 32;
            top.flash_miso = (image.at((command & 0xffffff) + data_bit / 8) >>
                              (7 - (data_bit % 8))) & 1;
        }
        old_sck = sck;
    }
};

class Video {
    std::array<unsigned, 3> symbol = {};
    unsigned bits = 0;
    bool clock = false;
    bool vertical = true;
    unsigned active = 0;
    uint32_t hash = 2166136261u;
    std::set<uint32_t> colors;

    static unsigned decode(unsigned code)
    {
        const unsigned q = (code ^ ((code & 512) ? 255 : 0)) & 255;
        return q ^ ((q << 1) & 255) ^ ((code & 256) ? 0 : 254);
    }

    void pixel()
    {
        if (symbol[1] == 0b1101010100 && symbol[2] == 0b1101010100) {
            const bool v = symbol[0] == 0b0101010100 || symbol[0] == 0b1010101011;
            if (!vertical && v) {
                if (active == 640 * 480 && colors.size() >= 32) {
                    if (!first_hash)
                        first_hash = hash;
                    different_hash |= first_hash != hash;
                    ++frames;
                    if (frames <= 5)
                        std::printf("TMDS frame %u: %u active pixels, %zu colors, %08x\n",
                                    frames, active, colors.size(), hash);
                }
                active = 0;
                hash = 2166136261u;
                colors.clear();
            }
            vertical = v;
        } else {
            const uint32_t rgb = (decode(symbol[2]) << 16) |
                                 (decode(symbol[1]) << 8) | decode(symbol[0]);
            ++active;
            hash = (hash ^ rgb) * 16777619u;
            colors.insert(rgb);
        }
    }

public:
    unsigned frames = 0;
    uint32_t first_hash = 0;
    bool different_hash = false;

    void edge(unsigned lanes)
    {
        const bool next = (lanes >> 3) & 1;
        if (next && !clock) {
            if (bits == 10)
                pixel();
            bits = 0;
            symbol.fill(0);
        }
        if (bits < 10) {
            for (unsigned lane = 0; lane < 3; ++lane)
                symbol[lane] |= ((lanes >> lane) & 1) << bits;
        }
        ++bits;
        clock = next;
    }
};

#ifdef I9_CORE_PROFILE
enum Operation {
    Alu, Load, Store, Conditional, DirectJump, IndirectJump, Return, Multiply,
    Divide, Fence, System, Empty, OperationCount
};

const char *const operation_name[] = {
    "alu", "load", "store", "conditional", "direct_jump", "indirect_jump",
    "return", "multiply", "divide", "fence", "system", "no_head"
};

Operation operation(uint32_t instruction)
{
    const unsigned funct3 = (instruction >> 12) & 7;
    switch (instruction & 0x7f) {
    case 0x03: return Load;
    case 0x23: return Store;
    case 0x63: return Conditional;
    case 0x6f: return DirectJump;
    case 0x67: {
        const unsigned rs1 = (instruction >> 15) & 31;
        return (instruction >> 20) == 0 && ((instruction >> 7) & 31) == 0 &&
               (rs1 == 1 || rs1 == 5) ? Return : IndirectJump;
    }
    case 0x33:
    case 0x3b:
        if ((instruction >> 25) == 1)
            return funct3 < 4 ? Multiply : Divide;
        return Alu;
    case 0x0f: return Fence;
    case 0x73: return System;
    default:   return Alu;
    }
}

class CoreProfile {
    static constexpr unsigned entry_pc = 0x200;
    static constexpr unsigned guest_slot = 0x100000;
    static constexpr unsigned guest_bytes = 0x80000;
    struct Site {
        unsigned retired = 0, head_wait = 0, branches = 0, misses = 0;
    };
    std::vector<Site> sites = std::vector<Site>(guest_bytes / 2);
    std::array<unsigned, OperationCount> counts{}, stalls{}, branches{}, misses{};
    unsigned cycles = 0, store_block_signal = 0, fence_block_signal = 0, other_redirects = 0;
    const std::vector<uint8_t> &image;

    bool guest_pc(unsigned pc) const
    {
        return pc >= entry_pc && pc < entry_pc + guest_bytes;
    }

    Operation decode(unsigned pc, uint32_t raw) const
    {
        if (raw == 0 && guest_pc(pc)) {
            const unsigned start = guest_slot + pc - entry_pc;
            for (unsigned byte = 0; byte < 4; ++byte)
                raw |= uint32_t(image[start + byte]) << (8 * byte);
        }
        return operation(raw);
    }

public:
    explicit CoreProfile(const std::vector<uint8_t> &image) : image(image) {}

    void record(const Vlizard_i9_playable &top)
    {
        ++cycles;
        if (top.sim_profile & 1) {
            const unsigned pc = top.sim_retire_pc;
            ++counts[decode(pc, top.sim_retire_instruction)];
            if (guest_pc(pc))
                ++sites[(pc - entry_pc) / 2].retired;
        } else {
            const unsigned pc = top.sim_head_pc;
            ++stalls[top.sim_head_valid ? decode(pc, top.sim_head_instruction) : Empty];
            if (top.sim_head_valid && guest_pc(pc))
                ++sites[(pc - entry_pc) / 2].head_wait;
            store_block_signal += top.sim_head_store_blocked;
            fence_block_signal += top.sim_head_fence_blocked;
        }
        if (top.sim_branch_resolved) {
            const unsigned pc = top.sim_branch_pc;
            const auto op = decode(pc, top.sim_branch_instruction);
            ++branches[op];
            misses[op] += top.sim_branch_missed;
            if (guest_pc(pc)) {
                Site &site = sites[(pc - entry_pc) / 2];
                ++site.branches;
                site.misses += top.sim_branch_missed;
            }
        } else {
            other_redirects += top.sim_branch_missed;
        }
    }

    void report(unsigned intervals) const
    {
        std::printf("CORE_PROFILE intervals=%u cycles=%u store_block_signal=%u "
                    "fence_block_signal=%u other_redirects=%u\n",
                    intervals, cycles, store_block_signal, fence_block_signal, other_redirects);
        for (unsigned op = 0; op < OperationCount; ++op)
            std::printf("CORE_OP name=%s retired=%u no_retire_head=%u resolved=%u missed=%u\n",
                        operation_name[op], counts[op], stalls[op], branches[op], misses[op]);
        // Print the hot PCs for each measure so they can be mapped back to
        // source functions with the guest ELF file.
        for (auto measure : {&Site::head_wait, &Site::misses}) {
            std::vector<unsigned> hot;
            for (unsigned i = 0; i < sites.size(); ++i)
                if (sites[i].*measure)
                    hot.push_back(i);
            const auto limit = std::min<size_t>(12, hot.size());
            std::partial_sort(hot.begin(), hot.begin() + limit, hot.end(), [this, measure](unsigned a, unsigned b) {
                return sites[a].*measure > sites[b].*measure;
            });
            for (size_t rank = 0; rank < limit; ++rank) {
                const unsigned i = hot[rank];
                const auto &site = sites[i];
                std::printf("CORE_PC group=%s pc=0x%08x retired=%u head_wait=%u resolved=%u missed=%u\n",
                            measure == &Site::head_wait ? "head_wait" : "branch_misses",
                            entry_pc + 2 * i, site.retired, site.head_wait, site.branches, site.misses);
            }
        }
    }
};
#endif

int main(int argc, char **argv)
{
    if (argc != 2 && argc != 3) {
        std::fprintf(stderr, "Usage: %s sim_flash.bin [minimum frames]\n", argv[0]);
        return 2;
    }
    char *frames_end = nullptr;
    const auto minimum_frames = argc == 3 ? std::strtoul(argv[2], &frames_end, 10) : 6;
    if (argc == 3 && (minimum_frames < 2 || *argv[2] == '-' || *frames_end)) {
        std::fprintf(stderr, "The minimum frame count must be an integer of at least two.\n");
        return 2;
    }
    Vlizard_i9_playable top;
    Spi spi(argv[1]);
#ifdef I9_CORE_PROFILE
    CoreProfile core_profile(spi.image);
#endif
    Sdram ram;
    Video video;
    bool booted = false, held = false, released = false, moved = false;
    bool have_position = false;
    uint64_t first_position = 0;
    unsigned guest_frames = 0, presented_frames = 0;
    uint64_t prior_frame = 0, measured_cycles = 0, last_timer = 0;
    uint64_t render_done = 0;
    uint64_t first_present = 0, last_present = 0;
    uint64_t dma_cycles = 0, fence_cycles = 0;
    uint64_t completed_dma_cycles = 0, completed_fence_cycles = 0;
    std::array<unsigned, 7> profile = {}, stalled = {};
    std::array<uint64_t, 4> branches = {}, published_branches = {};
    unsigned prior_reads = 0, prior_writes = 0, prior_spi = 0;
    top.buttons_n = 255;
    top.clk = top.sim_sys_clk = top.sim_serial_clk = 0;
    top.eval();

    // Advance the three clock domains on a common integer timebase.
    uint64_t pixel_edge = 0, serial_edge = 0;
    bool serialize = false;
    const auto video_until = [&](uint64_t end) {
        while (pixel_edge < end || (serialize && serial_edge < end)) {
            const bool pixel = pixel_edge < end && (!serialize || pixel_edge <= serial_edge);
            const bool serial = serialize && serial_edge < end && serial_edge <= pixel_edge;
            if (pixel) {
                top.clk = (pixel_edge / pixel_half) % 2 == 0;
                pixel_edge += pixel_half;
            }
            if (serial) {
                top.sim_serial_clk = (serial_edge / serial_half) % 2 == 0;
                serial_edge += serial_half;
            }
            top.eval();
            if (serial)
                video.edge(top.tmds);
        }
    };

    for (uint64_t cycle = 0; cycle < 200000000; ++cycle) {
        const uint64_t tick = cycle * (2 * cpu_half);
        video_until(tick);
        if (top.sim_frame_present) {
            if (presented_frames++ == 0)
                first_present = cycle;
            last_present = cycle;
            completed_dma_cycles = dma_cycles;
            completed_fence_cycles = fence_cycles;
            published_branches = branches;
        }
        if (presented_frames) {
            dma_cycles += top.sim_frame_dma;
            fence_cycles += top.sim_data_fence;
            for (unsigned i = 0; i < branches.size(); ++i)
                branches[i] += (top.sim_branch_event >> i) & 1;
        }
        if (guest_frames) {
#ifdef I9_CORE_PROFILE
            if (guest_frames < minimum_frames)
                core_profile.record(top);
#endif
            const auto events = top.sim_profile;
            for (unsigned i = 0; i < profile.size(); ++i) {
                if ((events >> i) & 1) {
                    ++profile[i];
                    if (!(events & 1))
                        ++stalled[i];
                }
            }
        }
        const bool spi_mosi = top.flash_mosi;
        const bool debug_call = top.sim_debug_call;
        const uint64_t debug = top.sim_debug;
        top.sim_sys_clk = 1;
        top.eval();
        spi.step(top, spi_mosi);
        if (top.sim_booted && !booted) {
            booted = true;
            assert(ram.loaded(spi.image) && spi.read_count == 65536);
            std::printf("SPI boot copied and verified 512 KiB at cycle %llu\n",
                        static_cast<unsigned long long>(cycle));
        }
        if (cycle % cpu_khz == 0 && booted) {
            if (last_timer)
                assert(top.sim_microseconds - last_timer == 1000);
            last_timer = top.sim_microseconds;
        }
        if (debug_call) {
            const uint8_t marker = debug >> 56;
            if (marker == 0x10)
                std::putchar(debug & 255);
            else if (marker == 0x11)
                std::puts("Guest initialized");
            else if (marker == 0x21) {
                ++guest_frames;
#ifdef I9_CORE_PROFILE
                if (guest_frames == minimum_frames)
                    core_profile.report(guest_frames - 1);
#endif
                std::printf("Guest submitted frame %u at cycle %llu\n", guest_frames,
                            static_cast<unsigned long long>(cycle));
                if (guest_frames > 1) {
                    measured_cycles += cycle - prior_frame;
                    std::printf("PROFILE frame=%u cycles=%llu update=%llu upload=%llu "
                                "retired=%u i_wait=%u d_wait=%u ram_i=%u ram_d=%u spi=%u mmio=%u "
                                "stall_i=%u stall_d=%u stall_ram_i=%u stall_ram_d=%u "
                                "stall_spi=%u stall_mmio=%u ram_reads=%u ram_writes=%u spi_reads=%u\n",
                                guest_frames, (unsigned long long)(cycle - prior_frame),
                                (unsigned long long)(render_done - prior_frame),
                                (unsigned long long)(cycle - render_done),
                                profile[0], profile[1], profile[2], profile[3], profile[4],
                                profile[5], profile[6], stalled[1], stalled[2], stalled[3],
                                stalled[4], stalled[5], stalled[6], ram.reads - prior_reads,
                                ram.writes - prior_writes, spi.read_count - prior_spi);
                }
                prior_frame = cycle;
                prior_reads = ram.reads;
                prior_writes = ram.writes;
                prior_spi = spi.read_count;
                profile.fill(0);
                stalled.fill(0);
                if (guest_frames == 1) {
                    top.buttons_n = 254;
                    serialize = true;
                    serial_edge = (tick + 5) / 6 * 6;
                } else if (guest_frames == 4) {
                    top.buttons_n = 255;
                }
            } else if (marker == 0x22) {
                if (debug & 1) held = true;
                if (!(debug & 1) && held) released = true;
                std::printf("Guest buttons %02x\n", unsigned(debug) & 255);
            } else if (marker == 0x23) {
                render_done = cycle;
                const uint64_t position = debug & 0x00ffffffffffffffULL;
                if (!have_position) {
                    first_position = position;
                    have_position = true;
                }
                if (held && position != first_position && !moved) {
                    moved = true;
                    std::puts("Guest player moved after the forward button");
                }
            } else if (marker == 0xef || marker >= 0xf0) {
                std::fprintf(stderr, "Guest fault marker %016llx at cycle %llu\n",
                             static_cast<unsigned long long>(debug),
                             static_cast<unsigned long long>(cycle));
                return 1;
            }
        }
        video_until(tick + cpu_half);
        top.sim_sys_clk = 0;
        top.eval();
        assert(top.dram_clk);
        ram.edge(top, cycle);
        if (guest_frames >= minimum_frames && presented_frames == guest_frames && held && moved &&
            released && video.frames >= 5 && video.different_hash) {
            const auto present_cycles = last_present - first_present;
            std::printf("PRESENT: %u framebuffer flips in %llu cycles after first frame, "
                        "%.2f FPS at %g MHz, %llu DMA cycles, %llu fence cycles\n",
                        presented_frames, (unsigned long long)present_cycles,
                        cpu_mhz * 1e6 * (presented_frames - 1) / present_cycles, cpu_mhz,
                        (unsigned long long)completed_dma_cycles,
                        (unsigned long long)completed_fence_cycles);
            std::printf("BRANCHES resolved=%llu misses=%llu conditional=%llu conditional_misses=%llu\n",
                        (unsigned long long)published_branches[0],
                        (unsigned long long)published_branches[1],
                        (unsigned long long)published_branches[2],
                        (unsigned long long)published_branches[3]);
            std::printf("PASS: %u guest frames, %.2f FPS at %g MHz after first frame, "
                        "%u SDRAM refreshes, %u reads, %u writes, %u SPI transactions\n",
                        guest_frames, cpu_mhz * 1e6 * (guest_frames - 1) / measured_cycles, cpu_mhz,
                        ram.refreshes, ram.reads, ram.writes, spi.read_count);
            return 0;
        }
    }
    std::fprintf(stderr, "Timed out after %u guest frames and %u decoded video frames\n",
                 guest_frames, video.frames);
    return 1;
}
