#!/usr/bin/env python3
"""Attach the LUT-RAM branch target buffer to generated Lizard RTL."""
import re
import sys
from pathlib import Path

source, destination = map(Path, sys.argv[1:])
rtl = source.read_text()
for pattern, replacement in (
    (r"^module proc\n\(",
     "module proc #(parameter integer BTB_INDEX_BITS = 6, parameter bit ADDRESS_PIPE = 0)\n("),
    (r"^  RandomReplacementCAM_\w+ btb$", "  lizard_btb #(.INDEX_BITS(BTB_INDEX_BITS)) btb"),
):
    rtl, count = re.subn(pattern, replacement, rtl, flags=re.M)
    if count != 1:
        raise SystemExit(f"Unexpected generated RTL for {pattern!r}")
destination.write_text(rtl)
