# Playable Lizard on the Colorlight i9

The LFE5U-45F-6BG381C design targets the i9 v7.2 and Muse Lab HDMI carrier.
The full board top includes the core, both caches, SDRAM, SPI flash boot,
button inputs, palette, framebuffer DMA, and DVI-over-HDMI output.
The pin assignments and flash layout are in the [playable guide](playable/README.md).

## Build and simulate

Use Python 2.7 with [Cornell PyMTL at `4a96738`](https://github.com/cornell-brg/pymtl/tree/4a96738724b007cbd684753aed0ac3de5b5dbebb)
and its Python dependencies on `PYTHONPATH`. Put Yosys, nextpnr-ecp5,
Project Trellis, Verilator 5, and a bare-metal RISC-V GCC on `PATH`.
The measured toolchain used Yosys `0aea618d4`, nextpnr `b4faf934`,
and RV64 GCC 14.2.
Set `DOOM_SRC` to PureDOOM checkout
`355cfbd16fac119718879239336ee2ea408886bd` and `WAD` to the shareware
`doom1.wad` accepted by the image builder.

```bash
make -C fpga_demo/ecp5 rtl
make -C fpga_demo/ecp5 bitstream
make -C fpga_demo/ecp5 sim DOOM_SRC="$DOOM_SRC" WAD="$WAD"
make -C fpga_demo/ecp5 flash DOOM_SRC="$DOOM_SRC" WAD="$WAD"
make -C fpga_demo/ecp5 sim-bus
```

The full pin-level simulation checks flash boot, SDRAM, forward-button
movement, framebuffer publication, and video. You can also supply a
prebuilt image with `make -C fpga_demo/ecp5 sim FLASH=/path/to/sim_flash.bin`.
For an RV64 Dhrystone flash image with firmware result markers, use
`make -C fpga_demo/ecp5 sim-dhrystone DHRYSTONE_FLASH=/path/to/sim_flash.bin`.
The board image combines the configuration bitstream, guest, and WAD
in `fpga_demo/ecp5/build/flash.bin`. The route report is
`fpga_demo/ecp5/build/timing.json`. To package a previously routed board
configuration, pass its absolute `.bit` path as `BITSTREAM` to `make flash`.

For a sweep, give each configuration its own `BUILD` directory and set
`CLOCK`, `CPU_ARGS`, `ICACHE_INDEX`, `DCACHE_INDEX`, and `SEED` as needed.
The in-spec clock choices are 30, 31.5, 32.5, 33.75, 34.375, and 35 MHz.
The timer, SDRAM startup and refresh counters, and pin-level simulation
use the selected clock. The legacy 33 MHz PLL divides the reference to
5 MHz at its phase detector, below the
[ECP5 specification](https://www.latticesemi.com/api/document/download?id=50461).
Cache capacity in bytes is `16 << INDEX`. `ICACHE_WAYS=4` selects the shared
four-way I-cache, and `ICACHE_LINE_BITS` selects the log₂ of its line size
in bytes. At 32.5 MHz use `ICACHE_WAYS=1` for the earlier direct-mapped
I-cache. `CACHE=split` builds the banked
D-cache shared with Ti375, with independent core-side load and store
ports. `CACHE=classic REQUEST_BYPASS=1` lets the older D-cache accept an
incoming request directly when the request FIFO is empty. The
[legacy guide](legacy.md) records earlier scratchpad and arithmetic experiments.


## Experimental 64-byte line transfers

```bash
make -C fpga_demo/ecp5 LINE_TRANSFERS=1 BUILD=build-line64 bitstream
make -C fpga_demo/ecp5 LINE_TRANSFERS=1 BUILD=build-line64 sim FLASH=/path/to/sim_flash.bin
```

This option selects 64-byte lines in the four-way I-cache and the classic
D-cache. The caches issue one line command to the board bus for an SDRAM
refill. The bus services the line in four 16-byte chunks through its L2
and the SDRAM controller's native four-beat reads. Dirty writebacks stream
eight words and acknowledge completion after the final SDRAM write.
Boot, flash reads, MMIO, and framebuffer DMA use the existing board paths.

Seed 11 routed at 33.38 MHz with +0.811 ns CPU setup slack at 32.5 MHz.
The build used 35,082 logic cells, 11,318 flip-flops, 92 BRAMs, and 16
DSPs. The seven-frame board replay reached 13.64 FPS at 32.5 MHz. The
16-byte default reached 18.99 FPS at the same clock.

## Board measurements

The default full-board replay reached **18.99 FPS at 32.5 MHz**. The
core uses six integer and four memory issue entries, an eight-entry ROB,
and 40 physical registers. The predictor uses a 64-entry raw-PC fast BTB,
256 late gshare counters with two history bits, 32 history captures, a
256-entry late indirect target table, and a four-entry RAS with 16
synchronous recovery snapshots. The board enables early LSU wakeup and
keeps the classic D-cache's empty request FIFO bypass. The 16 KiB I-cache
uses the same four-way RTL as the Ti375 with 16-byte lines. The D-cache is
16 KiB.

Seed 11 closed every clock constraint with **36.07 MHz** routed CPU
Fmax and **+3.045 ns** CPU setup slack, using **33,841 logic cells
(77.2%)**, **96 of 108 BRAMs**, and **16 DSPs**. At the same PLL clock,
the same core with the direct-mapped I-cache reached **18.35 FPS** and
**34.21 MHz** Fmax, using 36,244 logic cells and 93 BRAMs. The
28-workload throughput geomean improved by **3.86%**.
The RV64 Dhrystone replay reached **0.704 IPC** and **1.279 DMIPS/MHz**.
The 31.5 MHz release measured **17.67 FPS**.

For a store queue forwarding trial, append `--store-load-forwarding`
to `CPU_ARGS` for the 32.5 MHz profile. It improved LZ4 throughput
by **1.46%** and the 28-workload geomean by **0.11%**, with Doom at
**18.99 FPS** in both builds. The option raises mapped logic use to
36,502 cells, so the playable default keeps it disabled.

```bash
make -C fpga_demo/ecp5 bitstream sim flash BUILD=build-fast CLOCK=32.5 JOBS=2 SEED=11 \
    DOOM_SRC="$DOOM_SRC" WAD="$WAD"
```

The archived reference uses `CLOCK=35 CACHE=classic REQUEST_BYPASS=0
ICACHE_INDEX=10 DCACHE_INDEX=10 CPU_ARGS='--profile 35'`. This gives a
six-entry integer issue queue, a three-entry memory issue queue, an
eight-entry ROB, 40 physical registers, a 128-entry BTB, and 16 KiB each
of I-cache and D-cache. It reached **16.77 FPS** with the rebuilt guest.
The archived reference passed 35 MHz with 35.07 MHz Fmax and +0.053 ns
of setup slack. The updated PLL keeps the system and SDRAM clock at
35 MHz and raises the phase detector from 5 to 25 MHz. The corrected
reference bitstream uses the archived placement and clock and data
routing. Its configuration differs at the system PLL only. A fresh
three-thread seed-11 reroute of the original reference reached 33.72 MHz.
With registered memory issue credit, the same seed and thread count
reached 33.74 MHz. The best of the new reference routes reached 34.77 MHz
at seed 7, short of its 35 MHz constraint.
The [reference comparison](playable/compare-35.md) records that route
and guest.

Each performance run measures six intervals between framebuffer flips
after the first frame. The SDRAM pin model, SPI boot, video, controls,
and frame DMA are active.

The following sweep predates registered memory issue credit.

| Core and D-cache | Sim clock | I/D cache | Simulated Doom FPS | Routed CPU Fmax |
| --- | ---: | ---: | ---: | ---: |
| 35 MHz reference | 35 MHz | 16/16 KiB | 16.77 | 35.07 MHz reference, 33.72 MHz reroute |
| Store priority and classic request bypass | 35 MHz | 16/16 KiB | 17.57 | 34.00 MHz |
| Store priority, ALU wakeup, buffered load forwarding, oldest-ready writeback, classic cache | 35 MHz | 16/16 KiB | 18.55 | 32.57 MHz |
| Same core with classic request bypass | 35 MHz | 16/16 KiB | 19.63 | 33.34 MHz |
| Same core with the banked split cache | 35 MHz | 16/8 KiB | 18.75 | 31.64 MHz |
| Same core with classic request bypass | 33 MHz | 16/16 KiB | 18.51 | 32.49 MHz |
| Same core with the banked split cache | 33 MHz | 16/16 KiB | 18.03 | 31.83 MHz |
| Same core with classic request bypass | 32.5 MHz | 16/16 KiB | 18.23 | 32.20 MHz |
| Same core with classic request bypass | 31.5 MHz | 16/16 KiB | 17.67 | 33.37 MHz |
| Same core with the banked split cache | 31.5 MHz | 16/8 KiB | 16.87 | 26.36 MHz |
| Five integer and two memory issue slots, 38 physical registers, fixed writeback, classic request bypass | 35 MHz | 16/16 KiB | 18.41 | 31.51 MHz |

The newer core enables `--prioritize-store-addresses --alu-issue-time-wakeup
--buffered-load-forwarding --writeback oldest` on top of `--profile 35`.
Use the Fmax column to confirm that a routed build meets its selected
clock. Physical board testing is pending.
