#!/usr/bin/env python3
"""Keep a packed nextpnr design's BEL assignments and release its routing."""

import json
import sys
from pathlib import Path

source, destination = map(Path, sys.argv[1:])
design = json.loads(source.read_text())
top = design["modules"]["top"]

# Clear the route-stage flag and its mode-specific settings. Keep the
# placement, clock constraints, and each LUT's pin assignments.
top["settings"] = {
    name: value for name, value in top["settings"].items()
    if name != "route" and not name.startswith("router2/")
}
for net in top["netnames"].values():
    net.get("attributes", {}).pop("ROUTING", None)
destination.write_text(json.dumps(design, separators=(",", ":")))
