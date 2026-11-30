# Lizard on the Colorlight i9

Use the [native PyMTL build](playable/native.md) to generate and route the
33 MHz playable design. The earlier generated-RTL experiments below are
archived on the `fpga_i9_performance` branch.

The [playable prototype](playable/README.md) connects SDRAM, SPI flash,
buttons and DVI video over HDMI on the i9 v7.2 with the Muse Lab carrier.

The [30 MHz PLL profile](short_m/README.md) targets the Colorlight i9 v7.2
(LFE5U-45F-6BG381C). It uses a one-stage multiplier, a radix-16 divider,
six regular issue entries, and an 8 KiB D-cache. The two-stage variant
is available for comparison.

The direct-clock profile described below uses the board's 25 MHz
oscillator, a 16-entry reorder buffer, 48 physical registers, eight
regular issue entries, and four memory issue entries.

- The 64-entry direct-mapped BTB uses a PC XOR hash and tags in LUT RAM.
  It reads the predicted target in the fetch cycle. Taken branches
  install targets and not-taken branches clear matching entries. The
  BTB represents aligned addresses within the 8 MiB instruction
  window and falls back to normal fetch behavior outside that window.
- Fetch saves a redirect while an older response is outstanding, then
  discards the stale response and requests the saved target.
- The 16 KiB direct-mapped I-cache refills 16-byte lines in two beats.
  The 4 KiB write-back D-cache can service independent hits while its
  miss engine refills or writes back a line. Back-to-back hits to the
  same word can forward a store value to a load.
- Two tagged load slots permit hit-under-miss. A squashed load holds
  its tag until its response drains. Committed stores can send their
  next request on the edge that consumes the previous acknowledgment.
- A fence at the head of the ROB waits for dirty-line writebacks.
  `FENCE.I` also invalidates the I-cache and BTB.
- The issue queues select the oldest ready instruction with one-hot
  masks and a balanced OR tree. The physical register file uses LUT RAM,
  a resettable validity mask, and explicit same-cycle forwarding.

`lizard_cached.sv` wraps the generated processor and exposes its two
backing-memory ports. `lizard_i9_cached.sv` connects those ports to a
4 KiB on-chip scratchpad and drives the user LED when the smoke program
reports success. The Doom replay exercises the same cached processor
with 8 MiB of simulated RAM and a read-only WAD region. Its reported
FPS assumes a modeled shared memory interface and a 25 MHz clock.
The cached demo requires naturally aligned data accesses.

## Build and verify

Use Python 2.7 for translation, Python 3 for the RTL preparation steps,
and [Cornell PyMTL at `4a96738`](https://github.com/cornell-brg/pymtl/tree/4a96738724b007cbd684753aed0ac3de5b5dbebb).
Install PyMTL with its Python 2 dependencies or put the checkout on
`PYTHONPATH`. Use Verilator 5 with a host C++ compiler for simulation,
plus Yosys, nextpnr-ecp5, and Project Trellis for the board build.

From the Lizard checkout, generate the compact core and apply the
FPGA-specific SystemVerilog adaptations. The translator pins module
names that legacy PyMTL bases on Python function addresses.

```sh
cd fpga_demo/ecp5
mkdir -p build
cd build
PYTHONHASHSEED=0 PYTHONPATH="$(cd ../../.. && pwd)${PYTHONPATH:+:$PYTHONPATH}" \
    python2 ../gen_rtl.py --issue 8 --mem-issue 4 --rob 16 --pregs 48
cd ..
python3 -E prepare_rtl.py build/proc.sv build/core-cache-board.sv
python3 -E nb_core.py build/core-cache-board.sv build/core2-ff.sv --load-slots 2
python3 -E distributed_preg.py build/core2-ff.sv build/core2.sv
python3 -E attach_btb.py build/core2.sv build/frontend.sv
```

Simulate the board top, map the design to ECP5 cells, then route and
pack the resulting configuration. The 27.5 MHz routing constraint
checks timing margin for the board's 25 MHz oscillator.

```sh
rtl="build/frontend.sv lizard_icache.sv lizard_dcache.sv lizard_btb.sv lizard_cached.sv lizard_i9_cached.sv"
env -u PYTHONPATH -u PYTHONHOME verilator --binary --timing -Wno-fatal -j 4 \
    --top-module board_smoke_tb --Mdir build/board-obj $rtl board_smoke_tb.sv
build/board-obj/Vboard_smoke_tb
yosys -p "read_verilog -sv $rtl; chparam -set BTB_INDEX_BITS 6 -set ICACHE_INDEX_BITS 10 lizard_i9_cached; synth_ecp5 -top lizard_i9_cached -json build/mapped.json"
sed 's/25 MHz/27.5 MHz/' board.lpf > build/board-timing.lpf
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 27.5 --seed 3 --threads 2 \
    --parallel-refine --placer-heap-timingweight 20 --router router2 \
    --lpf build/board-timing.lpf --json build/mapped.json --write build/candidate.json \
    --textcfg build/routed.config --report build/timing.json
```

Parallel placement can produce different timing across runs with the
same seed. If the first route completes below 27.5 MHz, run
timing-driven routing with the saved placement.

```sh
python3 -E reuse_placement.py build/candidate.json build/placed.json
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 27.5 --threads 1 \
    --no-pack --no-place --router router2 --tmg-ripup --json build/placed.json \
    --textcfg build/routed.config --report build/timing.json
```

Pack the bitstream once nextpnr reports that timing passed.

```sh
ecppack --compress build/routed.config build/lizard_i9_frontend_smoke.bit
```

`./route.sh` runs those steps and saves logs under
`build/b64-i16/route/`. Its optional arguments are the BTB and I-cache
index widths. BTB widths 5 through 7 give 32 through 128 entries.
I-cache widths 8 through 11 give 4 through 32 KiB. Use `SEED` to
override the routing seed.

The best seed-3 route reached 28.51 MHz with Yosys 0.71+140 and
nextpnr-ecp5 0.11.1-132. Timing-driven rip-up brought a separate seed-3
placement from 27.39 MHz to 27.61 MHz. The design used 28,957 of
43,848 combinational cells and 16 of 108 block RAMs. The LED result
was checked in simulation.

## Cached-core regression

The benchmark uses bare-metal RV64 GCC 14.2 and the pinned PureDOOM
checkout for the guest source and shareware WAD. Run it from
`fpga_demo/ecp5`.

```sh
git clone https://github.com/Daivuk/PureDOOM.git build/PureDOOM
git -C build/PureDOOM checkout 355cfbd16fac119718879239336ee2ea408886bd
./benchmark.sh build/PureDOOM
```

The run checks BTB collisions and invalidation, delayed branch
redirects, subword loads and stores, dirty evictions, self-modifying
code with `FENCE.I`, and framebuffer writeback after `FENCE`. The Doom
replay verifies all four frame hashes against a native build of the
same guest and scores the three frames after warm-up. It also checks
that both load slots are live and that cache hits complete during
refills and dirty writebacks.

The default run averaged 2,141,373 cycles per scored frame and
1.782 CPI, or 11.67 simulated FPS at 25 MHz.
