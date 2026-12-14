# FPGA builds

## Uncached timing targets

These builds connect Lizard's instruction, load, and store methods to the board's DRAM. The uncached controller schedules these requests on the physical DRAM word port, preserves load tags, and handles byte masks and alignment. The i9 uses the existing SDRAM controller. The Ti375 uses the board's hard LPDDR4 controller with an AXI word adapter. Both release core reset after clock startup and use a debug output as an LED signal. These are timing builds. The flow does not initialize DRAM or load firmware.

The i9 uses `FPGA_SMALL`, and the Ti375 uses `FPGA_LARGE`. In Python, pass `DefaultConfig(CoreProfile.FPGA_SMALL)` as the `config` argument to `Proc`. The profiles are defined in [lizard.config.general](../lizard/config/general.py). The stock core uses the settings in `ASIC_LARGE`. The standalone FPGA RTL generator also starts from `asic-large` by default. Use `--profile fpga-small` or `--profile fpga-large` to select a board profile and add individual CLI overrides for sizing sweeps. Build directories contain only generated results and are separate from source. Use a different OUT for each revision and seed.

The Ti375 profile enables store-address priority and lets a ready oldest memory entry issue ahead of younger stores. The i9 profile keeps both options off. Use `CORE_RTL_FLAGS=--no-prioritize-oldest-memory-slot` to compare Ti375 with store-address priority alone. To disable both, pass `CORE_RTL_FLAGS="--no-prioritize-store-addresses --no-prioritize-oldest-memory-slot"`. The corresponding per-core fields are `prioritize_store_addresses` and `prioritize_oldest_memory_slot`.

The Ti375 timing build enables issue-time ALU wakeup, buffered load forwarding, and oldest-ready writeback. The i9 timing build uses fixed-priority writeback with both forwarding options off. Override the writeback policy with `CORE_RTL_FLAGS=--oldest-ready-writeback` or `CORE_RTL_FLAGS=--fixed-priority-writeback`. [Buffered load forwarding](../docs/buffered-load-forwarding.md)

Use Python 2.7 and Cornell PyMTL 4a96738724b007cbd684753aed0ac3de5b5dbebb for generation, with the Python 2 dependencies, including `attrs` and `enum34`, on PYMTL_DEPS. The i9 build uses Yosys 0.71+140 (0aea618d4), nextpnr-ecp5 0.11.1-132 (b4faf934), and ecppack from the same OSS CAD Suite installation. The Ti375 build uses licensed Efinity 2026.2.305. Tool and dependency paths are supplied by the caller. The build fetches no dependencies.

    make -C fpga_demo i9 OUT=/tmp/lizard-i9 PYTHON2=/path/to/python2 \
      PYMTL_SRC=/path/to/pymtl PYMTL_DEPS=/path/to/py27-deps THREADS=2

The i9 uses an ECP5-45K in CABGA381 at speed grade 6. The board PLL clocks the core and SDRAM at 40 MHz. The default seed 11 routed at 40.56 MHz with two routing threads. Set SEED to try a different placement. Read the core clock and resource counts in i9/timing.json. The bitstream is i9/lizard_i9_dram.bit.

    source /path/to/efinity/2026.2/bin/setup.sh
    make -C fpga_demo ti375 OUT=/tmp/lizard-ti375 PYTHON2=/path/to/python2 \
      PYMTL_SRC=/path/to/pymtl PYMTL_DEPS=/path/to/py27-deps THREADS=2

Efinity's setup exports a Python 3 environment. The generator runs stock Python 2 with that environment removed. Ti375 builds use the C529 C4 timing model and the original LPDDR4 PHY and a dedicated 165 MHz AXI PLL. Default seed 37 with two routing threads reached 165.180 MHz with +0.007 ns setup and +0.012 ns hold slack at 165 MHz. Read the axi0_ACLK Fmax and timing slack in ti375/outflow/lizard_ti375_dram.timing.rpt, total usage in lizard_ti375_dram.place.rpt, and per-hierarchy usage in lizard_ti375_dram.hier_util.rpt.

## Cached SoC targets

The cached targets generate `proc.sv`, `caches.sv` and `lizard_cached.sv` in
`OUT/<target>/`. Compile all three together and instantiate `lizard_cached`.
The wrapper stops at the board memory and debug interfaces. The caller supplies
the controller, boot image, clocks and peripherals.

| Target | I-cache | D-cache | Cacheable data range |
| --- | --- | --- | --- |
| `cached-i9` | 16 KiB, 4 ways | 16 KiB, direct mapped | 0–8 MiB |
| `cached-ti375` | 32 KiB, 4 ways | 32 KiB, 2 ways | 0–8 MiB |
| `cached-ti375-wide` | 32 KiB, 4 ways | 32 KiB, 2 ways | 0–32 MiB |

Upper bounds are exclusive. Instruction fetches stay within 8 MiB.
Both Ti375 targets enable overlapping data accesses with speculative load
wakeup disabled. The processor's existing buffered load forwarding and
issue-time ALU wakeup stay enabled on both boards.

The 8 MiB Ti375 profile uses only the RAM10 byte enables for data writes.
An inactive bank always receives a zero byte mask. The 32 MiB profile
retains the bank-wide enable because it gave better routed timing for the
wider tags. Both configurations use the same PyMTL SRAM and cache logic.

```sh
make -C fpga_demo cached-i9 cached-ti375 cached-ti375-wide \
    PYMTL_SRC="$PYMTL_SRC" PYMTL_DEPS="$PYMTL_DEPS"
make -C fpga_demo check-cached PYMTL_SRC="$PYMTL_SRC" PYMTL_DEPS="$PYMTL_DEPS"
```

`check-cached` regenerates each target and runs a small RV64 program from
0x200 using Verilator 5, a bare-metal RISC-V GCC and objcopy. Set
`RISCV_PREFIX` for a different toolchain prefix. Use `RISCV_ARCH=rv64im`
with GCC 8, which predates the separate Zicsr and Zifencei extensions.
The test covers partial writes, dirty conflicts, self-modifying code with
`fence.i`, MMIO and independent stalls. The wide test also writes above
the 8 MiB boundary and checks that the low address remains intact.

### Board interface

A method call completes on the active clock edge. Offer ready independently
of call. Port 0 serves instruction refills and port 1 serves data requests.
Both use the processor's packed MemMsg layout checked by
[gen_rtl.py](common/gen_rtl.py). The debug bus exposes processor CSR I/O.

- The i9 uses 16-byte lines with one 64-bit reply per memory request.
  Committed stores have priority over loads. A two-entry FIFO bypasses
  when empty and drains before a fence starts.
- The Ti375 uses 64-byte lines with separate CPU load and store handshakes.
  An instruction request gets one beat. A primary data refill gets eight
  ordered 64-bit beats for one aligned request. Uncached accesses get one
  reply. A secondary miss and a dirty eviction each have a dedicated
  512-bit channel. Accept a line on `valid && ready`, then pulse `done`
  with the result and failure flag. Hold read data through installation.
  Preserve the full byte address on every path, including bits 24 and 23
  on the wide target.

### Predictor RAM inference

The cached profiles use the shared [SynchronousRAM](../lizard/util/rtl/sync_ram.py)
for the synchronous BTB, perceptron weights, jump targets and return-stack
snapshots. Simulation and synthesis use the same generated `proc.sv`.
There is no predictor-specific Verilog rewrite or compiler define.

The array has independent read and write addresses, a registered read and
no reset loop. When the addresses match on a write, the forwarding registers
supply the new logical word on the next cycle. Keep this bypass outside the
array. The [Titanium RAM10 write-first mode](https://www.efinixinc.com/docs/efinity-quantum-ti-primitives-ug-v2.0.pdf#page=24)
requires the same address signals on both ports.

- **i9** uses `--predictor-block-ram` to put the [Yosys block RAM attribute](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/synthesis/memory.html)
  on the fast BTB and weight arrays. Yosys otherwise chooses distributed
  RAM for these small tables.
- **Ti375** uses `--predictor-lane-bits 20 --predictor-narrow-bits 2`.
  The two-bit counters stay narrow. Other words occupy whole 20-bit lanes.
  For example, a seven-bit weight uses one lane and a 35-bit target uses
  two. Only the stored word is padded. Training, comparison and forwarding
  keep their original widths. In the full demo, Efinity inferred 26 RAM10
  blocks in 20-bit mode and one in two-bit mode for these tables.
- **Ti375 wide** also uses `--gate-predictor-forward-data`. The forwarding
  data register captures only on a write. Its hit bit updates every cycle.
  This improves routing on the wide profile but reduced timing closure
  on the 8 MiB profile.

The [Efinity synthesis guide](https://www.efinixinc.com/docs/efinity-synthesis-v4.7.pdf)
describes block selection and decomposition hints. Those hints alone
preserved the total block count but left the weights in eight-bit mode.
Check the inferred widths as well as the block count when changing the
profile. The standalone cache adapters and uncached targets keep their
default RAM layouts.

### Standalone cache adapters

[gen_cache.py](gen_cache.py) instantiates the [shared caches](../lizard/cache/README.md)
and emits the `lizard_icache` and `lizard_dcache` adapters used by the game
demos. The i9 profile uses `DirectMappedDCache` and both Ti375 profiles use
`SplitPortDCache`. The adapters translate method handshakes combinationally. The
uncached timing targets above remain independent.

| Profile | I-cache | D-cache | Data interface |
| --- | --- | --- | --- |
| `i9` | 16 KiB, 4 ways, 16 B lines | 16 KiB, direct, distributed tags | One tagged channel |
| `ti375-doom` | 32 KiB, 4 ways, 64 B lines | 32 KiB, 2 ways, 64 B lines | Split load/store, archived Doom scheduling |
| `ti375` | 32 KiB, 4 ways, 64 B lines | 32 KiB, 2 ways, 64 B lines | Split load/store with overlap and wakeup hints |

Run from the repository root with the dependencies described above.

```sh
export PYTHONPATH="$PWD:$PYMTL_SRC:$PYMTL_DEPS"
export PYTHONHASHSEED=0
python2 -m fpga_demo.gen_cache i9 > /tmp/i9-caches.sv
python2 -m fpga_demo.gen_cache ti375-doom > /tmp/ti375-doom-caches.sv
python2 -m fpga_demo.gen_cache ti375 > /tmp/ti375-caches.sv
python2 -m fpga_demo.gen_cache ti375 --no-hints --data-address-bits 25 > /tmp/ti375-wide.sv
python2 -m fpga_demo.gen_cache ti375 --inspect > /tmp/ti375-sim-caches.sv
python2 fpga_demo/tests/compare.py
```

Use the generated file in place of both handwritten cache files in the
corresponding demo. The wrappers check that `INDEX_BITS` matches the
elaborated size. Use `--inspect` only for the simulation frame checker.

The comparison suite uses Verilator 5 with timing support and reads the
reference files via `git show` from local commits
`5cafd162a6b44913cdfed3ad4b2647b51a713e4e` and
`8e2dc6f9fe323003535907e08107c3915581e81f` (archived Ti375 D-cache).
It checks control and event outputs every non-reset cycle and payloads
when valid, including stalls, faults, invalidations, fences and overlapping
requests. It also exercises direct-mapped fetch and smaller data caches.
To repeat the Ti375 checks with the vendor RAM in the reference design, run

```sh
python2 fpga_demo/tests/compare.py --seed 97 \
  --efx-ram10 "$EFINITY_HOME/sim_models/verilog/efx_ram10.v" ti375 ti375-doom
```

### Archived Ti375 Doom timing with speculative load wakeup

The following historical results use the `ti375` profile with speculative load wakeup.
The timing comparison used the archived processor based on `2548a29` with
`LIZARD_EFX_PREDICTOR_RAM` enabled. Only the two cache sources changed.
The uncached timing target at the top of this page builds a different system.

For the Ti375C529 C4 in Efinity 2026.2.305, use TIMING_3, four threads,
placer effort 2 and seed 18491 for the four-model D-cache with per-slot
replies and parallel I-cache hit selection. Route against a 5.985 ns
objective and check setup and hold separately at the 165 MHz PLL frequency.
Seed 18491 reached 168.577 MHz with +0.129 ns setup and +0.012 ns hold on
the core. The clock remains at 165 MHz.

The original six seeds were used to choose between cache implementations.
Seed 59 on the last row reached 167.001 MHz but failed hold by 0.005 ns.

| Cache RTL | Best routed MHz | Seeds closing at 165 MHz |
| --- | ---: | --- |
| Handwritten | 167.168 | 7, 13, 23, 53 (4/6) |
| Flat PyMTL | 166.528 | 7, 13, 23 (3/6) |
| Initial four-model PyMTL | 164.555 | None (0/6) |
| Four-model PyMTL with revised queue and probe | 166.861 | 53, 59 (2/6) |
| Four-model PyMTL with per-slot replies and parallel I-cache hits | 168.435 | 7, 13, 23, 31, 53 (5/6) |

An independent comparison used 48 additional seeds per design, sampled
with `random.Random(20261213).sample(range(10000, 30000), 48)` in Python 3.
Both designs used the same seeds. A pass requires at least 165 MHz routed
Fmax and nonnegative setup and hold slack on the core, pixel and HDMI clocks.

| Cache RTL | Mean MHz | Median MHz | Best MHz | Closing at 165 MHz |
| --- | ---: | ---: | ---: | ---: |
| Handwritten | 166.439 | 166.597 | 169.377 | 40/48 |
| Four-model PyMTL with per-slot replies and parallel I-cache hits | 165.715 | 165.810 | 168.577 | 32/48 |

The mean paired difference was −0.723 MHz (PyMTL minus handwritten).
The 90% paired t interval was −1.246 to −0.201 MHz, extending outside the
preselected ±1 MHz equivalence margin. PyMTL met the original two-thirds
closure target. The reference closed on eight more seeds in this comparison.

With the 165 MHz DDR model and two adapter cycles, the cache implementations
produced identical replay logs across 28 workloads. Doom took 4,316,939
cycles for three frame intervals, projecting to 114.66 FPS in simulation.
