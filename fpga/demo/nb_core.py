#!/usr/bin/env python3
"""Connect tagged load returns to the generated Lizard core."""
import argparse
import re
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path)
parser.add_argument("destination", type=Path)
parser.add_argument("--load-slots", type=int, choices=(2, 4), default=2)
args = parser.parse_args()
source = args.source.read_text()


def replace(old, new):
    global source
    if source.count(old) != 1:
        raise SystemExit(f"Unexpected compact RTL for {old!r}")
    source = source.replace(old, new, 1)


def find(pattern):
    matches = re.findall(pattern, source, re.M)
    if len(matches) != 1:
        raise SystemExit(f"Unexpected generated RTL mapping for {pattern!r}")
    return matches[0]


memory = find(r"^  (PipelineWrapper_\w+) mem$")
request_stage = find(r"^module (MemRequestStage_\w+)$")
response_stage = find(r"^module (MemResponseStage_\w+)$")
message_high_bit = int(find(r"^  logic\s+\[\s*(\d+):0\] mem\$in_peek_msg;$"))
if message_high_bit not in (261, 262):
    raise SystemExit(f"Unexpected generated memory message width {message_high_bit + 1}")

replace("  input logic data_fence_done\n);", "  input logic data_fence_done,\n  input logic core_turnover\n);")
replace(f"{memory} mem",
        f"nb_mem_pipe #(.LOAD_SLOTS({args.load_slots}), .EXTRA_SEQUENCE_BITS({message_high_bit - 261})) mem")
replace("  // mem temporaries", """  // The original mflow keeps the store address/data tables and store ACK.
  wire [1:0] nb_load_tag;
  wire nb_store_response = mb_recv_1_rdy && mb_recv_1_msg[72];
  wire nb_store_draining;
  reg nb_store_pending;

  // mem temporaries""")
store_pending = """  assign nb_store_draining = nb_store_response && mflow$mb_recv_call;
  always @(posedge clk) begin
    if (reset) nb_store_pending <= 0;
    else if (mflow$mb_send_call) nb_store_pending <= 1;
    else if (nb_store_draining) nb_store_pending <= 0;
  end

"""
# Keep the store logic after the generated mflow signal declarations.
first_module_end = source.index("\nendmodule")
source = source[:first_module_end] + "\n" + store_pending + source[first_module_end:]
replace("    .recv_load_data           ( mem$recv_load_data ),",
        "    .recv_load_data           ( mem$recv_load_data ),\n"
        "    .recv_load_tag            ( {mb_recv_1_msg[69], mb_recv_1_msg[71]} ),\n"
        "    .core_turnover            ( core_turnover ),\n"
        "    .send_load_tag            ( nb_load_tag ),")
for key, old, new in (
    ("mb_recv_1_call", "mflow$mb_recv_call", "mflow$mb_recv_call || mem$recv_load_call"),
    ("mb_send_1_call", "mflow$mb_send_call", "mflow$mb_send_call || mem$send_load_call"),
    ("mb_send_1_msg", "mflow$mb_send_msg", "mflow$mb_send_call ? mflow$mb_send_msg :\n"
     "      {4'd0, nb_load_tag[0], mem$send_load_addr, mem$send_load_size[2:0], 63'b0, nb_load_tag[1]}"),
    ("mem$recv_load_data", "mflow$recv_load_data", "mb_recv_1_msg[63:0]"),
    ("mem$recv_load_rdy", "mflow$recv_load_rdy", "mb_recv_1_rdy && !mb_recv_1_msg[72]"),
    ("mem$send_load_rdy", "mflow$send_load_rdy", "mb_send_1_rdy && !mflow$mb_send_call"),
    ("mflow$mb_recv_rdy", "mb_recv_1_rdy", "nb_store_response"),
    ("mflow$mb_send_rdy", "mb_send_1_rdy", "mb_send_1_rdy && (!nb_store_pending || (core_turnover && nb_store_draining))"),
    ("mflow$recv_load_call", "mem$recv_load_call", "1'b0"),
    ("mflow$send_load_call", "mem$send_load_call", "1'b0"),
):
    pattern = rf"(  assign {re.escape(key)}\s*= ){re.escape(old)};"
    source, count = re.subn(pattern, lambda m: m[1] + new + ";", source)
    if count != 1:
        raise SystemExit(f"Unexpected compact RTL mapping for {key}")

pipe = Path(__file__).with_name("nb_mem_pipe.sv").read_text()
pipe = pipe.replace("MemRequestStage_0x3915107872e9ba5b", request_stage)
pipe = pipe.replace("MemResponseStage_0x15a6673674dcb750", response_stage)
args.destination.write_text(source + "\n" + pipe)
