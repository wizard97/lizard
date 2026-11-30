#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

variant=${1:-m1d16}
case "$variant" in
    m1d16) stages=1; measured_seed=5; measured_target=30.25; measured_route=timing ;;
    m2d16) stages=2; measured_seed=7; measured_target=30; measured_route=weighted-alt ;;
    *) echo "Choose m1d16 or m2d16" >&2; exit 2 ;;
esac
seed=${SEED:-$measured_seed}
target=${TARGET_MHZ:-$measured_target}
route=${ROUTE_STYLE:-$measured_route}
threads=${THREADS:-2}
design="build/m-fast/$variant"
out="$design/rebuild-seed$seed-$route-$target"
mkdir -p "$out"
./prepare_core.sh
cp lizard_dcache.sv "$design/"
python3 -E prepare_short_m.py build/frontend.sv "$design/frontend.sv" --multiply-stages "$stages"
rtl=("$design/frontend.sv" lizard_icache.sv "$design/lizard_dcache.sv" lizard_btb.sv lizard_cached.sv)
env -u PYTHONPATH -u PYTHONHOME verilator --binary --timing -Wno-fatal -Wno-USEBEFOREDECL \
    -j "${JOBS:-4}" --top-module board_smoke_tb --Mdir "$PWD/$out/board-obj" \
    -GBTB_INDEX_BITS=6 -GICACHE_INDEX_BITS=10 "-GDATA_PIPE=2'd1" -GDCACHE_INDEX_BITS=9 -GUSE_PLL_30=1 \
    "${rtl[@]}" i9_pll_30_model.sv lizard_i9_cached.sv board_smoke_tb.sv >"$out/board-build.log" 2>&1
"$out/board-obj/Vboard_smoke_tb" | tee "$out/board-smoke.log"

yosys -Q -p "
    read_verilog -sv ${rtl[*]} i9_pll_30.v lizard_i9_cached.sv
    chparam -set BTB_INDEX_BITS 6 -set ICACHE_INDEX_BITS 10 -set DATA_PIPE 1 -set DCACHE_INDEX_BITS 9 -set USE_PLL_30 1 lizard_i9_cached
    synth_ecp5 -top lizard_i9_cached -json $out/mapped.json
" >"$out/synth.log" 2>&1

options=()
case "$route" in
    default) ;;
    weighted) options+=(--placer-heap-timingweight 30) ;;
    weighted-alt) options+=(--placer-heap-timingweight 30 --router2-alt-weights) ;;
    timing) options+=(--placer-heap-timingweight 30 --tmg-ripup) ;;
    *) echo "Choose default, weighted, weighted-alt, or timing" >&2; exit 2 ;;
esac
if [[ "$target" != 30 ]]; then
    python3 -E - "$out" "$target" <<'PY'
import json
from pathlib import Path
import sys

folder, target = Path(sys.argv[1]), float(sys.argv[2])
design = json.loads((folder / "mapped.json").read_text())["modules"]["lizard_i9_cached"]
pll, = (cell for cell in design["cells"].values() if cell["type"] == "EHXPLLL")
output = pll["connections"]["CLKOS"]
clock = next(name for name, net in design["netnames"].items() if net["bits"] == output)
(folder / "clock.py").write_text(f"ctx.addClock({clock!r}, {target})\n")
PY
    options+=(--pre-pack "$out/clock.py")
fi

env -u PYTHONPATH -u PYTHONHOME nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 30 \
    --seed "$seed" --threads "$threads" --parallel-refine --router router2 "${options[@]}" \
    --lpf board.lpf --json "$out/mapped.json" --timing-allow-fail \
    --textcfg "$out/routed.config" --report "$out/timing.json" --log "$out/pnr.log" >"$out/pnr-console.log" 2>&1

python3 -E - "$out/timing.json" <<'PY'
import json
from pathlib import Path
import sys

domains = json.loads(Path(sys.argv[1]).read_text())["fmax"]
timing, = domains.values()
fmax = timing["achieved"]
print(f"Core Fmax {fmax:.3f} MHz, slack at 30 MHz {1000/30-1000/fmax:+.3f} ns")
if fmax < 30:
    sys.exit("The routed design misses 30 MHz.")
PY
ecppack --compress "$out/routed.config" "$out/i9-30mhz-led-smoke.bit"
