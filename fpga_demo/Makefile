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
	    --seed "$(or $(SEED),23)" --threads "$(THREADS)"
