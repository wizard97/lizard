#!/usr/bin/env python3
"""Make -nosound skip effect loading and playback in the pinned port."""
import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path)
parser.add_argument("destination", type=Path)
args = parser.parse_args()

source = args.source.read_text()
for function in (
    "void I_InitSound()",
    "void S_StartSoundAtVolume(void* origin_p, int sfx_id, int volume)",
):
    body_start = function + "\n{\n"
    if source.count(body_start) != 1:
        raise SystemExit(f"The pinned PureDOOM function was not found: {function}")
    source = source.replace(body_start, body_start +
                            '    if (M_CheckParm("-nosound"))\n        return;\n')
args.destination.write_text(source)
