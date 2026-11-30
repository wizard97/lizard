# Lizard on the Efinix Ti375

This is the single-clock core-and-cache timing harness for the Ti375C529
development kit and the C4 timing model. It connects the 16 KiB instruction
cache and the 32 KiB banked data cache to registered backing-memory interfaces.
The harness exposes those interfaces through shift registers for timing analysis.

The data cache uses 16-byte lines, eight data banks, separate load and
committed-store request ports, one writeback/refill engine, and one shared reply
port. It can probe a load on admission while a different index is refilling.
A probe that conflicts with an older store returns to the scheduler.
The core generator uses the validated single-issue configuration from
`lizard_perf`, with 16 ROB entries, 45 physical registers, four speculation
checkpoints, a 512-entry BTB, oldest-ready writeback, and buffered load forwarding.

## Generate the core RTL

Use Python 2.7 and the Cornell PyMTL checkout at
`4a96738724b007cbd684753aed0ac3de5b5dbebb`, with the repository and PyMTL
on `PYTHONPATH`. Run from the repository root, with `PYMTL_SRC` pointing
to that checkout.

```bash
mkdir -p build/ti375
PYTHONHASHSEED=0 PYTHONPATH="$PWD:$PYMTL_SRC${PYTHONPATH:+:$PYTHONPATH}" \
  python2 fpga/ti375/gen_rtl.py --out build/ti375/proc.sv
```

The checked generator inserts the Ti375 split request wiring into the translated
core and retains the core's load tags and shared receive path. Generated RTL
stays in the build directory.

## Run the timing flow

Set `EFINITY_INSTALL` to the root of the Efinity installation. The qualified build
used Efinity 2026.2.305. Seed 7 and a 150 MHz clock constraint are the defaults.

```bash
source "$EFINITY_INSTALL/bin/setup.sh"
"$EFINITY_HOME/bin/python3" fpga/ti375/build_efinity.py \
  --proc build/ti375/proc.sv --out build/ti375/efinity
```

Read `lizard_ti375_timing.timing.rpt` and `lizard_ti375_timing.place.rpt` in
`build/ti375/efinity/outflow` for setup and hold slack, Fmax, and utilization.
These reports cover the core and caches in the timing harness. Board memory and
display integration is outside this harness.

## Run the directed cache test

```bash
mkdir -p build/ti375
verilator --binary --timing --assert -Wno-fatal --top-module cache_test \
  --Mdir "$PWD/build/ti375/cache-test" \
  fpga/ti375/lizard_dcache.sv fpga/ti375/cache_test.sv
build/ti375/cache-test/Vcache_test
```

To exercise Efinity's RAM model, add `-DLIZARD_EFX_BANKS` and
`"$EFINITY_INSTALL/sim_models/verilog/efx_ram10.v"` to the Verilator command.
The test covers byte forwarding, overlapping requests, reply backpressure,
local alignment faults, and fence writeback.
