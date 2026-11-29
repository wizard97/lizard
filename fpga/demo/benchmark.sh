#!/usr/bin/env bash
set -euo pipefail
doom_dir=$(cd -- "${1:?Supply the pinned PureDOOM checkout}" && pwd)
cd -- "$(dirname -- "$0")"
root=$PWD
riscv=${RISCV_PREFIX:-riscv64-unknown-elf-}
mkdir -p build/{silent,smoke}
./prepare_core.sh
python3 -E expose_profile.py build/frontend.sv lizard_cached.sv build

printf '%s  %s\n' f0cefca49926d00903cf57551d901abe "$doom_dir/doom1.wad" | md5sum --check
python3 -E prepare_puredoom.py "$doom_dir/PureDOOM.h" build/silent/PureDOOM.h
flags=(-O2 -g -std=gnu11 -fsigned-char -fwrapv -fno-strict-aliasing)
"${CC:-cc}" "${flags[@]}" -Ibuild/silent -DHOST_REFERENCE doom_guest.c -o build/reference
build/reference "$doom_dir/doom1.wad" 4 >build/reference.log
"${riscv}gcc" "${flags[@]}" -march=rv64im_zicsr_zifencei -mabi=lp64 -mstrict-align \
    -ffreestanding -fno-tree-loop-distribute-patterns -nostdlib -DWAD_WORD_IO -Ibuild/silent \
    -T memory.ld start.S doom_guest.c freestanding.c -lgcc -o build/doom.elf
"${riscv}objcopy" -O binary build/doom.elf build/doom.bin

for test in redirect-smoke data_smoke framebuffer_smoke; do
    out="build/smoke/${test//_/-}"
    "${riscv}as" -march=rv64im_zicsr_zifencei "$test.S" -o "$out.o"
    "${riscv}ld" -Ttext=0x200 "$out.o" -o "$out.elf"
    "${riscv}objcopy" -O binary "$out.elf" "$out.bin"
done
out=build/smoke/cache-16
"${riscv}as" -march=rv64im_zicsr_zifencei --defsym CACHE_BYTES=16384 cache_smoke.S -o "$out.o"
"${riscv}ld" -Ttext=0x200 "$out.o" -o "$out.elf"
"${riscv}objcopy" -O binary "$out.elf" "$out.bin"
for btb in 5 6 7; do
    out="build/smoke/btb-$btb"
    env -u PYTHONPATH -u PYTHONHOME verilator --binary --timing -Wno-fatal -j "${JOBS:-2}" --top-module btb_tb \
        --Mdir "$root/$out" "-GINDEX_BITS=$btb" lizard_btb.sv btb_tb.sv >"$out-build.log" 2>&1
    "$out/Vbtb_tb" | tee "$out.log"
done

out=build/b64-i16
mkdir -p "$out"
env -u PYTHONPATH -u PYTHONHOME verilator --cc --exe --build -j "${JOBS:-2}" --top-module lizard_cached -Wno-fatal \
    -O3 --x-assign fast --x-initial fast -CFLAGS '-O3' --Mdir "$root/$out/obj" \
    build/probed-core.sv lizard_icache.sv lizard_dcache.sv lizard_btb.sv build/probed-cache-top.sv \
    "$root/benchmark.cpp" >"$out/sim-build.log" 2>&1
simulator="$out/obj/Vlizard_cached"
for test in redirect-smoke data-smoke cache-16; do
    "$simulator" "build/smoke/$test.bin" "$doom_dir/doom1.wad" 2 30000 \
        >"$out/$test.csv" 2>"$out/$test.log"
    printf 'PASS: %s\n' "$test"
done
"$simulator" build/smoke/framebuffer-smoke.bin "$doom_dir/doom1.wad" \
    2 1000000 --report-backing-ram >build/smoke/framebuffer.csv 2>build/smoke/framebuffer.log
python3 -E verify_framebuffer.py build/smoke/framebuffer.csv build/smoke/framebuffer.log
"$simulator" build/doom.bin "$doom_dir/doom1.wad" 4 "${MAX_CYCLES:-900000000}" \
    >"$out/doom.csv" 2>"$out/doom.log"
python3 -E verify_doom.py "$out/doom.csv" build/reference.log
