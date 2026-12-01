# Lizard on the Efinix Ti375

This single-clock core-and-cache timing harness targets the Ti375C529
development kit and C4 timing model. Its backing-memory ports terminate
at registered stimulus and monitor interfaces. The programming image
contains this harness.

The generator selects a six-entry integer issue queue, a three-entry memory
issue queue, a 16-entry ROB, 45 physical registers, four speculation
checkpoints, a 512-entry BTB, 256 direction counters, two history bits,
32 history captures, and a four-entry RAS. It enables oldest-ready
writeback, buffered load forwarding, and store-address priority.
The wrapper uses a 16 KiB I-cache and a 32 KiB banked write-back D-cache
with 16-byte lines. The 16 KiB I-cache reads validity in parallel banks
and selects the bank with the registered lookup address. The tag, data,
and validity checks still complete in the original lookup cycle.

## Build and simulate

Use Python 2.7 and Cornell PyMTL at
`4a96738724b007cbd684753aed0ac3de5b5dbebb`, with PyMTL and its dependencies
on `PYTHONPATH`. Use Efinity 2026.2.305 and Verilator 5. Set
`EFINITY_INSTALL` to the Efinity installation root.

```bash
source "$EFINITY_INSTALL/bin/setup.sh"
make -C fpga_demo/ti375 rtl
make -C fpga_demo/ti375 bitstream
make -C fpga_demo/ti375 sim
make -C fpga_demo/ti375 sim-bram
```

The programming image is
`fpga_demo/ti375/build/efinity/outflow/lizard_ti375_timing.hex`.
The setup, hold, and utilization reports are in the same directory.
The smoke simulation runs the generated core, both caches, and a
backing-memory model through a store, dependent load, and fence.
The directed cache test also checks forwarding, same-bank overlap,
alignment faults, and reply backpressure.

## Experimental 32 KiB Doom configuration

`PROFILE=doom32` selects 32 KiB each of I-cache and D-cache, 16 integer
and nine memory issue entries, a 64-entry ROB, 96 physical registers,
eight branch checkpoints, 32 store entries, eight store credits, and
four outstanding loads. It uses a 1,024-entry BTB, 1,024 direction
counters, two history bits, 256 history captures, and an eight-entry
RAS. The core issues one instruction per cycle.

```bash
make -C fpga_demo/ti375 rtl bitstream sim sim-bram PROFILE=doom32 BUILD=build-doom32
```

The 32 KiB I-cache reads line validity in 32 parallel banks and uses
the registered lookup address to select the result. At seed 7, the
banked build routed at **113.19 MHz**, compared with **89.96 MHz** for
the same build with an unbanked valid-bit lookup. It uses **274,041 XLRs
(75.52%)**, **70 BRAMs (2.60%)**, and **16 DSPs (1.19%)**. The critical
path runs from the fetch PC through the BTB and next-PC selection to
an I-cache bank's validity register.

At the 150 MHz target, the build has **−2.168 ns setup** and **+0.022 ns
hold** slack. A final programming image requires setup and hold to
pass. `PERIOD_NS` and `SEED` control the constraint and placement seed.
Use a separate build directory for each timing attempt.

| Backing memory model | Doom cycles, 3 frames | Doom IPC | Projected FPS at 150 MHz | RV64 Dhrystone IPC |
| --- | ---: | ---: | ---: | ---: |
| Nominal DDR4 | 5,180,083 | 0.696 | 86.87 | 0.884 |
| One-cycle 8-byte transfers | 4,081,092 | 0.883 | 110.26 | 0.895 |

Both replays use the real predictor, both RTL caches, the D-cache hit
reply bypass, and the LSU's registered load completion. The one-cycle
model changes the service latency of accepted backing-memory transfers.
Retirement traces and Doom frame hashes match the reference. The
banked and unbanked versions have identical replay cycles with both
memory models. With DDR4 modeled at 113 MHz, Doom projects **68.49 FPS**.

## Baseline measurements

At seed 7 the routed core reached **152.07 MHz** with **+0.091 ns setup**
and **+0.035 ns hold** slack at 150 MHz. It used **98,572 XLRs (27.16%)**,
**50 BRAMs (1.86%)**, and **16 DSPs (1.19%)**. The previous build with
same-cycle memory issue credit and an unbanked I-cache valid lookup
routed at **151.08 MHz**.

The RTL I-cache and D-cache shared a nominal DDR4 timing model with
serialized 8-byte refill transactions. Three scored Doom frames took
**5,627,937 cycles**, for **0.641 IPC** and **79.96 projected FPS** at
150 MHz. The 500-iteration RV64 Dhrystone replay took **174,938 cycles**,
for **0.895 IPC** and **1.627 DMIPS/MHz**. The previous build measured
**79.97 projected FPS** and **1.552 DMIPS/MHz**. The Ti375 timing harness
exposes the memory interfaces and has no game peripherals.

Before registered memory issue credit, the optional 48-register
configuration with a 512-entry direction table, 128 history captures,
and eight RAS entries measured 0.642 Doom IPC and 0.853 Dhrystone IPC on
the same model. Generate that sizing in a separate directory.

```bash
make -C fpga_demo/ti375 rtl BUILD=build-tuned \
    CPU_ARGS='--pregs 48 --direction-bits 9 --history-capture-bits 7 --ras-depth 8 --ras-snapshot-bits 8'
```
