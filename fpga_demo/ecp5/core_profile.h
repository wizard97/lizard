#pragma once

#ifndef MEMORY_ENTRIES
#define MEMORY_ENTRIES 4
#endif

// Simulation-only counters populated from the compact Lizard RTL probes.
class CoreProfile {
public:
    void begin()
    {
        frame_ = {};
        active_ = true;
    }

    void sample(const Vlizard_cached &cpu, const std::vector<uint8_t> &ram,
                bool fetch_wait, bool data_wait)
    {
        const auto &head = slots_[cpu.prof_head_seq];
        const bool retired = cpu.prof_head_commit && cpu.prof_head_status == 0;
        if (cpu.prof_redirect) {
            recovering_ = cpu.prof_branch_miss && !cpu.prof_commit_redirect;
            target_ = cpu.prof_redirect_target;
        }
        if (recovering_ && cpu.prof_fetch_ready && cpu.prof_fetch_consume &&
            cpu.prof_fetch_pc == target_)
            recovering_ = false;

        if (cpu.prof_branch_resolve) {
            auto &branch = slots_[cpu.prof_branch_seq];
            const bool matched = is_branch(branch.kind) && branch.pc == cpu.prof_branch_pc;
            if (matched) {
                branch.resolved = true;
                branch.miss = cpu.prof_branch_miss;
                branch.taken = cpu.prof_branch_taken;
            }
            if (active_) {
                ++frame_.resolved;
                frame_.execute_misses += cpu.prof_branch_miss;
                frame_.unmatched_resolves += !matched;
            }
        }
        if (active_)
            record(cpu, head, retired, fetch_wait, data_wait);
        if (cpu.prof_alloc) {
            const uint64_t pc = cpu.prof_alloc_pc;
            auto &slot = slots_[cpu.prof_alloc_seq];
            slot = {pc, Kind::invalid};
            if (cpu.prof_alloc_status == 0 && pc < ram.size() - 3)
                slot.kind = decode(ram.data() + pc);
        }
    }

    static void csv_header();
    void finish(uint64_t elapsed, uint64_t retired);

private:
    enum class Kind { invalid, other, load, store, fence, conditional, jal, jalr, divide };

    struct Slot {
        uint64_t pc = 0;
        Kind kind = Kind::invalid;
        bool resolved = false;
        bool miss = false;
        bool taken = false;
    };

    struct Histogram {
        const char *name;
        const uint64_t *values;
        unsigned size;
    };

    struct Frame {
        uint64_t cycles = 0, retired = 0, exception_commits = 0, commit_redirects = 0;
        uint64_t allocations = 0, regular_issues = 0, memory_issues = 0;
        uint64_t regular_no_ready = 0, memory_no_ready = 0;
        uint64_t cond = 0, cond_taken = 0, cond_miss = 0;
        uint64_t jal = 0, jal_miss = 0, jalr = 0, jalr_miss = 0;
        uint64_t resolved = 0, execute_misses = 0, unmatched_resolves = 0;
        uint64_t unresolved_retired = 0, head_pc_mismatch = 0;
        uint64_t fetch_wait = 0, data_wait = 0, either_wait = 0, no_retire_either_wait = 0;
        uint64_t fetch_starved = 0, branch_recovery = 0, no_retire_branch_recovery = 0;
        uint64_t rob_empty_recovery = 0, no_decode_recovery = 0;
        uint64_t rob_empty_no_recovery = 0, fetch_frontend_empty = 0;
        uint64_t result_bus_used = 0, head_branch = 0;
        uint64_t head_queued_unready = 0, head_queued_ready = 0, head_dispatch = 0;
        uint64_t head_pending_load = 0, head_wb_granted = 0, head_wb_blocked = 0;
        uint64_t head_done_waiting = 0, head_other_execution = 0, head_empty = 0;
        uint64_t no_head_fetch = 0, no_head_other = 0, head_data_external = 0;
        uint64_t head_data_fill = 0, head_data_writeback = 0, head_data_bypass = 0;
        uint64_t head_data_controller = 0, head_fill_controller = 0, head_writeback_controller = 0;
        uint64_t i_refill_no_retire = 0, d_refill_no_retire = 0, writeback_no_retire = 0;
        uint64_t i_refill_frontend_empty = 0, d_writeback_cycles = 0;
        uint64_t head_memory_pipeline = 0, head_store_operand = 0, head_load_order = 0;
        uint64_t head_divide = 0, head_other = 0;
        uint64_t loads = 0, stores = 0, divides = 0, divider_busy = 0;
        uint64_t rename_block = 0, blocked_rob = 0, blocked_checkpoint = 0;
        uint64_t blocked_store_id = 0, blocked_preg = 0, blocked_serial = 0;
        uint64_t blocked_regular_iq = 0, blocked_memory_iq = 0;
        std::array<uint64_t, 17> rob{};
        std::array<uint64_t, 9> regular{};
        std::array<uint64_t, MEMORY_ENTRIES + 1> memory{};

        // Keep the column names and order identical for the header and rows.
        auto fields() const
        {
#define FIELD(name) std::pair{#name, name}
            return std::array{
                FIELD(exception_commits), FIELD(commit_redirects),
                FIELD(allocations), FIELD(regular_issues), FIELD(memory_issues),
                FIELD(regular_no_ready), FIELD(memory_no_ready),
                FIELD(cond), FIELD(cond_taken), FIELD(cond_miss),
                FIELD(jal), FIELD(jal_miss), FIELD(jalr), FIELD(jalr_miss),
                FIELD(resolved), FIELD(execute_misses), FIELD(unmatched_resolves),
                FIELD(unresolved_retired), FIELD(head_pc_mismatch),
                FIELD(fetch_wait), FIELD(data_wait), FIELD(either_wait), FIELD(no_retire_either_wait),
                FIELD(fetch_starved), FIELD(branch_recovery), FIELD(no_retire_branch_recovery),
                FIELD(rob_empty_recovery), FIELD(no_decode_recovery),
                FIELD(rob_empty_no_recovery), FIELD(fetch_frontend_empty),
                FIELD(result_bus_used), FIELD(head_branch), FIELD(head_empty),
                FIELD(head_queued_unready), FIELD(head_queued_ready), FIELD(head_dispatch),
                FIELD(head_pending_load), FIELD(head_wb_granted), FIELD(head_wb_blocked),
                FIELD(head_done_waiting), FIELD(head_other_execution),
                FIELD(no_head_fetch), FIELD(no_head_other), FIELD(head_data_external),
                FIELD(head_data_fill), FIELD(head_data_writeback), FIELD(head_data_bypass),
                FIELD(head_data_controller), FIELD(head_fill_controller), FIELD(head_writeback_controller),
                FIELD(i_refill_no_retire), FIELD(d_refill_no_retire), FIELD(writeback_no_retire),
                FIELD(i_refill_frontend_empty), FIELD(d_writeback_cycles),
                FIELD(head_memory_pipeline), FIELD(head_store_operand), FIELD(head_load_order),
                FIELD(head_divide), FIELD(head_other),
                FIELD(loads), FIELD(stores), FIELD(divides), FIELD(divider_busy),
                FIELD(rename_block), FIELD(blocked_rob), FIELD(blocked_checkpoint),
                FIELD(blocked_store_id), FIELD(blocked_preg), FIELD(blocked_serial),
                FIELD(blocked_regular_iq), FIELD(blocked_memory_iq),
            };
#undef FIELD
        }
        auto queue_fields() const
        {
            return std::array<Histogram, 3>{{
                {"rob", rob.data(), static_cast<unsigned>(rob.size())},
                {"regular_iq", regular.data(), static_cast<unsigned>(regular.size())},
                {"memory_iq", memory.data(), static_cast<unsigned>(memory.size())},
            }};
        }
    };

    static Kind decode(const uint8_t *inst)
    {
        switch (inst[0] & 0x7f) {
        case 0x03: return Kind::load;
        case 0x23: return Kind::store;
        case 0x0f: return Kind::fence;
        case 0x63: return Kind::conditional;
        case 0x6f: return Kind::jal;
        case 0x67: return Kind::jalr;
        case 0x33:
        case 0x3b:
            if ((inst[1] & 0x40) && (inst[3] >> 1) == 1)
                return Kind::divide;
        }
        return Kind::other;
    }

    static bool is_branch(Kind kind)
    {
        return kind == Kind::conditional || kind == Kind::jal || kind == Kind::jalr;
    }

    void record(const Vlizard_cached &cpu, const Slot &head, bool retired, bool fetch_wait, bool data_wait)
    {
        auto &f = frame_;
        const unsigned rob = cpu.prof_rob_count;
        const unsigned regular = __builtin_popcount(cpu.prof_regular_valid);
        const unsigned memory = __builtin_popcount(cpu.prof_memory_valid);
        ++f.cycles;
        ++f.rob.at(rob);
        ++f.regular[regular];
        ++f.memory[memory];
        f.allocations += cpu.prof_alloc;
        f.regular_issues += cpu.prof_regular_issue;
        f.memory_issues += cpu.prof_memory_issue;
        f.regular_no_ready += regular && !cpu.prof_regular_ready;
        f.memory_no_ready += memory && !cpu.prof_memory_ready;
        f.divider_busy += cpu.prof_divider_busy;
        f.result_bus_used += cpu.prof_result_bus_used;
        f.exception_commits += cpu.prof_head_commit && cpu.prof_head_status != 0;
        f.commit_redirects += cpu.prof_commit_redirect;

        f.blocked_regular_iq += cpu.prof_regular_iq_block;
        f.blocked_memory_iq += cpu.prof_memory_iq_block;
        if (cpu.prof_rename_offer && !cpu.prof_alloc) {
            ++f.rename_block;
            f.blocked_rob += cpu.prof_rename_rob_block;
            f.blocked_checkpoint += cpu.prof_rename_checkpoint_block;
            f.blocked_store_id += cpu.prof_rename_store_id_block;
            f.blocked_preg += cpu.prof_rename_preg_block;
            f.blocked_serial += cpu.prof_rename_serial_block;
        }

        const bool fetch_starved = fetch_wait && !cpu.prof_fetch_ready && !cpu.prof_decode_ready;
        // State encodings from the data cache's RTL.
        const bool writeback = cpu.prof_data_state >= 5 && cpu.prof_data_state <= 7;
        const bool bypass = cpu.prof_data_state == 8 || cpu.prof_data_state == 9;
        f.i_refill_frontend_empty += cpu.cache_fill_wait && !cpu.prof_fetch_ready && !cpu.prof_decode_ready;
        f.i_refill_no_retire += cpu.cache_fill_wait && !retired;
        f.d_refill_no_retire += cpu.data_fill_wait && !retired;
        f.writeback_no_retire += writeback && !retired;
        f.d_writeback_cycles += writeback;
        f.fetch_wait += fetch_wait;
        f.data_wait += data_wait;
        f.either_wait += fetch_wait || data_wait;
        f.no_retire_either_wait += !retired && (fetch_wait || data_wait);
        f.fetch_starved += fetch_starved;
        f.branch_recovery += recovering_;
        f.no_retire_branch_recovery += !retired && recovering_;
        f.rob_empty_recovery += !rob && recovering_;
        f.rob_empty_no_recovery += !rob && !recovering_;
        f.no_decode_recovery += !cpu.prof_decode_ready && recovering_;
        f.fetch_frontend_empty += !cpu.prof_fetch_ready && !cpu.prof_decode_ready;

        if (retired) {
            ++f.retired;
            f.head_pc_mismatch += head.pc != cpu.prof_head_pc || head.kind == Kind::invalid;
            f.loads += head.kind == Kind::load;
            f.stores += head.kind == Kind::store;
            f.divides += head.kind == Kind::divide;
            f.unresolved_retired += is_branch(head.kind) && !head.resolved;
            switch (head.kind) {
            case Kind::conditional:
                ++f.cond;
                f.cond_taken += head.taken;
                f.cond_miss += head.miss;
                break;
            case Kind::jal:
                ++f.jal;
                f.jal_miss += head.miss;
                break;
            case Kind::jalr:
                ++f.jalr;
                f.jalr_miss += head.miss;
                break;
            default:
                break;
            }
            return;
        }

        // Locate the oldest non-retiring instruction in the core.
        f.head_branch += rob && is_branch(head.kind);
        if (!rob)
            ++f.head_empty;
        else if (cpu.prof_head_done)
            ++f.head_done_waiting;
        else if (cpu.prof_head_wb_offer) {
            if (cpu.prof_head_wb_grant)
                ++f.head_wb_granted;
            else
                ++f.head_wb_blocked;
        } else if (cpu.prof_head_mem_response)
            ++f.head_pending_load;
        else if (cpu.prof_head_dispatch)
            ++f.head_dispatch;
        else if (cpu.prof_head_queued) {
            if (cpu.prof_head_queue_ready)
                ++f.head_queued_ready;
            else
                ++f.head_queued_unready;
        } else
            ++f.head_other_execution;

        // Assign each non-retire cycle to one observable head condition.
        if (!rob) {
            if (fetch_starved)
                ++f.no_head_fetch;
            else
                ++f.no_head_other;
        } else if (head.kind == Kind::load || head.kind == Kind::store || head.kind == Kind::fence) {
            const bool at_data_port = (head.kind == Kind::load &&
                (cpu.prof_head_mem_response || (cpu.prof_head_mem_request && !cpu.prof_load_port_ready))) ||
                (head.kind == Kind::store && cpu.prof_head_done && cpu.prof_head_store_ready &&
                 !cpu.prof_head_store_port_ready) ||
                (head.kind == Kind::fence && cpu.prof_head_done && cpu.prof_fence_wait);
            if (head.kind == Kind::load && cpu.prof_head_mem_request && cpu.prof_head_load_order_block)
                ++f.head_load_order;
            else if (data_wait && at_data_port) {
                ++f.head_data_external;
                f.head_data_fill += cpu.data_fill_wait;
                f.head_data_writeback += writeback;
                f.head_data_bypass += bypass;
            } else if (at_data_port && cpu.prof_data_state != 0) {
                ++f.head_data_controller;
                f.head_fill_controller += cpu.data_fill_wait;
                f.head_writeback_controller += writeback;
            } else if (head.kind == Kind::store && cpu.prof_head_done && !cpu.prof_head_store_ready)
                ++f.head_store_operand;
            else
                ++f.head_memory_pipeline;
        } else if (head.kind == Kind::divide && cpu.prof_divider_busy) {
            ++f.head_divide;
        } else {
            ++f.head_other;
        }
    }

    std::array<Slot, 16> slots_{};
    Frame frame_{};
    bool active_ = false;
    bool recovering_ = false;
    uint64_t target_ = 0;
};

inline void CoreProfile::csv_header()
{
    Frame frame;
    for (const auto &field : frame.fields())
        std::printf(",%s", field.first);
    for (const auto &queue : frame.queue_fields())
        for (unsigned i = 0; i < queue.size; ++i)
            std::printf(",%s_occ_%u", queue.name, i);
}

inline void CoreProfile::finish(uint64_t elapsed, uint64_t retired)
{
    if (frame_.cycles != elapsed || frame_.retired != retired || frame_.head_pc_mismatch || frame_.unresolved_retired)
        throw std::runtime_error("Profiling counters failed retirement or cycle validation");
    for (const auto &field : frame_.fields())
        std::printf(",%" PRIu64, field.second);
    for (const auto &queue : frame_.queue_fields())
        for (unsigned i = 0; i < queue.size; ++i)
            std::printf(",%" PRIu64, queue.values[i]);
    active_ = false;
}
