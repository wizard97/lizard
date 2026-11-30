#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
demo=$PWD
repo=$(cd ../.. && pwd)
mkdir -p build
(
    cd build
    export PYTHONPATH="$repo${PYTHONPATH:+:$PYTHONPATH}"
    PYTHONHASHSEED=0 "${PYTHON2:-python2}" "$demo/gen_rtl.py" --issue 8 --mem-issue 4 --rob 16 --pregs 48
)
python3 -E prepare_rtl.py build/proc.sv build/core-cache-board.sv
python3 -E nb_core.py build/core-cache-board.sv build/core2-ff.sv --load-slots 2
python3 -E distributed_preg.py build/core2-ff.sv build/core2.sv
python3 -E attach_btb.py build/core2.sv build/frontend.sv
