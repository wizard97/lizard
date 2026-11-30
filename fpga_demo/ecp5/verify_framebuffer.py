#!/usr/bin/env python3
"""Check framebuffer visibility to a reader of backing RAM."""
import csv
import re
import sys
from pathlib import Path

frames, log = map(Path, sys.argv[1:])
with frames.open(newline="") as stream:
    rows = list(csv.DictReader(stream))
expected = 14695981039346656037
for byte in bytes.fromhex("efcdab8967452301") * 8000:
    expected = ((expected ^ byte) * 1099511628211) & ((1 << 64) - 1)
expected = f"{expected:016x}"
ram_hashes = dict(re.findall(r"^Frame (\d+) RAM-only hash ([0-9a-f]{16})$", log.read_text(), re.M))
if ([row["frame"] for row in rows] != ["0", "1"] or
        any(row["fnv1a"] != expected for row in rows) or
        ram_hashes.get("0") in (None, expected) or ram_hashes.get("1") != expected):
    raise SystemExit("Framebuffer visibility check failed")
print(f"PASS: CPU hash {expected}, backing RAM {ram_hashes['0']} before FENCE, {ram_hashes['1']} after")
