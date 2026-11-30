#!/usr/bin/env python3
"""Expose passive cycle probes on the generated compact Lizard top module."""
import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("rtl", type=Path)
parser.add_argument("cached", type=Path)
parser.add_argument("output_directory", type=Path)
parser.add_argument("--regular-slots", type=int, choices=range(1, 9), default=8)
parser.add_argument("--memory-slots", type=int, choices=range(1, 9), default=4)
args = parser.parse_args()

source = args.rtl.read_text()
buffered_issue = "wire issue_valid;" in source
start = source.index("module proc #(")
stop = source.index("\nendmodule", start)
top = source[start:stop]
head = "commit$cflow_get_head_seq"
is_mem = "(issue_selector$in_peek_msg[130:128] == 3'd6 && issue_selector$in_peek_msg[1:0] == 0)"
is_store = "issue_selector$in_peek_msg[131]"


def at_head(path, valid, field):
    return f"({valid} && {path}{field} == {head})"


def queue_value(queue, slot, name):
    return f"{queue}.iq.slots_${slot:03d}${name}"


def head_in_queue(ready):
    candidates = []
    for queue, count in (("oo_issue", args.regular_slots), ("io_issue", args.memory_slots)):
        for i in range(count):
            valid = queue_value(queue, i, "status_valid")
            if ready:
                valid += " && " + queue_value(queue, i, "status_ready")
            candidates.append(at_head(queue_value(queue, i, "peek_value"), valid, "[75:72]"))
    return " || ".join(candidates)


probes = {
    "rob_count": (5, "cflow.seq.num$read_data"),
    "regular_valid": (8, "{" + ", ".join(
        ["1'b0"] * (8 - args.regular_slots)
        + [queue_value("oo_issue", i, "status_valid")
           for i in reversed(range(args.regular_slots))]) + "}"),
    "memory_valid": (args.memory_slots, "{" + ", ".join(
        queue_value("io_issue", i, "status_valid")
        for i in reversed(range(args.memory_slots))) + "}"),
    "regular_ready": (1, "oo_issue$peek_rdy"),
    "memory_ready": (1, "io_issue$peek_rdy"),
    "regular_issue": (1, "oo_issue$take_call"),
    "memory_issue": (1, "io_issue$take_call"),
    "head_seq": (4, head),
    "head_done": (1, "commit.rob$check_done_is_rdy"),
    "head_commit": (1, "commit$cflow_commit_call"),
    "head_status": (2, "commit.rob$peek_value[1:0]"),
    "head_pc": (64, "commit.rob$peek_value[65:2]"),
    "head_store_ready": (1, "commit$store_data_available_ret"),
    "head_store_port_ready": (1, "commit$send_store_rdy"),
    "fence_wait": (1, "!commit.wait_for_fence"),
    "alloc": (1, "cflow.seq$allocate_call"),
    "alloc_seq": (4, "rename$register_seq"),
    "alloc_pc": (64, "rename$register_pc"),
    "alloc_status": (2, "rename$in_peek_msg[1:0]"),
    "branch_resolve": (1, "branch$cflow_redirect_call"),
    "branch_miss": (1, "cflow.branch_redirect_"),
    "branch_seq": (4, "branch$cflow_redirect_seq"),
    "branch_pc": (64, "branch$btb_write_key"),
    "branch_taken": (1, "!branch$btb_write_remove"),
    "redirect": (1, "cflow$check_redirect_redirect"),
    "redirect_target": (64, "cflow$check_redirect_target"),
    "commit_redirect": (1, "cflow.commit_redirect_"),
    "fetch_ready": (1, "fetch$peek_rdy"),
    "fetch_pc": (64, "fetch$peek_msg[65:2]"),
    "fetch_consume": (1, "fetch$take_call"),
    "decode_ready": (1, "rename$in_peek_rdy"),
    "rename_offer": (1, "rename.stage$process_call"),
    "rename_rob_block": (1, "!cflow.seq$allocate_rdy"),
    "rename_checkpoint_block": (1, "rename$register_speculative && !cflow$dflow_snapshot_rdy"),
    "rename_store_id_block": (1, "rename$register_store && !cflow$dflow_get_store_id_rdy"),
    "rename_preg_block": (1, "rename$in_peek_msg[148] && !rename$get_dst_rdy"),
    "rename_serial_block": (1, "cflow.serial$read_data || (rename$register_serialize && cflow.seq$free_rdy)"),
    "regular_iq_block": (1, f"issue_selector$in_peek_rdy && (!{is_mem} || {is_store}) && !oo_issue$can_take_rdy"),
    "memory_iq_block": (1, f"issue_selector$in_peek_rdy && {is_mem} && !io_issue$can_take_rdy"),
    "head_mem_request": (1, at_head(
        "mem.issue_message" if buffered_issue else "mem$in_peek_msg",
        "mem.issue_valid" if buffered_issue else "mem$in_peek_rdy",
        "[72:69]")),
    "head_mem_response": (1, " || ".join(at_head(f"mem.load_message[{i}]",
        f"mem.pending[{i}] && !mem.dead[{i}]", "[72:69]") for i in range(2))),
    "head_load_order_block": (1, "mem$store_pending_pending"),
    "load_port_ready": (1, "mem$send_load_rdy"),
    "divider_busy": (1, "m_pipe.div.divider.busy$read_data"),
    "head_queued": (1, head_in_queue(False)),
    "head_queue_ready": (1, head_in_queue(True)),
    "head_dispatch": (1, " || ".join(at_head(f"{unit}$peek_msg", f"{unit}$peek_rdy", "[72:69]")
        for unit in ("io_dispatch", "oo_dispatch"))),
    "head_wb_offer": (1, " || ".join(at_head(f"{unit}$peek_msg", f"{unit}$peek_rdy", "[72:69]")
        for unit in ("alu", "branch", "csr_pipe", "m_pipe", "mem"))),
    "head_wb_grant": (1, " || ".join(at_head(f"writeback_arbiter${unit}_peek_msg",
        f"writeback_arbiter${unit}_take_call", "[72:69]")
        for unit in ("alu", "branch", "csr", "m_pipe", "mem"))),
    "result_bus_used": (1, "writeback_arbiter$peek_rdy && writeback_arbiter$take_call"),
}

ports = "".join(f",\n  output logic [{width - 1}:0] prof_{name}"
                for name, (width, _) in probes.items())
assigns = "\n".join(f"  assign prof_{name} = {expression};"
                    for name, (_, expression) in probes.items())
assert top.count("\n);") == 1
top = top.replace("\n);", ports + "\n);", 1)
(args.output_directory / "probed-core.sv").write_text(source[:start] + top + "\n" + assigns + source[stop:])

wrapper = args.cached.read_text()
extra = ",\n    output wire [3:0] prof_data_state"
wrapper = wrapper.replace("\n);", ports + extra + "\n);", 1)
original = ".data_fence_done(fence_done), .core_turnover(core_turnover)\n"
assert wrapper.count(original) == 1
wrapper = wrapper.replace(original, original.rstrip() + "".join(
    f",\n        .prof_{name}(prof_{name})" for name in probes) + "\n", 1)
wrapper = wrapper.replace("\nendmodule", "\n    assign prof_data_state = dcache.state;\nendmodule", 1)
(args.output_directory / "probed-cache-top.sv").write_text(wrapper)
