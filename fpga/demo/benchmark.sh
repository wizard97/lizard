#!/usr/bin/env bash
set -euo pipefail
doom_dir=$(cd -- "${1:?Supply the pinned PureDOOM checkout}" && pwd)
shift
variants=("$@")
if (( ${#variants[@]} == 0 )); then variants=(legacy); fi
cd -- "$(dirname -- "$0")"
root=$PWD
riscv=${RISCV_PREFIX:-riscv64-unknown-elf-}
mkdir -p build/{silent,smoke}
./prepare_core.sh

printf '%s  %s\n' f0cefca49926d00903cf57551d901abe "$doom_dir/doom1.wad" | md5sum --check
python3 -E prepare_puredoom.py "$doom_dir/PureDOOM.h" build/silent/PureDOOM.h
flags=(-O2 -g -std=gnu11 -fsigned-char -fwrapv -fno-strict-aliasing)
"${CC:-cc}" "${flags[@]}" -Ibuild/silent -DHOST_REFERENCE doom_guest.c -o build/reference
build/reference "$doom_dir/doom1.wad" 4 >build/reference.log
"${riscv}gcc" "${flags[@]}" -march=rv64im_zicsr_zifencei -mabi=lp64 -mstrict-align \
    -ffreestanding -fno-tree-loop-distribute-patterns -nostdlib -DWAD_WORD_IO -Ibuild/silent \
    -T memory.ld start.S doom_guest.c freestanding.c -lgcc -o build/doom.elf
"${riscv}objcopy" -O binary build/doom.elf build/doom.bin

python3 -E arithmetic_vectors.py >build/smoke/arith-smoke.S
for test in redirect-smoke data_smoke framebuffer_smoke squash-smoke build/smoke/arith-smoke; do
    name=${test##*/}
    out="build/smoke/${name//_/-}"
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

for variant in "${variants[@]}"; do
    case "$variant" in
        legacy) stages=0; out=build/b64-i16 ;;
        control) stages=4; out=build/m-fast/control/sim ;;
        m1d16) stages=1; out=build/m-fast/m1d16/sim ;;
        m2d16) stages=2; out=build/m-fast/m2d16/sim ;;
        *) printf 'Choose legacy, control, m1d16, or m2d16.\n' >&2; exit 2 ;;
    esac
    mkdir -p "$out"
    rtl=build/frontend.sv
    clock_mhz=25
    regular_slots=8
    settings=()
    tests=(redirect-smoke data-smoke cache-16)
    if (( stages != 0 )); then
        rtl="$out/frontend.sv"
        clock_mhz=30
        regular_slots=6
        settings=("-GDATA_PIPE=2'd1" -GDCACHE_INDEX_BITS=9 -Wno-USEBEFOREDECL)
        tests+=(squash-smoke arith-smoke)
        python3 -E prepare_short_m.py build/frontend.sv "$rtl" --multiply-stages "$stages"
    fi
    if (( stages == 1 || stages == 2 )); then
        env -u PYTHONPATH -u PYTHONHOME verilator --binary --timing -Wno-fatal -j "${JOBS:-2}" \
            --top-module lizard_fast_m_tb "-GMUL_STAGES=$stages" --Mdir "$root/$out/unit-obj" \
            build/frontend.sv lizard_fast_m.sv lizard_fast_m_tb.sv >"$out/unit-build.log" 2>&1
        "$out/unit-obj/Vlizard_fast_m_tb" >"$out/unit.log"
        head -1 "$out/unit.log"
    fi
    python3 -E expose_profile.py "$rtl" lizard_cached.sv "$out" --regular-slots "$regular_slots"
    env -u PYTHONPATH -u PYTHONHOME verilator --cc --exe --build -j "${JOBS:-2}" \
        --top-module lizard_cached -Wno-fatal "${settings[@]}" \
        -O3 --x-assign fast --x-initial fast -CFLAGS '-O3' --Mdir "$root/$out/obj" \
        "$out/probed-core.sv" lizard_icache.sv lizard_dcache.sv lizard_btb.sv "$out/probed-cache-top.sv" \
        "$root/benchmark.cpp" >"$out/sim-build.log" 2>&1
    simulator="$out/obj/Vlizard_cached"
    for test in "${tests[@]}"; do
        "$simulator" "build/smoke/$test.bin" "$doom_dir/doom1.wad" 2 2000000 \
            >"$out/$test.csv" 2>"$out/$test.log"
        printf 'PASS: %s %s\n' "$variant" "$test"
    done
    "$simulator" build/smoke/framebuffer-smoke.bin "$doom_dir/doom1.wad" \
        2 1000000 --report-backing-ram >"$out/framebuffer.csv" 2>"$out/framebuffer.log"
    python3 -E verify_framebuffer.py "$out/framebuffer.csv" "$out/framebuffer.log"
    "$simulator" build/doom.bin "$doom_dir/doom1.wad" 4 "${MAX_CYCLES:-900000000}" \
        >"$out/doom.csv" 2>"$out/doom.log"
    python3 -E verify_doom.py "$out/doom.csv" build/reference.log --clock-mhz "$clock_mhz"
done
