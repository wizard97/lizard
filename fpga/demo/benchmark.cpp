#include "Vlizard_cached.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

#include "core_profile.h"

namespace {
constexpr uint64_t wad_base = 0x10000000;
constexpr size_t wad_size = 4196020;
constexpr size_t frame_size = 320 * 200;
constexpr size_t ram_size = 8 * 1024 * 1024;
constexpr size_t reset_vector = 0x200;

struct Response {
    uint64_t data = 0;
    uint32_t header = 0;
    uint64_t ready_at = 0;
    bool pending = false;
};

struct Counts {
    uint64_t refill_beats = 0;
    uint64_t fetch = 0;
    uint64_t hit = 0;
    uint64_t miss = 0;
    uint64_t fill_cycles = 0;
    uint64_t retired = 0;
    uint64_t data_hits = 0;
    uint64_t data_misses = 0;
    uint64_t data_bypasses = 0;
    uint64_t data_refills = 0;
    uint64_t data_writebacks = 0;
    uint64_t data_fill_cycles = 0;
    uint64_t fence_cycles = 0;
    uint64_t hits_under_refill = 0;
    uint64_t hits_under_writeback = 0;
    uint64_t data_requests = 0;
    uint64_t adjacent_requests = 0;
    uint64_t hit_replacements = 0;
    uint64_t read = 0;
    uint64_t write = 0;
    uint64_t wad = 0;
    uint64_t unaligned = 0;
    uint64_t fault_reads = 0;
};

std::vector<uint8_t> read_file(const char *path)
{
    std::ifstream file(path, std::ios::binary);
    if (!file)
        throw std::runtime_error(std::string("Cannot open ") + path);
    return {std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
}

void drive_response(VlWide<3> &port, const Response &response)
{
    port[0] = static_cast<uint32_t>(response.data);
    port[1] = static_cast<uint32_t>(response.data >> 32);
    port[2] = response.header;
}

class Memory {
public:
    std::vector<uint8_t> ram = std::vector<uint8_t>(ram_size, 0);
    std::vector<uint8_t> wad;
    std::array<Response, 2> pending;
    Counts counts;
    uint64_t last_fetch = 0;
    uint64_t last_data = 0;

    Memory(std::vector<uint8_t> image, std::vector<uint8_t> assets)
        : wad(std::move(assets))
    {
        if (image.size() > ram.size() - reset_vector || wad.size() != wad_size)
            throw std::runtime_error("Unexpected guest image or WAD size");
        std::copy(image.begin(), image.end(), ram.begin() + reset_vector);
    }

    void start_serialized() { serialized_ = true; }

    void request(unsigned port, const VlWide<5> &message, uint64_t cycle)
    {
        uint64_t addr = (uint64_t(message[2]) >> 3)
                      | (uint64_t(message[3]) << 29)
                      | (uint64_t(message[4] & 7) << 61);
        unsigned op = (message[4] >> 4) & 15;
        unsigned opaque = (message[4] >> 3) & 1;
        unsigned encoding = message[2] & 7;
        unsigned bytes = encoding ? encoding : 8;
        uint64_t value = uint64_t(message[0]) | (uint64_t(message[1]) << 32);
        bool from_wad = addr >= wad_base && addr - wad_base < wad.size();
        bool write = op == 1;

        if ((op != 0 && op != 1) || (bytes & (bytes - 1))
            || (port == 0 && (write || bytes != 8 || (addr & 7)))) {
            throw std::runtime_error("Malformed CPU memory request");
        }
        if (addr & (bytes - 1))
            ++counts.unaligned;
        if (port == 0) {
            ++counts.refill_beats;
            last_fetch = addr;
        } else {
            last_data = addr;
            if (write)
                ++counts.write;
            else
                ++counts.read;
        }
        if (from_wad)
            ++counts.wad;

        uint8_t *storage = nullptr;
        if (addr <= ram.size() - bytes)
            storage = ram.data() + addr;
        else if (!write && from_wad && addr - wad_base <= wad.size() - bytes)
            storage = wad.data() + addr - wad_base;

        // Warm up on independent ports. During measurement, 64-bit refill
        // reads and data transactions contend for the same modeled bus.
        unsigned latency = 2;
        if (serialized_) {
            latency = from_wad ? 12 : 6;
            if (write && (bytes < 4 || (addr & 3)))
                latency += 4;  // read/modify/write for the SDRAM with no DQM
        }
        Response &reply = pending[port];
        reply.pending = true;
        reply.ready_at = (serialized_ ? std::max(cycle, bus_free_at_) : cycle) + latency;
        if (serialized_)
            bus_free_at_ = reply.ready_at;
        reply.header = (op << 8) | (opaque << 7) | (write ? 0 : encoding);
        reply.data = 0;
        if (!storage) {
            if (write || counts.fault_reads < 8)
                std::fprintf(stderr, "Unmapped request at cycle %" PRIu64
                             ", port %u, op %u, size %u, address 0x%" PRIx64
                             ", last fetch 0x%" PRIx64 "\n",
                             cycle, port, op, bytes, addr, last_fetch);
            if (write)
                throw std::runtime_error("Committed store outside the memory map");
            // A wrong-path load or fetch can reach the external port.
            reply.header |= 2u << 3;
            ++counts.fault_reads;
            return;
        }
        for (unsigned i = 0; i < bytes; ++i) {
            if (write)
                storage[i] = (value >> (i * 8)) & 255;
            else
                reply.data |= uint64_t(storage[i]) << (i * 8);
        }
    }

private:
    bool serialized_ = false;
    uint64_t bus_free_at_ = 0;
};

class Benchmark {
public:
    Memory memory;

    Benchmark(std::vector<uint8_t> image, std::vector<uint8_t> wad, bool turnover_control)
        : memory(std::move(image), std::move(wad)), turnover_control_(turnover_control)
    {
        cpu_.db_send_rdy = 1;
        cpu_.db_recv_rdy = 0;
        cpu_.db_recv_msg = 0;
        cpu_.inspect_address = 0;
        cpu_.disable_core_turnover = 0;
    }

    bool finished_warmup() const { return expected_frame_ == 1; }
    void disable_turnover() { turnover_control_ = true; }
    void report_backing_ram() { report_backing_ram_ = true; }

    bool step(uint64_t cycle, unsigned frames)
    {
        cpu_.clk = 0;
        cpu_.reset = cycle < 15;
        cpu_.disable_core_turnover = turnover_control_ && expected_frame_ != 0;
        const auto &fetch = memory.pending[0];
        const auto &data = memory.pending[1];
        cpu_.mb_recv_0_rdy = fetch.pending && cycle >= fetch.ready_at;
        cpu_.mb_recv_1_rdy = data.pending && cycle >= data.ready_at;
        drive_response(cpu_.mb_recv_0_msg, fetch);
        drive_response(cpu_.mb_recv_1_msg, data);
        cpu_.mb_send_0_rdy = !cpu_.reset && !fetch.pending;
        cpu_.mb_send_1_rdy = !cpu_.reset && !data.pending;
        cpu_.eval();

        if (!cpu_.reset) {
            const bool fetch_wait = fetch.pending && !cpu_.mb_recv_0_rdy;
            const bool data_wait = data.pending && !cpu_.mb_recv_1_rdy;
            if (cpu_.mb_recv_0_rdy && cpu_.mb_recv_0_call)
                memory.pending[0].pending = false;
            if (cpu_.mb_recv_1_rdy && cpu_.mb_recv_1_call)
                memory.pending[1].pending = false;

            if (cpu_.db_send_call && record(cpu_.db_send_msg, cycle, frames))
                return true;
            profile_.sample(cpu_, memory.ram, fetch_wait, data_wait);
            if (cpu_.cache_request_lost)
                throw std::runtime_error("CPU fetch arrived while its cache request slot was full");
            if (cpu_.data_writeback_fault)
                throw std::runtime_error("A dirty-line writeback to RAM failed");
            memory.counts.fetch += cpu_.cache_requests;
            memory.counts.hit += cpu_.cache_hit;
            memory.counts.miss += cpu_.cache_miss;
            memory.counts.fill_cycles += cpu_.cache_fill_wait;
            memory.counts.retired += cpu_.retired;
            memory.counts.data_hits += cpu_.data_hit;
            memory.counts.data_misses += cpu_.data_miss;
            memory.counts.data_bypasses += cpu_.data_bypass;
            memory.counts.data_refills += cpu_.data_refill;
            memory.counts.data_writebacks += cpu_.data_writeback;
            memory.counts.data_fill_cycles += cpu_.data_fill_wait;
            memory.counts.fence_cycles += cpu_.data_fence_active;
            memory.counts.hits_under_refill += cpu_.data_hit_under_refill;
            memory.counts.hits_under_writeback += cpu_.data_hit_under_writeback;
            const bool request_accepted = cpu_.data_request_accepted;
            memory.counts.data_requests += request_accepted;
            memory.counts.adjacent_requests += request_accepted && previous_data_request_;
            memory.counts.hit_replacements += request_accepted && cpu_.data_hit;
            previous_data_request_ = request_accepted;
            max_live_loads_ = std::max(max_live_loads_, unsigned(cpu_.live_loads));
            const bool sends_refill = cpu_.mb_send_0_rdy && cpu_.mb_send_0_call;
            const bool sends_data = cpu_.mb_send_1_rdy && cpu_.mb_send_1_call;
            if (sends_data)
                memory.request(1, cpu_.mb_send_1_msg, cycle);
            if (sends_refill)
                memory.request(0, cpu_.mb_send_0_msg, cycle);
            if (cycle % 2000000 == 0)
                std::fprintf(stderr, "Cycle %" PRIu64 ", fetch 0x%" PRIx64
                             ", data 0x%" PRIx64 ", refill beats %" PRIu64
                             ", data requests %" PRIu64 ", pending %d/%d\n",
                             cycle, memory.last_fetch, memory.last_data,
                             memory.counts.refill_beats,
                             memory.counts.read + memory.counts.write,
                             fetch.pending, data.pending);
        }
        cpu_.clk = 1;
        cpu_.eval();
        return false;
    }

private:
    Vlizard_cached cpu_;
    CoreProfile profile_;
    bool turnover_control_;
    bool report_backing_ram_ = false;
    bool previous_data_request_ = false;
    unsigned max_live_loads_ = 0;
    uint64_t start_ = 0;
    Counts before_;
    unsigned expected_frame_ = 0;
    bool trapped_ = false;

    uint64_t frame_hash(uint32_t addr, bool read_cache = true)
    {
        if (addr > memory.ram.size() - frame_size)
            throw std::runtime_error("Framebuffer address outside RAM");
        uint64_t hash = 14695981039346656037ULL;
        for (uint32_t i = 0; i < frame_size; ++i) {
            unsigned sample = 0;
            if (read_cache) {
                cpu_.inspect_address = addr + i;
                cpu_.eval();
                sample = cpu_.inspect_byte;
            }
            hash ^= (sample & 256) ? (sample & 255) : memory.ram[addr + i];
            hash *= 1099511628211ULL;
        }
        return hash;
    }

    bool record(uint64_t word, uint64_t cycle, unsigned frames)
    {
        const unsigned tag = word >> 56;
        const uint64_t value = word & 0x00ffffffffffffffULL;
        switch (tag) {
        case 0x10:
            std::fputc(value & 255, stderr);
            break;
        case 0x11:
            std::fprintf(stderr, "DOOM initialised at cycle %" PRIu64 "\n", cycle);
            break;
        case 0x20:
            if (value != expected_frame_)
                throw std::runtime_error("Unexpected frame start marker");
            start_ = cycle;
            before_ = memory.counts;
            max_live_loads_ = 0;
            profile_.begin();
            if (expected_frame_ == 1) {
                memory.start_serialized();
                std::fprintf(stderr, "Shared service active at cycle %" PRIu64 "\n", cycle);
            }
            break;
        case 0x21: {
            if ((value >> 32) != expected_frame_ || !start_)
                throw std::runtime_error("Unexpected frame end marker");
            const Counts &after = memory.counts;
            std::printf("%u,%" PRIu64, expected_frame_, cycle - start_);
            for (auto count : {&Counts::retired, &Counts::fetch, &Counts::hit, &Counts::miss,
                               &Counts::refill_beats, &Counts::fill_cycles, &Counts::read,
                               &Counts::write, &Counts::wad, &Counts::unaligned, &Counts::fault_reads,
                               &Counts::data_hits, &Counts::data_misses, &Counts::data_bypasses,
                               &Counts::data_refills, &Counts::data_writebacks,
                               &Counts::data_fill_cycles, &Counts::fence_cycles, &Counts::hits_under_refill,
                               &Counts::hits_under_writeback, &Counts::data_requests,
                               &Counts::adjacent_requests, &Counts::hit_replacements})
                std::printf(",%" PRIu64, after.*count - before_.*count);
            const auto framebuffer = static_cast<uint32_t>(value);
            std::printf(",%u,%016" PRIx64, max_live_loads_, frame_hash(framebuffer));
            if (report_backing_ram_)
                std::fprintf(stderr, "Frame %u RAM-only hash %016" PRIx64 "\n",
                             expected_frame_, frame_hash(framebuffer, false));
            profile_.finish(cycle - start_, after.retired - before_.retired);
            std::putchar('\n');
            std::fflush(stdout);
            return ++expected_frame_ == frames;
        }
        case 0xef:
            throw std::runtime_error("Guest terminated with status " + std::to_string(value));
        case 0xf0:
        case 0xf1:
        case 0xf2:
            std::fprintf(stderr, "CPU trap (%02x): 0x%" PRIx64 " at cycle %" PRIu64 "\n",
                         tag, value, cycle);
            trapped_ = true;
            if (tag == 0xf2)
                throw std::runtime_error("Guest took a CPU trap");
            break;
        case 0x30:
            std::fprintf(stderr, "Guest heap bytes used: %" PRIu64 "\n", value);
            break;
        case 0x31:
            if (trapped_ || expected_frame_ != frames)
                throw std::runtime_error("Guest ended before the requested frames");
            return true;
        default:
            throw std::runtime_error("Unknown guest debug message");
        }
        return false;
    }

};

void csv_header()
{
    std::printf("frame,cycles,retired,fetch_requests,cache_hits,cache_misses,refill_beats,"
              "fill_cycles,data_reads,data_writes,wad_reads,unaligned,fault_reads,"
              "data_hits,data_misses,data_bypasses,data_refills,data_writebacks,"
              "data_fill_cycles,fence_cycles,hits_under_refill,hits_under_writeback,"
              "data_requests,adjacent_requests,hit_replacements,max_live_loads,fnv1a");
    CoreProfile::csv_header();
    std::putchar('\n');
}

void complete_run(Benchmark &benchmark, uint64_t cycle, uint64_t limit, unsigned frames)
{
    for (; cycle < limit; ++cycle) {
        if (benchmark.step(cycle, frames)) {
            std::fprintf(stderr, "Completed %u frames at cycle %" PRIu64 "\n", frames, cycle);
            return;
        }
    }
    throw std::runtime_error("Cycle limit reached");
}

int run_control(Benchmark &benchmark, const std::string &stem,
                uint64_t start, uint64_t limit, unsigned frames)
{
    if (!std::freopen((stem + ".log").c_str(), "w", stderr) ||
        !std::freopen((stem + ".csv").c_str(), "w", stdout))
        return 1;
    try {
        benchmark.disable_turnover();
        csv_header();
        complete_run(benchmark, start, limit, frames);
        std::fflush(nullptr);
        return 0;
    } catch (const std::exception &error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}
}

int main(int argc, char **argv)
{
    try {
        const bool no_turnover = argc == 6 && std::string(argv[5]) == "--no-core-turnover";
        const bool report_ram = argc == 6 && std::string(argv[5]) == "--report-backing-ram";
        const bool compare = argc == 7 && std::string(argv[5]) == "--compare-core";
        if (argc != 5 && !no_turnover && !report_ram && !compare)
            throw std::runtime_error("Usage: Vlizard_cached image.bin doom1.wad frames max_cycles "
                                     "[--no-core-turnover | --compare-core stem | --report-backing-ram]");
        const auto frame_count = std::stoul(argv[3]);
        const uint64_t limit = std::stoull(argv[4]);
        if (!frame_count || frame_count > 65 || !limit)
            throw std::runtime_error("Select between 1 and 65 frames and a positive cycle limit");
        Benchmark benchmark(read_file(argv[1]), read_file(argv[2]), no_turnover);
        if (report_ram)
            benchmark.report_backing_ram();
        csv_header();
        if (!compare || frame_count == 1) {
            complete_run(benchmark, 0, limit, frame_count);
            return 0;
        }
        for (uint64_t cycle = 0; cycle < limit; ++cycle) {
            benchmark.step(cycle, frame_count);
            if (!benchmark.finished_warmup())
                continue;
            std::fflush(nullptr);
            const pid_t control = fork();
            if (control == 0)
                std::_Exit(run_control(benchmark, argv[6], cycle + 1, limit, frame_count));
            if (control < 0)
                throw std::runtime_error("Could not fork the core-turnover control");
            complete_run(benchmark, cycle + 1, limit, frame_count);
            int status = 0;
            return waitpid(control, &status, 0) == control && WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : 1;
        }
        throw std::runtime_error("Cycle limit reached");
    } catch (const std::exception &error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}
