# Colorlight i9 v7.2 playable prototype at 30 MHz

This board top uses the six-entry, one-stage RV64M Lizard profile, a 64-entry
BTB, 16 KiB I-cache, and 32 KiB write-back D-cache. The data-cache tags
and status bits live in block RAM. A 16 KiB write-through shared cache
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
`fpga/demo`, generate the core and apply the low-latency arithmetic profile.

```bash
out=build/playable/30mhz-performance
core_rtl=build/m-fast/m1d16/frontend.sv
mkdir -p "$out/include" "$(dirname "$core_rtl")"
cd build
PYTHONHASHSEED=0 PYTHONPATH="$(cd ../../.. && pwd)${PYTHONPATH:+:$PYTHONPATH}" \
    python2 ../gen_rtl.py --issue 8 --mem-issue 4 --rob 16 --pregs 48
cd ..
python3 -E prepare_rtl.py build/proc.sv build/core-cache-board.sv
python3 -E nb_core.py build/core-cache-board.sv build/core2-ff.sv --load-slots 2
python3 -E distributed_preg.py build/core2-ff.sv build/core2.sv
python3 -E attach_btb.py build/core2.sv build/frontend.sv
python3 -E prepare_short_m.py build/frontend.sv "$core_rtl" --multiply-stages 1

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
env -u PYTHONHOME -u PYTHONPATH verilator --cc --exe --build -j 8 --assert \
    -Wno-fatal -Wno-USEBEFOREDECL -DI9_SIM --top-module lizard_i9_playable \
    --Mdir "$PWD/$out/sim" -O3 -CFLAGS '-O3' "${core[@]}" "${board[@]}" \
    playable/oddr_model.sv "$PWD/playable/board_sim.cpp"
"$out/sim/Vlizard_i9_playable" "$out/sim_flash.bin"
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
`-O3` flags above produce a 477,504-byte guest. The board simulation
measured 15.05 FPS from the framebuffer publication pulses, with averages
of 40,622 DMA cycles and 14,404 data-cache fence cycles per frame.

## Synthesize, route and pack

```bash
yosys -p "read_verilog -sv ${core[*]} ${board[*]} playable/i9_video_pll.v i9_pll_30.v; \
    synth_ecp5 -top lizard_i9_playable -json $out/mapped.json"
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 30 --seed 3 --threads 4 \
    --parallel-refine --placer-heap-timingweight 50 --router router1 \
    --lpf playable/i9_playable.lpf --json "$out/mapped.json" \
    --textcfg "$out/routed.config" --report "$out/timing.json"
ecppack --compress "$out/routed.config" "$out/lizard-i9-15fps.bit"
python3 -E playable/flash_image.py "$out/lizard-i9-15fps.bit" \
    "$out/game.bin" "$doom_src/doom1.wad" "$out/flash.bin"
```

The 30 MHz CPU, 25 MHz pixel, and 125 MHz serializer clock constraints
must all pass. nextpnr derives the CPU and serializer constraints from the
PLL parameters. The physical input remains constrained at 25 MHz in the
board LPF. The seed-3 route reached 30.96 MHz on the CPU domain with
+1.03 ns of setup slack. The pixel and serializer domains reached
74.12 MHz and 242.07 MHz, respectively. The LFE5U-45F-6CABGA381 uses
29,612 of 43,848 logic cells, 10,304 of 43,848 flip-flops, 101 of 108
block RAMs, 16 of 72 multipliers, and two of four PLLs. The compressed
bitstream occupies 879,179 bytes, and the assembled 8 MiB image matches
the simulated guest and IWAD payloads at their flash offsets.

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
