#!/usr/bin/env python3
"""Connect the compact core's commit fence to the write-back cache."""
import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()

source = args.source.read_text()


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise SystemExit(f"The expected compact RTL anchor was not found: {old!r}")
    return text.replace(old, new, 1)


source = replace_once(
    source,
    "assign commit$store_acks_outstanding_ret         = mflow$store_acks_outstanding_ret;",
    "assign commit$store_acks_outstanding_ret         = mflow$store_acks_outstanding_ret || !data_fence_done;",
)
source = replace_once(source, ".btb_clear_call                  ( commit$btb_clear_call )",
                      ".btb_clear_call                  ( commit$btb_clear_call ),\n"
                      "    .data_fence_request              ( data_fence_request )")
source = replace_once(source, "  output logic  [   0:0] btb_clear_call,\n",
                      "  output logic  [   0:0] btb_clear_call,\n  output logic data_fence_request,\n")
source = replace_once(source, "  assign cflow_commit_call        = rob_remove;",
                      "  assign cflow_commit_call        = rob_remove;\n"
                      "  assign data_fence_request = cflow_get_head_rdy && rob$check_done_is_rdy &&\n"
                      "                              rob$peek_value[1:0] == 0 && rob$peek_value[66];")
start = source.index("module proc\n(")
end = source.index("\nendmodule", start)
top = source[start:end].replace(
    "\n);", ",\n  output logic instruction_invalidate,\n  output logic retired,\n"
    "  output logic data_fence_request,\n  input logic data_fence_done\n);", 1)
top += "\n  assign instruction_invalidate = commit$btb_clear_call;\n"
top += "  assign retired = commit$cflow_commit_call && !commit$write_csr_call$000;\n"
args.output.write_text(source[:start] + top + source[end:])
