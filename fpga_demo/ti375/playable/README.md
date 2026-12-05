# Playable Doom on the Efinix Ti375 C529

This build runs the single-issue RV64 Lizard core, a 32 KiB four-way
I-cache, and a 32 KiB two-way D-cache at **163 MHz nominal**. Both D-cache ways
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

The two-way build starts the 128-entry XOR-indexed BTB and hashed
perceptron BRAM reads alongside the I-cache request. The perceptron
uses eight 512-entry banks of signed seven-bit weights, history lengths
0, 4, 8, 12, 20, 32, 48, and 64, and a training threshold of 16. It
registers the direction during the fetch response and can override a
conditional branch in decode. The 256-entry late indirect target
table and four-entry RAS with BRAM checkpoints handle the other
control-flow predictions. The core gives the oldest ready memory
queue slot priority and can retire two instructions when they free
at most one physical register.

The split-port perceptron build enables speculative load wakeup from
registered D-cache state. The cache skips new-load hints when a store
is pending. A dependent ALU instruction dispatches only when the LSU
accepts the matching live reply.

A separate integer AXI PLL produces the 162.9978 MHz core and AXI
clock. The DDR PHY and HDMI pixel clocks run at 800 MHz and 74.25 MHz.
The UART and guest timer use the selected board frequency.

The build checks the generated PLL frequency and verifies setup and
hold at `SIGNOFF_MHZ` before exporting the JTAG image. The default
163 MHz board build with guarded load hints uses seed 53 and requires
165 MHz static timing signoff. The experimental `BOARD_MHZ=165`
selects an exact 165 MHz PLL and the corresponding UART and timer
configuration. Use `BOARD_MHZ=160` for the 160 MHz clock configuration.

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

The two-way perceptron build defaults to `SPLIT_DATA_PORTS=1`.
The D-cache can return load data and a store acknowledgment on the
same edge and holds each response until its own handshake completes.
Set `SPLIT_DATA_PORTS=0` for the shared reply path. Use a separate
`BUILD` directory and pass the same option to `bitstream`, `sim`, and
`cache-check`.

To simulate the guest from boot through rendered frames and movement,
and to check the 720p raster and framebuffer page flip, use Verilator 5.

```bash
make -C "$demo" sim BUILD="$out" DOOM_SRC="$DOOM_SRC" WAD="$WAD"
```

Set `DIRECTION_PREDICTOR=gshare` for the 4,096-counter, 12-bit history
direction predictor. This uses seed 13, four route threads and the
160 MHz board clock by default.
The `PERCEPTRON_INDEX_BITS`, `PERCEPTRON_WEIGHT_BITS`,
`PERCEPTRON_HISTORIES`, and `PERCEPTRON_THRESHOLD` variables tune the
hashed perceptron. `FAST_BTB_BRAM=0` selects the combinational BTB
and original direction lookup schedule. With the BRAM BTB enabled,
`PERCEPTRON_LOOKAHEAD=off` or `response` selects the original or
fetch-response override schedule. Use a separate build directory and
qualify timing for the selected configuration.

The 19 Embench-IoT replays improved geomean IPC from **0.9051 to
0.9241** at the same modeled 163 MHz clock and with split data ports
in both builds. With the DDR model adjusted to 165 MHz, projected
geomean throughput was **3.35%** above that 163 MHz baseline.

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

## Timing and performance

The default P1 build (hashed perceptron, guarded cache hints, seed 53)
routed at **166.085 MHz**. At 165 MHz signoff it had +0.040 ns core
setup slack and +0.001 ns core hold slack. It used 78,966 XLRs (21.76%),
227 BRAMs (8.44%), and 23 DSPs (1.71%).

The 28-workload RTL replay with DDR timing modeled at 163 MHz reached
0.8928 geometric mean IPC, 0.8361 Doom IPC, and 0.9705 RV64 Dhrystone IPC.
Doom projects to 113.41 FPS at the generated board clock.

### Reference 160 MHz builds

| Configuration | Routed core Fmax | Setup slack at 160 MHz | Hold slack at 160 MHz | XLRs | BRAMs | DSPs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Hashed perceptron, BRAM victim metadata, seed 23 | 164.989 MHz | +0.189 ns | +0.008 ns | 83,301 | 216 | 23 |
| Gshare, BRAM victim metadata, seed 13 | 160.026 MHz | +0.001 ns | +0.012 ns | 83,285 | 210 | 23 |
| Previous gshare release, seed 59 | 161.031 MHz | +0.040 ns | +0.012 ns | 82,768 | 208 | 23 |

The victim metadata uses two mirrored BRAMs so both tag lookup ports can
read their set's replacement bit in parallel with the cache tags. Fills
update both copies. The cache keeps the same replacement policy and hit
latency. The perceptron route has +0.037 ns setup slack and +0.008 ns
hold slack at the 164 MHz signoff target.

In the 28-workload RTL suite with DDR timing modeled at 160 MHz, the new
build reached 0.868 geometric mean IPC, up from 0.856. The Doom replay
reached 0.826 IPC and 110.05 projected FPS at the 160 MHz board clock.
RV64 Dhrystone reached 0.953 IPC. The full guest boot, movement and
720p60 scanout tests passed in simulation.

The hard DDR pin map, controller settings, and DDR interface timing
constraints are adapted from the MIT-licensed
[Ti375 LPDDR4 example by Andrew Haas](https://github.com/drandyhaas/Ti375G529_projects/tree/7a0f55098fb467ff7d5682fc40a393627497a0ea/LPDDR4).
See [LICENSE-LPDDR4](LICENSE-LPDDR4).
