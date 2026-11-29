#!/usr/bin/env python3
"""Check the RTL Doom replay against the native build of the same guest."""
import csv
import re
import sys
from pathlib import Path

profile, reference = map(Path, sys.argv[1:])
hashes = re.findall(r"^reference,(\d+),([0-9a-f]{16})$", reference.read_text(), re.M)
with profile.open(newline="") as stream:
    frames = list(csv.DictReader(stream))

if [frame["frame"] for frame in frames] != ["0", "1", "2", "3"]:
    raise SystemExit("Expected one warm-up frame and three scored frames")
if [(frame["frame"], frame["fnv1a"]) for frame in frames] != hashes:
    raise SystemExit("Framebuffer hashes differ from the native replay")
errors = ("exception_commits", "head_pc_mismatch", "unresolved_retired")
if any(int(frame[key]) for frame in frames for key in errors):
    raise SystemExit("Retirement probe reported an exception or incorrect instruction")
if max(int(frame["max_live_loads"]) for frame in frames) != 2:
    raise SystemExit("Doom did not exercise both outstanding load slots")
for key in ("hits_under_refill", "hits_under_writeback"):
    if not any(int(frame[key]) for frame in frames):
        raise SystemExit(f"Doom did not exercise {key.replace('_', ' ')}")

scored = frames[1:]
cycles = sum(int(frame["cycles"]) for frame in scored)
retired = sum(int(frame["retired"]) for frame in scored)
print("PASS: All four Doom framebuffer hashes match the native replay")
print(f"{cycles / len(scored):,.0f} cycles/frame, {cycles / retired:.3f} CPI, "
      f"{25_000_000 * len(scored) / cycles:.2f} simulated FPS at 25 MHz")
