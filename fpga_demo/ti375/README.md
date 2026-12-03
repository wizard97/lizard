# Lizard on the Efinix Ti375

This single-clock core-and-cache timing harness targets the Ti375C529
development kit and C4 timing model. Its backing-memory ports terminate
at registered stimulus and monitor interfaces. The programming image
contains this harness.

The generator selects a six-entry integer issue queue, a three-entry memory
issue queue, a 16-entry ROB, 45 physical registers, and four speculation
checkpoints. The predictor has a 256-entry fast BTB, 256 gshare direction
counters, two history bits, 32 history captures, and a 256-entry late
indirect target table. Fetch precomputes direct branch targets. The
four-entry RAS predicts in the first cycle and stores its recovery
snapshots in block RAM. The core uses oldest-ready writeback, buffered
load result forwarding, and store-address priority. Its store queue can
also assemble a load's value from older stores before they commit when
the stores cover all requested bytes and their data is ready.
The wrapper uses a 32 KiB four-way I-cache with 64-byte lines and a
32 KiB banked write-back D-cache with 16-byte lines. The I-cache reads
all four ways in parallel and returns an instruction on a hit one cycle
after accepting the request. Each refill transfers one 64-bit word at
a time. The four-way I-cache RTL is shared with the i9 build.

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
The associative I-cache test covers conflict misses, replacement,
consecutive hits, and invalidation including epoch wrap.
Use `ICACHE_INDEX=10 ICACHE_WAYS=1` in a separate build directory for
the previous 16 KiB direct-mapped cache.


## Experimental 64-byte line transfers

```bash
make -C fpga_demo/ti375 LINE_TRANSFERS=1 SEED=23 BUILD=build-line64 bitstream sim
```

This option uses 64-byte lines in both 32 KiB caches and places the line
adapters inside the timing harness. Each adapter sends a single aligned
read command and accepts eight 64-bit replies. A write streams eight
64-bit words and waits for one backing completion. The harness exposes
the resulting protocol through its registered stimulus and monitor.
DDR timing in benchmark replay is supplied by the simulated controller.

Seed 23 routed at 161.11 MHz with +0.032 ns setup and +0.012 ns hold
slack at the 160.28 MHz constraint. It used 83,229 XLRs, 76 BRAMs, and
16 DSPs. The 160 MHz replay reached 95.42 projected Doom FPS and
improved the 28-workload throughput geomean by 4.01%.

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

## Default measurements

Seed 7 reached **161.34 MHz** routed Fmax with **+0.041 ns setup** and
**+0.035 ns hold** slack at a 6.239 ns clock constraint. The design uses
**84,223 XLRs (23.21%)**, **78 BRAMs (2.90%)**, and **16 DSPs (1.19%)**.
With store queue forwarding disabled, the previous release reached
161.39 MHz at seed 13 and used 79,964 XLRs.

The replay uses nominal DDR4 timing with serialized 8-byte transfers.
At 160 MHz, store queue forwarding improves geometric-mean throughput
by **0.48%** across 28 workloads. LZ4 drops from **31,519,161 to
29,415,213 cycles** and reaches **0.578 IPC**. The three scored Doom
frames take **5,633,581 cycles** for **0.640 IPC** and **85.20 projected
FPS**. The 500-iteration RV64 Dhrystone replay takes **175,803 cycles**
for **0.890 IPC** and **1.619 DMIPS/MHz**.
The Ti375 timing harness exposes the memory interfaces and omits the
game peripherals.

Before registered memory issue credit, the optional 48-register
configuration with a 512-entry direction table, 128 history captures,
and eight RAS entries measured 0.642 Doom IPC and 0.853 Dhrystone IPC on
the same model. Generate that sizing in a separate directory.

```bash
make -C fpga_demo/ti375 rtl BUILD=build-tuned \
    CPU_ARGS='--pregs 48 --direction-bits 9 --history-capture-bits 7 --ras-depth 8 --ras-snapshot-bits 8'
```
