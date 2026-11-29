#!/usr/bin/env python3
"""Build the six-entry i9 profile from the translated compact core."""

import argparse
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

MODULE = re.compile(r"^module (\w+).*?^endmodule[^\n]*", re.M | re.S)


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected generated RTL around {old!r}")
    return text.replace(old, new, 1)


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("source", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--multiply-stages", type=int, choices=(1, 2, 4), default=1)
args = parser.parse_args()

directory = Path(__file__).resolve().parent
profile = directory / "short_m"
source = args.source.read_text()

# Keep the generated module interfaces and swap in the selected queue
# depths and store checkpoint engine.
wrapper_text = (profile / "wrappers.sv").read_text()
for name in MODULE.findall(wrapper_text):
    original, = (m[0] for m in MODULE.finditer(source) if m[1] == name)
    replacement, = (m[0] for m in MODULE.finditer(wrapper_text) if m[1] == name)
    source = replace_once(source, original, replacement)

with TemporaryDirectory() as temporary:
    original = Path(temporary) / "frontend.sv"
    original.write_text(source)
    result = subprocess.run(
        ["patch", "--batch", "--forward", "--fuzz=0", "--output=-",
         "-i", str(profile / "base.patch"), str(original)],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise SystemExit(result.stderr or "The short arithmetic overlay does not match the generated core")
    source = result.stdout
source += (profile / "queue_and_checkpoints.sv").read_text()

if args.multiply_stages != 4:
    source = replace_once(
        source, "PipelineWrapper_0x65963fdc5e433f04 mult",
        f"lizard_short_multiply #(.STAGES({args.multiply_stages})) mult",
    )
    source = replace_once(
        source, "NonRestoringDivider_0x4b70aaedae61d302 divider",
        "lizard_radix16_divider divider",
    )
    source += "\n" + (directory / "lizard_fast_m.sv").read_text()

args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(source)
