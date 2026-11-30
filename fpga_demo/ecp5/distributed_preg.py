#!/usr/bin/env python3
"""Use inferred distributed RAM for the FPGA physical register file."""
import argparse
import re
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()

rtl = args.source.read_text()
instance = re.search(r"^\s*(AsynchronousRAM_\w+) preg_file\s*\(", rtl, re.M)
if instance is None:
    raise SystemExit("Could not find the physical register file")
name = instance[1]
pattern = rf"(^module {name}\b.*?^\);\n)(.*?)(^endmodule[^\n]*)"
module = re.search(pattern, rtl, re.M | re.S)
if module is None:
    raise SystemExit("Could not find its module declaration")

registers = re.findall(r"^  logic\s+\[\s*63:0\] regs\$\d{3};$", module[2], re.M)
reads = re.findall(r"output logic\s+\[\s*63:0\] (read_data\$\d{3}),", module[1])
if not registers or len(reads) != 4 or "write_data$001" in module[1]:
    raise SystemExit("Expected a 64-bit register file with four reads and one write")
nwords = len(registers)

# FPGA LUT RAM has no synchronous array reset. Track which words have
# been written since reset, and keep the original same-cycle forwarding.
body = f"""
  (* ram_style = "distributed" *) logic [63:0] words [0:{nwords - 1}];
  logic [{nwords - 1}:0] written;
  wire word_write = write_call$000 && !reset;

  always @(posedge clk) begin
    if (word_write)
      words[write_addr$000] <= write_data$000;
    if (reset)
      written <= '0;
    else if (write_call$000)
      written[write_addr$000] <= 1'b1;
  end
"""
for result in reads:
    address = result.replace("read_data", "read_addr")
    body += f"""
  assign {result} = write_call$000 && write_addr$000 == {address}
    ? write_data$000
    : (written[{address}] ? words[{address}] : 64'b0);
"""

args.output.write_text(rtl[:module.start(2)] + body + rtl[module.start(3):])
