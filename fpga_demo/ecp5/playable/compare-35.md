# Lizard and VexRiscv on the Colorlight i9 at 35 MHz

Both builds target the LFE5U-45F-6 in CABGA381 and use the same 35 MHz
processor and SDRAM clock, 25 MHz pixel clock, and 125 MHz serializer
clock. Both use the same 16 KiB I-cache and 16 KiB write-back D-cache,
the same request FIFO, and the same SDRAM, SPI, buttons and frame DMA.
The VexRiscv configuration uses its simple bus ports behind those caches.
Its adapter widens the specified RV32 MMIO accesses to the board's
64-bit registers, gives the core two store credits, and waits for D-cache
writeback on a fence. The branch counters in the pin-level test are
available for Lizard.

## Measurements

The pin-level test checks SPI boot, SDRAM timing, HDMI scanout and
forward-button movement. FPS is measured over six intervals between
framebuffer flips. The guest binaries use the same source, WAD and GCC
optimization flags. Lizard runs RV64IM and VexRiscv runs RV32IM.
The test uses the shareware E1M1 demo.

| Core | Doom FPS in 35 MHz simulation | Routed CPU Fmax | CPU slack at 35 MHz | Logic cells |
|---|---:|---:|---:|---:|
| Lizard, 128-entry BTB, 8-entry ROB | 16.80 | 35.07 MHz | +0.053 ns | 32,965 |
| VexRiscv, two store credits | 16.46 | 43.19 MHz | +5.41 ns | 12,172 |
| Original 128-entry Lizard, 16-entry ROB | 17.85 | 33.84 MHz | −0.981 ns | 36,169 |

The rebased Lizard profile reproduced the reference fabric. The 35.07 MHz
timing result came from the archived route. The current 35 MHz PLL raises
the phase-detector frequency from 5 to 25 MHz. The store-address-priority
RTL replay reached 17.03 FPS and its best completed route reached
34.31 MHz. The 35 MHz reference uses the original scheduling policy.

Both 35 MHz bitstreams passed the pixel and serializer timing constraints.
The one-credit VexRiscv adapter measured 15.43 FPS. The compact Lizard
passed 66 of 67 RV64I/M tests. The baseline also fails the unaligned
access test, `rv64ui-p-ma_data`. Physical board testing is pending.

## Generate the cores

Run from `fpga_demo/ecp5` with the tools described in the
[demo README](../README.md). Use the recorded PyMTL core source and
module names to reproduce the Lizard mapping.

```bash
demo="$PWD"
repo="$(cd ../.. && pwd)"
out="$demo/build/compare-35"
mkdir -p "$out/lizard/src" "$out/vex"
(
    cd "$out/lizard"
    PYTHONHASHSEED=0 PYTHONPATH="$repo${PYTHONPATH:+:$PYTHONPATH}" \
        python2 "$demo/gen_rtl.py" --profile 35
)

vex_src="$out/vex/VexRiscv"
git clone https://github.com/SpinalHDL/VexRiscv.git "$vex_src"
git -C "$vex_src" checkout baf7dc82f855eddaf5b0a20a6802c526f127e38a
cp playable/vex/GenI9.scala "$vex_src/src/main/scala/vexriscv/demo/"
(
    cd "$vex_src"
    # Run SBT with Java 17.
    sbt 'runMain vexriscv.demo.GenI9'
)
```

## Build the two guests

Use the same PureDOOM checkout and WAD in the
[playable guide](README.md). The cores use different ISAs, so the
guest is rebuilt for each with GCC 14.2 and the same optimization flags.

```bash
doom_src=/absolute/path/to/PureDOOM
mkdir -p "$out/include"
python3 -E prepare_puredoom.py "$doom_src/PureDOOM.h" "$out/include/PureDOOM.h"
for profile in lizard vex; do
    if [[ $profile == lizard ]]; then
        isa=rv64im_zicsr_zifencei
        abi=lp64
    else
        isa=rv32im_zicsr_zifencei
        abi=ilp32
    fi
    riscv64-unknown-elf-gcc -O3 -fno-inline-functions -fno-peel-loops -fno-unswitch-loops \
        -g -std=gnu11 -fsigned-char -fwrapv -fno-strict-aliasing -mstrict-align \
        -march="$isa" -mabi="$abi" -ffreestanding -fno-tree-loop-distribute-patterns \
        -nostdlib -DI9_PLAYABLE -DWAD_WORD_IO -DI9_FRAME_DMA -I"$out/include" \
        -Iplayable -T memory.ld start.S doom_guest.c freestanding.c \
        -lgcc -o "$out/$profile/game.elf"
    riscv64-unknown-elf-objcopy -O binary "$out/$profile/game.elf" "$out/$profile/game.bin"
    python3 -E playable/flash_image.py /dev/null "$out/$profile/game.bin" \
        "$doom_src/doom1.wad" "$out/$profile/sim_flash.bin"
done
```

## Simulate, synthesize, and route

```bash
board=(playable/i9_game_bus.sv playable/i9_game_io.sv playable/i9_sdram.sv
       playable/i9_spi_read.sv playable/i9_tmds.sv playable/i9_video.sv
       playable/lizard_i9_playable.sv)
plls=(playable/i9_video_pll.v i9_pll_30.v i9_pll_33.v i9_pll_35.v)
sed 's/ram_style = "block"/ram_style = "distributed"/' \
    lizard_dcache.sv > "$out/lizard_dcache.sv"
for profile in lizard vex; do
    defines=(-DLIZARD_NATIVE)
    if [[ $profile == lizard ]]; then
        cpu=("$out/lizard/proc.sv")
    else
        cpu=("$vex_src/VexRiscv.v" playable/vex/vex_proc.sv)
        defines+=(-DLIZARD_VEX)
    fi
    env -u PYTHONHOME -u PYTHONPATH verilator --cc --exe --build -j 4 --assert -O3 \
        -Wno-fatal -Wno-USEBEFOREDECL -DI9_SIM "${defines[@]}" \
        --top-module lizard_i9_playable -GSYS_MHZ=35 -GICACHE_INDEX_BITS=10 \
        -GDCACHE_INDEX_BITS=10 -GDATA_PIPE=1 --Mdir "$out/$profile/board-obj" \
        -CFLAGS '-O3 -DI9_CPU_MHZ=35' "${cpu[@]}" lizard_icache.sv lizard_dcache.sv \
        lizard_cached.sv "${board[@]}" playable/oddr_model.sv "$demo/playable/board_sim.cpp"
    "$out/$profile/board-obj/Vlizard_i9_playable" "$out/$profile/sim_flash.bin"
    yosys -Q -p "read_verilog ${defines[*]} -sv ${cpu[*]} lizard_icache.sv \
        $out/lizard_dcache.sv lizard_cached.sv ${board[*]} ${plls[*]}; \
        chparam -set SYS_MHZ 35 -set DATA_PIPE 1 -set ICACHE_INDEX_BITS 10 \
        -set DCACHE_INDEX_BITS 10 lizard_i9_playable; \
        synth_ecp5 -top lizard_i9_playable -json $out/$profile/mapped.json"
    nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 35 --seed 11 --threads 4 \
        --parallel-refine --placer-heap-timingweight 45 --router router1 \
        --lpf playable/i9_playable.lpf --json "$out/$profile/mapped.json" \
        --textcfg "$out/$profile/routed.config" --report "$out/$profile/timing.json" &&
        ecppack --compress "$out/$profile/routed.config" "$out/$profile/i9-35mhz.bit"
done
```
