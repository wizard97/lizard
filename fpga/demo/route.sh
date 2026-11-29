#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
btb=${1:-6}
icache=${2:-10}
default_seed=2
if [[ "$btb:$icache" == 6:10 ]]; then
    default_seed=3
fi
seed=${SEED:-$default_seed}
if [[ ! "$btb" =~ ^[5-7]$ || ! "$icache" =~ ^(8|9|10|11)$ ]]; then
    printf 'Supply BTB index bits (5, 6, or 7) and I-cache index bits (8 through 11).\n' >&2
    exit 2
fi
./prepare_core.sh
out="build/b$((1<<btb))-i$((1<<(icache-6)))/route"
dest="$out/seed$seed"
mkdir -p "$dest"
rtl=(build/frontend.sv lizard_icache.sv lizard_dcache.sv lizard_btb.sv lizard_cached.sv lizard_i9_cached.sv)
env -u PYTHONPATH -u PYTHONHOME verilator --binary --timing -Wno-fatal -j "${JOBS:-4}" --top-module board_smoke_tb \
    --Mdir "$PWD/$out/board-obj" "-GBTB_INDEX_BITS=$btb" "-GICACHE_INDEX_BITS=$icache" \
    "${rtl[@]}" board_smoke_tb.sv >"$out/board-smoke-build.log" 2>&1
"$out/board-obj/Vboard_smoke_tb" | tee "$out/board-smoke.log"
yosys -Q -l "$out/synth.log" \
    -p "read_verilog -sv ${rtl[*]}; chparam -set BTB_INDEX_BITS $btb -set ICACHE_INDEX_BITS $icache lizard_i9_cached; synth_ecp5 -top lizard_i9_cached -json $out/mapped.json" \
    >"$out/synth-console.log" 2>&1
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 25 --seed "$seed" --threads 2 \
    --parallel-refine --router router2 --lpf board.lpf --json "$out/mapped.json" \
    --textcfg "$dest/routed.config" --report "$dest/timing.json" --log "$dest/pnr.log" \
    >"$dest/pnr-console.log" 2>&1
ecppack --compress "$dest/routed.config" "$dest/lizard_i9_frontend_smoke.bit"
