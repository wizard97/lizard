# Uncached FPGA timing builds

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
