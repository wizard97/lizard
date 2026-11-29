# VexRiscv Doom on the Colorlight i9 v7.2

The selected build targets the LFE5U-45F-6 in CABGA381. It averaged 26.05 FPS over 7 displayed frames. The core routed to 44.06 MHz with +0.16 ns of CPU setup slack at 43.75 MHz. The longer replay averaged 26.23 FPS over 24 frames.

The test boots the same E1M1 workload from SPI flash into SDRAM, checks
the microsecond timer and forward button, decodes the TMDS stream, and
checks that the game changes the framebuffer. The reported FPS comes
from the cycles between the first and last published frames. The bitstream
has routed FPGA timing and pin-level simulation results. Physical board
validation remains pending.

The CPU and SDRAM use the same 43.75 MHz clock. Pixel and serializer
clocks run at 25 MHz and 125 MHz. The SDRAM controller budgets 210 µs
for startup, 12 µs between automatic refresh requests, 21 ns for
precharge and activate-to-column, and 64 ns for refresh recovery.
The simulation checks these command delays. The FPGA timing report
covers paths within the clock domains and does not measure SDRAM board
trace delays.
[ESMT SDRAM datasheet](https://www.esmt.com.tw/upload/pdf/ESMT/datasheets/M12L64322A%282U%29.pdf)

Run these commands from `fpga/demo` in the tuned Lizard checkout with
Java 17, SBT, bare-metal RISC-V GCC 14.2, and the OSS CAD Suite on PATH.
The sweep used Yosys 0.71+140, Verilator 5.055 development build
`50b2d6fd0` and nextpnr-ecp5 `b4faf934`.

## 1. Generate the core

```bash
demo="$PWD"
out="$demo/build/vex-fps"
mkdir -p "$out/include" "$out/core"
git clone https://github.com/SpinalHDL/VexRiscv.git "$out/VexRiscv"
git -C "$out/VexRiscv" checkout baf7dc82f855eddaf5b0a20a6802c526f127e38a
cp playable/vex/GenI9.scala "$out/VexRiscv/src/main/scala/vexriscv/demo/"
(
    cd "$out/VexRiscv"
    sbt "runMain vexriscv.demo.GenI9 --output $out/core --predictor-bits 10 --div-unroll 4 --early-branch --early-shift"
)
```

## 2. Compile the Doom guest

Use PureDOOM commit `355cfbd16fac119718879239336ee2ea408886bd` with
the shareware `doom1.wad` accepted by `flash_image.py`. The compiler path
mapping preserves the diagnostic header path that was embedded in
the benchmark binary, so the data layout and cache addresses match.

```bash
doom_src=/absolute/path/to/PureDOOM
python3 -E prepare_puredoom.py "$doom_src/PureDOOM.h" "$out/include/PureDOOM.h"
riscv64-unknown-elf-gcc -O3 -fno-inline-functions -fno-peel-loops -fno-unswitch-loops \
    -g -std=gnu11 -fsigned-char -fwrapv -fno-strict-aliasing -mstrict-align \
    -march=rv32im_zicsr_zifencei -mabi=ilp32 -ffreestanding -fno-tree-loop-distribute-patterns \
    -nostdlib -DI9_PLAYABLE -DWAD_WORD_IO -DI9_FRAME_DMA -I"$out/include" \
    -fmacro-prefix-map="$out/include=/home/aaron/Documents/Codex/2026-11-28/ple/work/i9-vex/include" \
    -Iplayable -T memory.ld start.S doom_guest.c freestanding.c -lgcc -o "$out/game.elf"
riscv64-unknown-elf-objcopy -O binary "$out/game.elf" "$out/game.bin"
python3 -E playable/flash_image.py /dev/null "$out/game.bin" \
    "$doom_src/doom1.wad" "$out/sim_flash.bin"
```

## 3. Run the board simulation

```bash
board=(playable/i9_game_bus.sv playable/i9_game_io.sv playable/i9_sdram.sv
       playable/i9_spi_read.sv playable/i9_tmds.sv playable/i9_video.sv
       playable/lizard_i9_playable.sv)
defines=(-DLIZARD_NATIVE -DLIZARD_VEX -DVEX_STORE_CREDITS=2 -DVEX_ACK_TURNOVER=1)
core=("$out/core/VexRiscv.v" playable/vex/vex_proc.sv)
env -u PYTHONHOME -u PYTHONPATH verilator --cc --exe --build -j 2 --assert -O3 \
    -Wno-fatal -Wno-USEBEFOREDECL -DI9_SIM "${defines[@]}" \
    --top-module lizard_i9_playable -GSYS_MHZ=43 -GSYS_KHZ=43750 \
    -GICACHE_INDEX_BITS=10 -GDCACHE_INDEX_BITS=10 -GDATA_PIPE=0 \
    -GICACHE_FREE_RUN_READ=1 -GDATA_SKID=1 \
    --Mdir "$out/board-obj" -CFLAGS '-O3 -DI9_CPU_KHZ=43750' \
    "${core[@]}" lizard_icache.sv lizard_dcache.sv lizard_cached.sv "${board[@]}" \
    playable/oddr_model.sv "$demo/playable/board_sim.cpp"
"$out/board-obj/Vlizard_i9_playable" "$out/sim_flash.bin"
```

Use the `PRESENT` line to read out average displayed FPS. The FPS on
the `PASS` line counts guest submissions and may differ due to the
vertical-blank handoff. Add a final argument of `24` to repeat the
measurement over at least 24 frame publications.

## 4. Synthesize, route, and pack

The checked-in ECP5 PLL configuration provides 43.75 MHz from the 25 MHz reference. The phase detector runs at 12.5 MHz and the VCO runs at 612.5 MHz.
[Lattice ECP5 datasheet](https://www.latticesemi.com/-/media/LatticeSemi/Documents/DataSheets/ECP5/FPGA-DS-02012-2-2-ECP5-ECP5G-Family-Data-Sheet.ashx?document_id=50461)

```bash
sed 's/^    reg \(\[TAG_BITS-1:0\] tags .*\)/    (* ram_style = "distributed" *) reg \1/' \
    lizard_icache.sv > "$out/lizard_icache.sv"
sed 's/ram_style = "block"/ram_style = "distributed"/' \
    lizard_dcache.sv > "$out/lizard_dcache.sv"
yosys -Q -p "read_verilog ${defines[*]} -DI9_PLL_GENERATED -sv ${core[*]} \
    $out/lizard_icache.sv $out/lizard_dcache.sv lizard_cached.sv ${board[*]} \
    playable/i9_video_pll.v playable/vex/i9_sys_pll.v;
    chparam -set SYS_MHZ 43 -set SYS_KHZ 43750 -set DATA_PIPE 0 \
    -set ICACHE_INDEX_BITS 10 -set DCACHE_INDEX_BITS 10 \
    -set ICACHE_FREE_RUN_READ 1 -set DATA_SKID 1 lizard_i9_playable;
    synth_ecp5 -top lizard_i9_playable -json $out/mapped.json"
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 43.75 --seed 19 --threads 2 \
    --parallel-refine --placer-heap-timingweight 50 --router router1 \
    --lpf playable/i9_playable.lpf --json "$out/mapped.json" \
    --textcfg "$out/routed.config" --report "$out/timing.json" &&
    ecppack --compress "$out/routed.config" "$out/vexriscv-i9-max-fps.bit"
```

## 5. Assemble the playable flash image

```bash
python3 -E playable/flash_image.py "$out/vexriscv-i9-max-fps.bit" \
    "$out/game.bin" "$doom_src/doom1.wad" "$out/flash.bin"
```

The flash image places the FPGA configuration at zero, the guest at
`0x100000` and the WAD at `0x200000`. For the button header and
the i9 v7.2 carrier connections, see `fpga/demo/playable/README.md`.

## Collect instruction and branch counters

In the Verilator command, add `-DI9_CORE_PROFILE -DI9_PROFILE_EARLY_BRANCH`
to the Verilog flags and add `-DI9_CORE_PROFILE` to the `-CFLAGS` string.
Use a new `--Mdir "$out/profile-obj"` so the ordinary board simulation is
also available.

```bash
"$out/profile-obj/Vlizard_i9_playable" "$out/sim_flash.bin" 12 | tee "$out/profile.log"
rg '^CORE_PROFILE|^CORE_OP|^CORE_PC|^PRESENT:|^PASS:' "$out/profile.log"
riscv64-unknown-elf-addr2line -f -e "$out/game.elf" 0x00019074
```

`CORE_OP` lists retirement counts, no-retirement cycles by the oldest
tracked opcode, and resolved and mispredicted control-flow operations.
`CORE_PC` gives the hottest instruction addresses for head waits and
mispredictions. The FPGA synthesis command omits the simulation flags.
