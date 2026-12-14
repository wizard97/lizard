# Use each checkout's PyMTL source, with tool installations supplied explicitly.
DEMO := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
REPO := $(abspath $(DEMO)/..)
OUT ?= $(REPO)/build/fpga
BUILD_ROOT := $(abspath $(OUT))
CORE_RTL_DIR := $(BUILD_ROOT)/core
CORE_PROFILE := fpga-small
PYTHON2 ?= python2
PYTHON3 ?= python3
PYMTL_SRC ?=
PYMTL_DEPS ?=
YOSYS ?= yosys
NEXTPNR ?= nextpnr-ecp5
ECPPACK ?= ecppack
SEED ?=
THREADS ?= 2
EFINITY_PYTHON ?= $(EFINITY_HOME)/bin/python3

.PHONY: generate generate-ti375 i9 ti375

generate-ti375: CORE_RTL_DIR := $(BUILD_ROOT)/ti375/core
generate-ti375: CORE_PROFILE := fpga-large
generate generate-ti375:
	@test -n "$(PYMTL_SRC)" || { echo "Set PYMTL_SRC to the pinned Cornell PyMTL checkout."; exit 1; }
	mkdir -p "$(CORE_RTL_DIR)"
	cd "$(CORE_RTL_DIR)" && \
	    env -u PYTHONHOME PYTHONNOUSERSITE=1 PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 \
	    XDG_CONFIG_HOME="$(CORE_RTL_DIR)/config" PYTHONPATH="$(REPO):$(PYMTL_SRC):$(PYMTL_DEPS)" \
	    "$(PYTHON2)" "$(DEMO)/common/gen_rtl.py" \
	    --profile "$(CORE_PROFILE)" $(CORE_RTL_FLAGS)
	"$(PYTHON3)" "$(DEMO)/common/normalize_ports.py" "$(CORE_RTL_DIR)/proc.sv"

i9: generate
	mkdir -p "$(BUILD_ROOT)/i9/config"
	cd "$(BUILD_ROOT)/i9" && \
	    XDG_CONFIG_HOME="$(BUILD_ROOT)/i9/config" "$(YOSYS)" -Q -T -l synth.log -p 'read_verilog -sv $(BUILD_ROOT)/core/proc.sv $(DEMO)/common/lizard_uncached.sv $(DEMO)/ecp5/lizard_i9_dram.sv $(DEMO)/ecp5/i9_sdram.sv $(DEMO)/ecp5/i9_pll_40.v; synth_ecp5 -top lizard_i9_dram -json mapped.json; check -assert'
	cd "$(BUILD_ROOT)/i9" && \
	    XDG_CONFIG_HOME="$(BUILD_ROOT)/i9/config" "$(NEXTPNR)" --45k --package CABGA381 --speed 6 --freq 40 \
	        --seed "$(or $(SEED),11)" --threads "$(THREADS)" --router router1 \
	        --placer-heap-timingweight 45 --timing-allow-fail \
	        --lpf "$(DEMO)/ecp5/board.lpf" --json mapped.json \
	        --textcfg routed.config --report timing.json --log route.log
	XDG_CONFIG_HOME="$(BUILD_ROOT)/i9/config" "$(ECPPACK)" --compress "$(BUILD_ROOT)/i9/routed.config" "$(BUILD_ROOT)/i9/lizard_i9_dram.bit"

ti375: generate-ti375
	@test -n "$(EFINITY_HOME)" || { echo "Source the pinned Efinity bin/setup.sh."; exit 1; }
	"$(EFINITY_PYTHON)" "$(DEMO)/ti375/build_efinity.py" \
	    --proc "$(BUILD_ROOT)/ti375/core/proc.sv" --out "$(BUILD_ROOT)/ti375" \
	    --seed "$(or $(SEED),37)" --threads "$(THREADS)"

# Cached processor profiles use the same predictor pipeline on both boards.
CACHED_PREDICTOR := --rob 16 --predictor pipelined-precomputed-targets \
    --jump-target-bits 8 --ras-bram --parallel-btb --split-branch-resolution \
    --direction-predictor hashed-perceptron --perceptron-lookahead \
    --perceptron-weight-bits 7 --perceptron-threshold 16
I9_CACHED := --profile fpga-small --mem-issue 4 --prioritize-store-addresses \
    --alu-issue-time-wakeup --buffered-load-forwarding --oldest-ready-writeback \
    --pregs 48 --spec 2 --fast-btb-bits 6 --perceptron-index-bits 7 \
    --perceptron-histories 0,6,20 --predictor-block-ram
TI375_CACHED := --profile fpga-large --pregs 45 --spec 4 --btb-bits 9 \
    --fast-btb-bits 7 --perceptron-index-bits 9 --perceptron-histories 0,4,8,12,20,32,48,64

.PHONY: cached-i9 cached-ti375 cached-ti375-wide
cached-i9: CPU_FLAGS := $(I9_CACHED)
cached-i9: CACHE_FLAGS := i9
# RAM10 has a 512 x 20 mode. The two-bit BTB counters already fit one narrow lane.
cached-ti375 cached-ti375-wide: CPU_FLAGS := $(TI375_CACHED) --predictor-lane-bits 20 \
    --predictor-narrow-bits 2
cached-ti375-wide: CPU_FLAGS += --gate-predictor-forward-data
cached-ti375: DATA_BITS := 23
cached-ti375-wide: DATA_BITS := 25
cached-ti375 cached-ti375-wide: CACHE_FLAGS = ti375 --no-hints --data-address-bits $(DATA_BITS)
cached-i9 cached-ti375 cached-ti375-wide: DIR = $(BUILD_ROOT)/$@
cached-i9 cached-ti375 cached-ti375-wide:
	@test -n "$(PYMTL_SRC)" || { echo "Set PYMTL_SRC to the pinned Cornell PyMTL checkout."; exit 1; }
	mkdir -p "$(DIR)"
	cd "$(DIR)" && unset PYTHONHOME && export PYTHONNOUSERSITE=1 PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 \
	    XDG_CONFIG_HOME="$(DIR)/config" PYTHONPATH="$(REPO):$(PYMTL_SRC):$(PYMTL_DEPS)" && \
	    "$(PYTHON2)" "$(DEMO)/common/gen_rtl.py" $(CPU_FLAGS) $(CACHED_PREDICTOR) && \
	    "$(PYTHON2)" -m fpga_demo.gen_cache $(CACHE_FLAGS) > caches.sv
	"$(PYTHON3)" "$(DEMO)/common/normalize_ports.py" "$(DIR)/proc.sv"
	{ $(if $(DATA_BITS),echo '`define LIZARD_LINE_ADDR_BITS $(DATA_BITS)';) \
	    cat "$(DEMO)/common/lizard_cached.sv"; \
	    $(if $(DATA_BITS),echo '`undef LIZARD_LINE_ADDR_BITS';) } > "$(DIR)/lizard_cached.sv"

VERILATOR ?= verilator
RISCV_PREFIX ?= riscv64-unknown-elf-
RISCV_ARCH ?= rv64im_zicsr_zifencei
SOC_TESTS := check-cached-i9 check-cached-ti375 check-cached-ti375-wide
.PHONY: check-cached $(SOC_TESTS)
check-cached: $(SOC_TESTS)
check-cached-ti375: SIM_FLAGS := -DTEST_LINE_BITS=23
check-cached-ti375-wide: SIM_FLAGS := -DTEST_LINE_BITS=25 -DWIDE_RAM
$(SOC_TESTS): check-%: %
	cd "$(BUILD_ROOT)/$*" && \
	    $(RISCV_PREFIX)gcc -nostdlib -march=$(RISCV_ARCH) -mabi=lp64 \
	        -Wl,-Ttext=0x200,--no-relax $(SIM_FLAGS) "$(DEMO)/tests/cached_soc.S" -o program.elf && \
	    $(RISCV_PREFIX)objcopy -j .text -O verilog program.elf program.hex && \
	    $(VERILATOR) --binary --timing --assert -j $(THREADS) -Wno-fatal -Wno-USEBEFOREDECL -Werror-IMPLICIT \
	        $(SIM_FLAGS) -I"$(DEMO)/tests" --top-module cached_soc_tb \
	        proc.sv caches.sv lizard_cached.sv "$(DEMO)/tests/cached_soc_tb.sv" && \
	    obj_dir/Vcached_soc_tb
