# Playable Doom on the Efinix Ti375 C529

This build runs the single-issue RV64 Lizard core, a 32 KiB four-way
I-cache, and a 32 KiB two-way D-cache at **160 MHz**. Both D-cache ways
are read in parallel for one-cycle load hits when the reply port is free.
It uses the board's hard LPDDR4x controller with 64-byte memory transfers
and the Efinix ADV7511 HDMI daughter card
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

The two-way build uses a 128-entry XOR-indexed fast BTB, a 256-entry
late indirect target table, 4,096 two-bit gshare counters with 12 bits
of history, and a four-entry RAS with BRAM checkpoints. It defaults to
seed 59 and a 6.061 ns routing constraint. The PLL runs the core and AXI
port at 160 MHz. The core gives the oldest ready memory queue slot
priority and can retire two instructions when they free at most one
physical register. If the routed image misses the tighter constraint,
Efinity rechecks setup and hold at the board clock before exporting the
JTAG image. This check includes the 74.25 MHz HDMI timing relationships.

Build outputs include `$out/efinity/outflow/ti375_doom_p1.bit`, its
timing report, the payload manifest, and `$out/guest/game.bin`. Use a
separate `BUILD` directory for experiments. Set `DCACHE_WAYS=1` to
build the direct-mapped cache or set `SEED` to choose a placement seed.
The build retries once if the Efinity router reports a segmentation fault.

The `CACHE_MODE` option selects the cache maintenance implementation
for both `bitstream` and `sim`. Use a separate build directory per mode.

| Mode | Cache maintenance |
| --- | --- |
| `baseline` | Each refill word has a separate cache-side handshake. |
| `stream` | Consume consecutive words and return the requested load word while the line is installing. |
| `wb` | Stream refills and use a one-line dirty victim buffer with an independent AXI write channel. |
| `two-miss` | Default for the two-way build. Also permit one clean load miss to a separate set while the primary refill is active. Both misses share the array installation path. |

The cache holds an installing set until all words are valid. A refill
of a line with a pending dirty eviction waits for its write completion.
Fences drain outstanding writes before completing.
Run `make cache-check` for the directed AXI overlap, eviction alias,
second miss, and fence tests.

To simulate the guest from boot through rendered frames and movement,
and to check the 720p raster and framebuffer page flip, use Verilator 5.

```bash
make -C "$demo" sim BUILD="$out" DOOM_SRC="$DOOM_SRC" WAD="$WAD"
```

For predictor experiments, set `DIRECTION_PREDICTOR=hashed-perceptron`.
This selects four 128-entry BRAM-backed banks of signed seven-bit weights,
history lengths 0, 4, 12, and 24, and a training threshold of 16.
The `PERCEPTRON_INDEX_BITS`, `PERCEPTRON_WEIGHT_BITS`,
`PERCEPTRON_HISTORIES`, and `PERCEPTRON_THRESHOLD` variables override
those settings. Use a separate build directory and qualify timing
for the selected configuration.

The seed-59 build reached 161.031 MHz with 0.040 ns setup and
0.012 ns hold slack at 160 MHz. It used 82,768 XLRs, 208 BRAMs and
23 DSPs. The modeled Doom replay reached 0.824 IPC and 109.71 FPS at
160 MHz. RV64 Dhrystone reached 0.953 IPC.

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

| D-cache | Route seed | Routed core Fmax | Setup slack at 160 MHz | Hold slack |
| --- | ---: | ---: | ---: | ---: |
| Two-way, tuned predictor | 59 | 164.231 MHz | +0.161 ns | +0.012 ns |
| Two-way, previous predictor | 13 | 162.390 MHz | +0.092 ns | +0.012 ns |
| Direct-mapped reference | 23 | 161.71 MHz | +0.066 ns | +0.012 ns |

The tuned two-way image uses **80,196 XLRs (22.10%)**, **208 block RAMs
(7.74%)**, and **23 DSPs (1.71%)**. It saves 10,662 XLRs versus the
previous two-way build. In the 28-workload RTL suite at 160 MHz modeled
DDR timing, geometric mean IPC rose from **0.8144 to 0.8354** and overall
branch prediction accuracy at execution rose from **89.87% to 93.37%**.
The timed Doom replay remained at **0.775 IPC and 103.16 projected FPS**.
The playable guest passed rendering and movement simulation. The
direct-mapped reference ran E1M1 on the board's P1 HDMI output.

The hard DDR pin map, controller settings, and DDR interface timing
constraints are adapted from the MIT-licensed
[Ti375 LPDDR4 example by Andrew Haas](https://github.com/drandyhaas/Ti375G529_projects/tree/7a0f55098fb467ff7d5682fc40a393627497a0ea/LPDDR4).
The PHY clock is 800 MHz. The Lizard core and AXI port use 160 MHz.
See [LICENSE-LPDDR4](LICENSE-LPDDR4).
