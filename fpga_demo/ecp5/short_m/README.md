# 30 MHz RV64M profile for the Colorlight i9

The board's 25 MHz oscillator feeds an ECP5 PLL configured for a 30 MHz
core clock. The board top synchronizes PLL lock and then releases the
core from startup reset. The LED smoke program uses the on-chip
scratchpad.

This profile uses a 64-entry BTB, 16 KiB I-cache, 8 KiB write-back
D-cache, six regular issue entries, four memory issue entries, a
16-entry ROB, and two outstanding load tags. A two-entry request
buffer decouples the core from the D-cache, and a fence waits for
buffered requests before the cache starts its writeback scan. The
issue queue and store checkpoint logic track branch kills and
branch-ID reuse.

The one-stage and two-stage multipliers both accept one operation per
cycle when writeback has room. The radix-16 divider produces four
quotient bits per iteration and skips leading zero groups. General
division takes up to 16 iterations and 20 cycles including setup and
sign correction. Divide-by-zero is ready on acceptance. A dividend
magnitude at or below the divisor magnitude takes three cycles, and
the power-of-two shortcut takes four.

| Arithmetic | Doom cycles/frame | CPI | Projected FPS at 30 MHz |
| --- | ---: | ---: | ---: |
| Four-stage multiplier, original divider | 2,044,687 | 1.702 | 14.67 |
| Two-stage multiplier, radix-16 divider | 2,030,271 | 1.690 | 14.78 |
| One-stage multiplier, radix-16 divider | 2,026,930 | 1.687 | 14.80 |

The three scored frames use the same modeled memory service and guest
binary in all variants. The native replay supplies the four reference
frame hashes, including warm-up. The one-stage multiplier and
radix-16 divider cut cycles with division at the head of the ROB from
65,336 to 17,154.

The control, one-stage, and two-stage designs use 31,102, 34,525, and
34,748 combinational cells, respectively. Each uses 16 DSPs and 17
block RAMs.

## Build and test

Run these commands from `fpga_demo/ecp5` with the PyMTL, Verilator, RISC-V
GCC, Yosys, nextpnr-ecp5, and Project Trellis tools on PATH as described
in the [demo README](../README.md). The verified build used Verilator
5.055, Yosys 0.71+140, and nextpnr-ecp5 0.11.1-132. GNU patch applies
the profile to the translated compact core. `m1d16` selects the one-stage multiplier,
`m2d16` selects the two-stage multiplier, and the benchmark's
`control` uses the original arithmetic in the same six-entry profile.

```sh
./build-board.sh m1d16
./build-board.sh m2d16
./benchmark.sh /path/to/PureDOOM control m1d16 m2d16
```

The benchmark runs the standalone arithmetic checks, 1,248
self-checking RV64M vectors per full-core variant, branch squash and
cache smoke tests, and the Doom replay. It uses the pinned PureDOOM
checkout from the demo README.

### Individual FPGA commands

Generate `build/frontend.sv` using the PyMTL translation and adaptation
commands in the [demo README](../README.md). Apply the one-stage
profile, simulate the PLL and LED startup, and synthesize the board
with the hardware PLL.

```sh
design=build/m-fast/m1d16
out="$design/manual"
mkdir -p "$out"
cp lizard_dcache.sv "$design/"
python3 -E prepare_short_m.py build/frontend.sv "$design/frontend.sv" --multiply-stages 1
rtl=("$design/frontend.sv" lizard_icache.sv "$design/lizard_dcache.sv" lizard_btb.sv lizard_cached.sv)

env -u PYTHONPATH -u PYTHONHOME verilator --binary --timing -Wno-fatal -Wno-USEBEFOREDECL \
    -j 4 --top-module board_smoke_tb --Mdir "$PWD/$out/board-obj" \
    -GBTB_INDEX_BITS=6 -GICACHE_INDEX_BITS=10 "-GDATA_PIPE=2'd1" \
    -GDCACHE_INDEX_BITS=9 -GUSE_PLL_30=1 \
    "${rtl[@]}" i9_pll_30_model.sv lizard_i9_cached.sv board_smoke_tb.sv
"$out/board-obj/Vboard_smoke_tb"

yosys -Q -p "
    read_verilog -sv ${rtl[*]} i9_pll_30.v lizard_i9_cached.sv
    chparam -set BTB_INDEX_BITS 6 -set ICACHE_INDEX_BITS 10 -set DATA_PIPE 1 -set DCACHE_INDEX_BITS 9 -set USE_PLL_30 1 lizard_i9_cached
    synth_ecp5 -top lizard_i9_cached -json $out/mapped.json
"
```

Constrain the PLL output at 30.25 MHz to guide placement. This
constraint gives the tools a tighter target while the PLL itself
still runs the core at 30 MHz.

```sh
python3 -E - "$out" <<'PY'
import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
top = json.loads((out / 'mapped.json').read_text())['modules']['lizard_i9_cached']
pll, = (cell for cell in top['cells'].values() if cell['type'] == 'EHXPLLL')
clock = next(name for name, net in top['netnames'].items()
             if net['bits'] == pll['connections']['CLKOS'])
(out / 'clock.py').write_text(f'ctx.addClock({clock!r}, 30.25)\n')
PY
env -u PYTHONPATH -u PYTHONHOME nextpnr-ecp5 --45k --package CABGA381 --speed 6 \
    --freq 30 --seed 5 --threads 2 --parallel-refine --router router2 \
    --placer-heap-timingweight 30 --tmg-ripup --pre-pack "$out/clock.py" \
    --lpf board.lpf --json "$out/mapped.json" --timing-allow-fail \
    --textcfg "$out/routed.config" --report "$out/timing.json" --log "$out/pnr.log"
python3 -E - "$out/timing.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as report:
    clock, = json.load(report)['fmax'].values()
print(f"Core Fmax: {clock['achieved']:.3f} MHz")
raise SystemExit(clock['achieved'] < 30)
PY
ecppack --compress "$out/routed.config" "$out/i9-30mhz-led-smoke.bit"
```

Pack only after the timing check reports at least 30 MHz. Parallel
placement can vary across runs. The archived seed-5 one-stage route
reached 30.15 MHz with 0.16 ns of setup slack at 30 MHz. The archived
two-stage route reached 29.26 MHz with seed 7, placement weight 30,
and the router's alternate weights. The build script reports each
route's Fmax and retains its timing report.
