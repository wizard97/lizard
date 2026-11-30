#!/usr/bin/env python3
"""Attach the LUT-RAM branch target buffer to generated Lizard RTL."""
import re
import sys
from pathlib import Path

source, destination = map(Path, sys.argv[1:])
rtl = source.read_text()
for pattern, replacement in (
    (r"^module proc\n\(",
     "module proc #(parameter integer BTB_INDEX_BITS = 6, parameter bit ADDRESS_PIPE = 0,\n"
     "              parameter integer DIRECTION_INDEX_BITS = 0)\n("),
    (r"^  RandomReplacementCAM_\w+ btb$",
     "  lizard_btb #(.INDEX_BITS(BTB_INDEX_BITS), .DIRECTION_INDEX_BITS(DIRECTION_INDEX_BITS)) btb"),
    (r"^(  lizard_btb [^\n]+ btb\n  \()$",
     r"\1\n    .write_conditional ( branch_conditional ),"),
):
    rtl, count = re.subn(pattern, replacement, rtl, flags=re.M)
    if count != 1:
        raise SystemExit(f"Unexpected generated RTL for {pattern!r}")
if not re.search(r"^  assign branch_conditional +=", rtl, flags=re.M):
    raise SystemExit("Generated RTL is missing the branch outcome type")
destination.write_text(rtl)
