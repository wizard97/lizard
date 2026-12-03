# Playable Doom on the Efinix Ti375 C529

This build runs the single-issue RV64 Lizard core and the 32 KiB I-cache
and D-cache at **160 MHz**. It uses the board's hard LPDDR4x controller
with 64-byte memory transfers and the Efinix ADV7511 HDMI daughter card
on **P1 (QSE1)**. The guest starts the shareware episode at E1M1. The
framebuffer is double buffered and scales the 320×200 game image to
640×400 in a 1280×720, 60 Hz signal. An FT4232H USB UART accepts the game
and WAD at boot and carries keyboard input once Doom is running.

## Board setup

- Seat the Efinix HDMI daughter card on **P1**, with the Ti375 board
  powered off. Set **PJ13, PJ7, and PJ10 to pins 1–2** for 1.8 V.
  [P1 connector-to-FPGA map](p1-pinout.csv)
- Use the board's LPDDR4x configuration with J21 open. Connect HDMI to
  the monitor and the FT4232H USB port to your Linux host.
  [Efinix board guide](https://www.efinixinc.com/docs/ti375c529-devkit-ug-v1.6.pdf)

## Build

Use Efinity **2026.2.305**, Python 2.7 with the same Cornell PyMTL
revision and dependencies as the [Ti375 timing build](../README.md),
and RV64 bare-metal GCC **14.2** with its binutils. Use PureDOOM commit
`355cfbd16fac119718879239336ee2ea408886bd` and your local copy of the
shareware `doom1.wad` used by the [Colorlight demo](../../ecp5/playable/README.md).
Use absolute paths for `DOOM_SRC` and `WAD`. The commands below start at
the repository root.

```bash
export EFINITY_INSTALL=/path/to/efinity/2026.2
export DOOM_SRC=/path/to/PureDOOM
export WAD=/path/to/doom1.wad
source "$EFINITY_INSTALL/bin/setup.sh"

demo="$PWD/fpga_demo/ti375/playable"
out="$demo/build"
make -C "$demo" bitstream BUILD="$out" DOOM_SRC="$DOOM_SRC" WAD="$WAD"
```

The Makefile generates the same Lizard RTL as the baseline Ti375 timing
harness and builds the existing RV64 guest with memory-mapped framebuffer
writes. The build checks the 6.25 ns core clock and 74.25 MHz HDMI pixel
clock for setup and hold before exporting the JTAG image. Build outputs
include `$out/efinity/outflow/ti375_doom_p1.bit`, its timing report, the
payload manifest, and `$out/guest/game.bin`. Select a different placement
seed with `SEED=7` or `SEED=13` and a separate `BUILD` directory.
The build retries once if the Efinity router reports a segmentation fault.

To simulate the guest from boot through rendered frames and movement,
and to check the 720p raster and framebuffer page flip, use Verilator 5.

```bash
make -C "$demo" sim BUILD="$out" DOOM_SRC="$DOOM_SRC" WAD="$WAD"
```

## Load and play

Close any keyboard controller window before uploading. Use the Efinity
board profile to program the FPGA over **volatile JTAG**.

```bash
(
    export LD_LIBRARY_PATH="$EFINITY_HOME/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export PYTHONPATH="$EFXPGM_HOME/bin:$EFXDBG_HOME/bin"
    "$EFINITY_HOME/bin/python3" "$EFXPGM_HOME/bin/efx_pgm/ftdi_program.py" \
        --mode jtag --board_profile 'Titanium Ti375C529 Dev Board' \
        "$out/efinity/outflow/ti375_doom_p1.bit"
)
```

If the programmer cannot open the USB device, check permissions on the
FT4232H device shown by `lsusb -d 0403:6011`. Use the FT4232H UART
interface 2 for the payload upload. This was `/dev/ttyUSB2` on the test
host. If the number differs, look under `/dev/serial/by-path/` for the
board's `:1.2-port0` link.

```bash
port=/dev/ttyUSB2
python3 "$demo/load.py" --port "$port" \
    --manifest "$out/efinity/outflow/doom-payload.json" \
    --game "$out/guest/game.bin" --wad "$WAD"
```

The transfer takes about 50 seconds at 1 Mbaud. The loader checks the
payload CRC and reads back every 64-byte line from LPDDR. It then waits
for the guest to initialize and publish its first frame. If loading
fails partway through, program the bitstream again before retrying. The
FPGA configuration and payload clear when power is removed. LED9 reports
ADV7511 setup, LED12 goes steady on the first frame, and LED10 indicates
a boot, HDMI configuration, or core error.

To play, run the controller on the Linux host with Python 3 and Tk and
keep its window focused while watching the HDMI monitor.

```bash
python3 "$demo/controls.py" --port "$port"
```

Use arrows or WASD to move and turn, Ctrl or F to fire, Space or E to
use doors and switches, and Esc or Enter for the menu.

## Qualified 160 MHz build

| Route seed | Routed core Fmax | Setup slack | Hold slack |
| ---: | ---: | ---: | ---: |
| 7 | 161.55 MHz | +0.060 ns | +0.012 ns |
| 13 | 161.63 MHz | +0.063 ns | +0.012 ns |
| 23 | 161.71 MHz | +0.066 ns | +0.012 ns |

The seed-23 image uses **88,910 XLRs (24.50%)**, **206 block RAMs
(7.66%)**, and **23 DSPs (1.71%)**. Hardware validation covered JTAG,
LPDDR readback, and E1M1 displayed on the P1 HDMI output.

The hard DDR pin map, controller settings, and DDR interface timing
constraints are adapted from the MIT-licensed
[Ti375 LPDDR4 example by Andrew Haas](https://github.com/drandyhaas/Ti375G529_projects/tree/7a0f55098fb467ff7d5682fc40a393627497a0ea/LPDDR4).
The PHY clock is 800 MHz. The Lizard core and AXI port use 160 MHz.
See [LICENSE-LPDDR4](LICENSE-LPDDR4).
