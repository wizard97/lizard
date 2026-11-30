# Colorlight i9 v7.2 playable prototype at 30 MHz

The [native PyMTL build](native.md) has its own generation and 33 MHz
routing commands. The overlay-based commands below describe the earlier
30 MHz profile from `fpga_i9_performance`.

This board top uses the six-entry, one-stage RV64M Lizard profile, a 64-entry
BTB, 16 KiB I-cache, and 32 KiB write-back D-cache. The routed build
maps the data-cache tags and status bits to distributed RAM. A 16 KiB write-through shared cache
receives four-beat SDRAM reads, so the two halves of each 16-byte line
can use one physical read. The onboard 25 MHz oscillator feeds
the 30 MHz CPU/SDRAM PLL and the 125 MHz video PLL. Raster timing still
uses the oscillator's 25 MHz clock. Scanout doubles the 320×200 indexed
image into a 640×480 raster with black borders. The framebuffer and palette
use dual-clock RAM, and a synchronized page flip transfers ownership at
vertical blank. The guest writes back pending stores, then a framebuffer
DMA copies the 64,000-byte indexed image from SDRAM into the back buffer
and requests the page flip. The CPU still updates the palette. The
30 MHz timer advances once every 30 cycles, preserving
the microsecond MMIO interface and the 8 ms game-button debounce.

The guest starts the shareware episode at E1M1, reads a real timer, and accepts
eight buttons. Audio and persistent saves are outside this prototype. The
flash layout has space for the pinned shareware IWAD. A larger registered IWAD
would need more storage and changes to the guest's file mapping.

The tagged BTB supplies the target. A separate 256-entry table of two-bit
saturating counters supplies the direction of conditional branches. For
a table with an `n`-bit index, two slices of `PC >> 2` are XORed to form
the index. A not-taken branch retains its cached target and decrements its
counter. Jumps use the BTB directly. Reset and `FENCE.I` invalidate the
BTB and restart the direction table at weakly not taken.

## Wiring

Wire normally open buttons between the following **P6** pins and P6 ground
(pin 2).
Each input uses the FPGA pull-up and an 8 ms debounce. The HDMI port carries
DVI video. The module LED lights after the guest initializes and turns off on
a software exit or processor trap.

| Control | P6 pin | FPGA pin |
|---|---:|---|
| Forward | 3 | J16 |
| Back | 4 | P16 |
| Turn left | 5 | L4 |
| Turn right | 6 | N4 |
| Fire | 12 | N2 |
| Use | 13 | V1 |
| Menu | 14 | Y2 |
| Select | 15 | T1 |

The memory and I/O constraints use the [i9 v7.2 pinout](https://github.com/wuxx/Colorlight-FPGA-Projects/blob/master/colorlight_i9_v7.x.md)
and [carrier schematic](https://github.com/wuxx/Colorlight-FPGA-Projects/blob/master/schematic/i5-i9-extboard.pdf).
The [M12L64322A datasheet](https://www.esmt.com.tw/upload/pdf/ESMT/datasheets/M12L64322A%282U%29.pdf)
specifies SDRAM startup, CAS2 reads and refresh. The controller uses a
four-word read burst and single-word writes. The module ties byte masks low,
so the controller merges partial writes with a preceding read.
The 30 MHz profile allows 210 µs before SDRAM initialization and schedules
refresh every 12 µs. SPI flash is clocked at 15 MHz.

## Address map

| CPU address | Purpose |
|---|---|
| `0x00000000–0x007fffff` | 8 MiB cached SDRAM, guest entry point at `0x200` |
| `0x10000000–0x105fffff` | Read-only SPI flash window starting at physical offset `0x200000` |
| `0x20000000` | Debounced buttons, 64-bit read |
| `0x20000008` | Microseconds since startup, 64-bit read |
| `0x20000010` | Pending page flip on 64-bit read, publish on 64-bit write |
| `0x20000018` | Start a 64,000-byte framebuffer DMA with a 16-byte-aligned source address |
| `0x20000020` | Read to wait for completion of an issued framebuffer DMA |
| `0x20010000–0x2001ffff` | Back framebuffer, 64-bit writes |
| `0x20020000–0x200203ff` | Back palette, 32-bit RGB888 writes |

The flash image places the FPGA configuration at offset 0, up to 512 KiB of
guest binary at `0x100000`, and the IWAD at `0x200000`. On boot, the FPGA
holds the processor in reset while it copies the guest slot to SDRAM. The
guest clears BSS before running. The FPGA accesses flash read-only at runtime.

## Build and simulate

Use the Python 2.7, PyMTL and FPGA tools from the [demo setup](../README.md).
The measured guest build uses RV64 bare-metal GCC 14.2. From
`fpga_demo/ecp5`, generate the core and apply the low-latency arithmetic profile.

```bash
out=build/playable/predictor
gen="$out/gen"
core_rtl="$gen/frontend.sv"
demo="$PWD"
repo="$(cd ../.. && pwd)"
mkdir -p "$out/include" "$gen"
(
    cd "$gen"
    PYTHONHASHSEED=0 PYTHONPATH="$repo${PYTHONPATH:+:$PYTHONPATH}" \
        python2 "$demo/gen_rtl.py" --issue 8 --mem-issue 4 --rob 16 --pregs 48
)
python3 -E prepare_rtl.py "$gen/proc.sv" "$gen/core-cache-board.sv"
python3 -E nb_core.py "$gen/core-cache-board.sv" "$gen/core2-ff.sv" --load-slots 2
python3 -E distributed_preg.py "$gen/core2-ff.sv" "$gen/core2.sv"
python3 -E attach_btb.py "$gen/core2.sv" "$gen/core-with-btb.sv"
python3 -E prepare_short_m.py "$gen/core-with-btb.sv" "$core_rtl" --multiply-stages 1

core=("$core_rtl" lizard_icache.sv lizard_dcache.sv lizard_btb.sv lizard_cached.sv)
board=(playable/i9_game_bus.sv playable/i9_game_io.sv playable/i9_sdram.sv
       playable/i9_spi_read.sv playable/i9_tmds.sv playable/i9_video.sv
       playable/lizard_i9_playable.sv)
```

Build the interactive guest from the same PureDOOM revision as the replay.
Use your own `doom1.wad` with the revision checked by `flash_image.py`.

```bash
doom_src=/absolute/path/to/PureDOOM  # commit 355cfbd16fac119718879239336ee2ea408886bd
python3 -E prepare_puredoom.py "$doom_src/PureDOOM.h" "$out/include/PureDOOM.h"
riscv64-unknown-elf-gcc -O3 -fno-inline-functions -fno-peel-loops -fno-unswitch-loops \
    -g -std=gnu11 -fsigned-char -fwrapv -fno-strict-aliasing \
    -march=rv64im_zicsr_zifencei -mabi=lp64 -mstrict-align -ffreestanding \
    -fno-tree-loop-distribute-patterns -nostdlib -DI9_PLAYABLE -DWAD_WORD_IO -DI9_FRAME_DMA \
    -I"$out/include" -Iplayable -T memory.ld start.S doom_guest.c freestanding.c \
    -lgcc -o "$out/game.elf"
riscv64-unknown-elf-objcopy -O binary "$out/game.elf" "$out/game.bin"

python3 -E playable/flash_image.py /dev/null "$out/game.bin" "$doom_src/doom1.wad" "$out/sim_flash.bin"
for bits in 0 6 7 8 9; do
    variant="$out/bits$bits"
    mkdir -p "$variant"
    env -u PYTHONHOME -u PYTHONPATH verilator --cc --exe --build -j 4 --assert \
        -Wno-fatal -Wno-USEBEFOREDECL -DI9_SIM --top-module lizard_i9_playable \
        "-GDIRECTION_INDEX_BITS=$bits" --Mdir "$PWD/$variant/sim" \
        -O3 -CFLAGS '-O3' "${core[@]}" "${board[@]}" \
        playable/oddr_model.sv "$PWD/playable/board_sim.cpp"
    "$variant/sim/Vlizard_i9_playable" "$out/sim_flash.bin" > "$variant/sim.log"
done
```

The test boots from a serial-flash pin model, checks the SDRAM startup and
refresh protocol and verifies the copied guest image. It applies and releases
a forward button, verifies that the player moves, and decodes the DDR
output back to RGB pixels. The simulator drives the three clocks at their
30:25:125 MHz rates and checks that the timer advances 1,000 microseconds
per 30,000 CPU cycles. The E1M1 test reports progress over six frame
intervals after the first frame. It records guest timing markers and separately measures the hardware
framebuffer publication pulses. The hardware DMA and data-cache fence
counters cover the same interval as the publication measurement. The display
scans at about 59.5 Hz and repeats the current frame until a new one arrives.
The sweep uses the same guest image for each run. Width zero selects the
original BTB behavior. For the others, the direction table has `2^bits`
entries. The `BRANCHES` line counts branch resolutions and redirects over
the same interval as the hardware publication measurement.

The standalone bus test checks line reuse, cached writes, tag aliasing,
reset and all 8,000 DMA framebuffer writes.

```bash
verilator --binary --timing --assert -j 4 --top-module i9_game_bus_tb \
    --Mdir "$PWD/$out/bus-unit" playable/i9_game_bus.sv playable/tests/i9_game_bus_tb.sv
"$out/bus-unit/Vi9_game_bus_tb"
```

## Frame profile at 30 MHz

The previous build averaged 2,600,172 cycles per frame. Game update and
rendering accounted for 2,437,596 cycles, and the framebuffer upload phase
accounted for 162,576 cycles. The SDRAM bus was active for about 700,356
cycles per frame while the CPU retired no instructions. The sample had
no SPI transactions after the first frame.

Four-beat SDRAM reads and the shared cache alone reduced the average to
2,149,465 cycles per frame, or 13.96 FPS, with the original `-O2` guest.
The larger data cache, framebuffer DMA and faster request handoff reduced
it to 2,016,399 cycles, or 14.88 FPS, with `-O2` guest code. The tuned
`-O3` flags above produce a 477,504-byte guest. Before the direction predictor, the board simulation
measured 15.05 FPS from the framebuffer publication pulses, with averages
of 40,622 DMA cycles and 14,404 data-cache fence cycles per frame.

## Direction predictor sweep

The fixed-input Doom replay uses the six-entry core and the board's 16 KiB
I-cache and 32 KiB D-cache with the simulated backing-memory interface.
All four framebuffer hashes match the native reference in every
configuration. The table covers the three scored frames after warm-up.
Mispredictions count wrong next PCs on retired control transfers.

| Direction entries | Conditional misses | All control-transfer misses | Cycles per frame | FPS at 30 MHz |
|---:|---:|---:|---:|---:|
| 0 | 32,874 | 45,848 | 1,917,242 | 15.65 |
| 64 | 32,681 | 45,796 | 1,920,130 | 15.62 |
| 128 | 34,268 | 47,387 | 1,923,252 | 15.60 |
| 256 | 29,147 | 42,258 | 1,914,317 | 15.67 |
| 512 | 29,473 | 42,455 | 1,915,017 | 15.67 |

The 256-entry table had the lowest conditional miss count and cycle count
in the fixed-input replay. The playable board simulation also includes
SPI boot, SDRAM pin timing, cache writeback, framebuffer DMA, and HDMI
scanout. It uses the same tuned `-O3` guest throughout. The counts below
cover six intervals between framebuffer publication pulses and include
speculative branch resolutions.

| Direction entries | Conditional misses | All branch misses | Cycles per frame | FPS at 30 MHz |
|---:|---:|---:|---:|---:|
| 0 | 66,817 | 108,974 | 1,993,390 | 15.05 |
| 64 | 62,481 | 103,973 | 1,994,643 | 15.04 |
| 128 | 60,036 | 102,103 | 1,992,050 | 15.06 |
| 256 | 57,979 | 99,408 | 1,990,370 | 15.07 |
| 512 | 57,174 | 98,611 | 1,989,826 | 15.08 |

The 256-entry build is the default. It cut conditional misses by 11.3%
in the fixed-input replay and ran within 0.03% of the larger table on the
playable replay.

## Dhrystone

The full board simulator ran the Dhrystone 2.2 sources from the
`riscv-tests` revision pinned by Lizard (`8a2b5bb`). The guest used
RV64IM, strict alignment, GCC 14.2, separate compilation and the pinned
string routines. The timed region covers the default 500 iterations
between the benchmark's `mcycle` reads. A freestanding adapter checks
the final global values and emits the counters. SPI boot, setup and
validation are outside the timed region.

| Benchmark compiler settings | Original BTB cycles | 256 entries cycles | 256 entries DMIPS/MHz |
|---|---:|---:|---:|
| `-O2 -ffreestanding` | 371,622 | 371,636 | 0.766 |
| Pinned build flags, `-O2` | 307,161 | 298,678 | 0.953 |
| Pinned build flags with `-O3` | 290,157 | 285,666 | 0.996 |

The primary score uses the pinned `-O2` flags with GCC's library builtins
enabled. It is 597.36 cycles per iteration, 50,221 Dhrystones/s, or
28.58 DMIPS at 30 MHz. The `-O3` build reaches 29.89 DMIPS. The scores
use 1,757 Dhrystones/s per DMIPS.

The retirement trace attributed 78,500 instructions to the byte-wise
`strcpy` routine in the freestanding build. With builtins enabled GCC
generates stores for the constant strings, eliminating those calls. In
the `-O3` build the byte-wise `strcmp` still accounts for 61,500 of the
196,007 instructions retired between the two `mcycle` samples.


For the memory comparison the same guest binaries ran with independent
instruction and data ports, one-cycle replies and no refill or bus
contention. The RTL retains the board's data request FIFO. In a separate
library experiment only `strcmp` was replaced with Newlib's RV64 routine
from revision `0bb64b950`. All runs passed the guest's output checks.

| Dhrystone compiler and runtime | Board-model DMIPS/MHz | Ideal-memory DMIPS/MHz |
|---|---:|---:|
| Pinned `-O2`, pinned string routines | 0.953 | 0.956 |
| `-O3`, pinned string routines | 0.996 | 1.000 |
| Pinned `-O2`, Newlib `strcmp` | 1.184 | 1.190 |
| `-O3`, Newlib `strcmp` | 1.225 | 1.231 |


As a source-version check, the VexRiscv Dhrystone 2.1 C sources were
rebuilt for Lizard with `-O3 -fno-inline`, Newlib's RV64 `strcmp` and
a board timer adapter. The 200-iteration run took 94,970 cycles in the
board model and 93,748 with ideal memory, for 1.199 and 1.214 DMIPS/MHz.
The published VexRiscv number uses its RV32 firmware configuration.
[VexRiscv firmware sources](https://github.com/SpinalHDL/VexRiscvSocSoftware/tree/master/projects/raw/dhrystone)

## Synthesize, route and pack

```bash
bits=8
variant="$out/bits$bits/lut-cache-tags"
route="$variant/seed11"
mkdir -p "$route"
sed 's/ram_style = "block"/ram_style = "distributed"/' \
    lizard_dcache.sv > "$variant/lizard_dcache.sv"
synth_core=("$core_rtl" lizard_icache.sv "$variant/lizard_dcache.sv" lizard_btb.sv lizard_cached.sv)
yosys -Q -p "read_verilog -sv ${synth_core[*]} ${board[*]} playable/i9_video_pll.v i9_pll_30.v; \
    chparam -set DIRECTION_INDEX_BITS $bits lizard_i9_playable; \
    synth_ecp5 -top lizard_i9_playable -json $variant/mapped.json"
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 30 --seed 11 --threads 4 \
    --parallel-refine --placer-heap-timingweight 45 --router router1 \
    --lpf playable/i9_playable.lpf --json "$variant/mapped.json" --write "$route/candidate.json" \
    --textcfg "$route/routed.config" --report "$route/timing.json"
ecppack --compress "$route/routed.config" "$out/lizard-i9-predictor.bit"
python3 -E playable/flash_image.py "$out/lizard-i9-predictor.bit" \
    "$out/game.bin" "$doom_src/doom1.wad" "$out/flash.bin"
```

The data-cache source copy changes one RAM inference attribute. The
cache sizes and cycle behavior are identical to the simulated design.
The CPU, 25 MHz raster, and 125 MHz serializer constraints all pass.
nextpnr derives the CPU and serializer constraints from the PLL
parameters, and the board LPF constrains the input at 25 MHz.

The seed-11 route reached 33.40 MHz on the CPU/SDRAM domain with
+3.39 ns of setup slack at 30 MHz. The raster and serializer domains
reached 66.09 MHz and 249.81 MHz. The LFE5U-45F-6CABGA381 uses
33,639 of 43,848 logic cells, 10,289 of 43,848 flip-flops, 99 of 108 block
RAMs, 16 of 72 multipliers, and two of four PLLs. The compressed
bitstream occupies 922,534 bytes. In the assembled 8 MiB image, the guest
and IWAD payloads match the ones exercised in the board simulator.

The route used Yosys 0.71+140 and nextpnr-ecp5
`nextpnr-0.11.1-132-gb4faf934`.

## First hardware bring-up

The software and board have been exercised in simulation. Check HDMI lock
and SDRAM/SPI electrical timing on the actual board as part of bring-up.
Programming the full image replaces the flash contents, including the
receiver firmware. Back up the 8 MiB flash before writing. The vendor carrier
uses the CMSIS-DAP programmer selected by `-b colorlight-i9`.

```bash
openFPGALoader -b colorlight-i9 --detect -f
openFPGALoader -b colorlight-i9 --dump-flash --file-size 8388608 "$out/original-flash.bin"
wc -c "$out/original-flash.bin"
openFPGALoader -b colorlight-i9 --write-flash --file-type bin --verify "$out/flash.bin"
```

Power-cycle the board after a verified write. The display starts black during
boot and the first frame appears after WAD and renderer initialization.
