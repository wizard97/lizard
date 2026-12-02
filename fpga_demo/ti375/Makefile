SHELL := /bin/bash
.DELETE_ON_ERROR:
.DEFAULT_GOAL := bitstream

ROOT := $(abspath ../..)
BUILD ?= build
OUT := $(abspath $(BUILD))
PYTHON2 ?= python2
VERILATOR ?= verilator
JOBS ?= 2
EFINITY_THREADS ?= 4
PROFILE ?= baseline
ifeq ($(PROFILE),baseline)
CPU_ARGS ?= --predictor gshare-precompute --fast-btb-bits 8 --direction-bits 8 --history-bits 2 --history-capture-bits 5 --late-btb-bits 8 --ras-mode early-bram
PERIOD_NS ?= 6.49350649351
else
CPU_ARGS ?=
PERIOD_NS ?= 6.66666666667
endif
ICACHE_INDEX ?= $(if $(filter doom32,$(PROFILE)),11,10)
DCACHE_INDEX ?= 11
SEED ?= 7
EFINITY_PYTHON ?= $(EFINITY_HOME)/bin/python3
TOP := lizard_ti375_timing
CORE := $(OUT)/proc.sv lizard_cached.sv lizard_dcache.sv lizard_icache.sv
RAM_MODEL := $(EFINITY_HOME)/sim_models/verilog/efx_ram10.v
CPU_SRC := $(shell find $(ROOT)/lizard -name '*.py')

.PHONY: rtl bitstream sim sim-cache sim-bram FORCE
rtl: $(OUT)/proc.sv

$(OUT):
	mkdir -p "$@"

$(OUT)/configuration: FORCE | $(OUT)
	@printf '%s\n' '$(PROFILE)|$(CPU_ARGS)|$(ICACHE_INDEX)|$(DCACHE_INDEX)|$(PERIOD_NS)|$(SEED)|$(EFINITY_THREADS)' > "$@.tmp"
	@cmp -s "$@.tmp" "$@" && rm "$@.tmp" || mv "$@.tmp" "$@"

$(OUT)/proc.sv: gen_rtl.py ../predictor_ram.py ../rtl_ports.py $(CPU_SRC) $(OUT)/configuration | $(OUT)
	env -u PYTHONHOME PYTHONHASHSEED=0 PYTHONPATH="$(ROOT)$${PYTHONPATH:+:$$PYTHONPATH}" \
		$(PYTHON2) gen_rtl.py --out "$@" --profile "$(PROFILE)" $(CPU_ARGS)

$(OUT)/efinity/outflow/$(TOP).hex: $(CORE) $(TOP).sv build_efinity.py Makefile
	test -x "$(EFINITY_PYTHON)"
	env -u PYTHONPATH "$(EFINITY_PYTHON)" build_efinity.py --proc "$<" --out "$(OUT)/efinity" \
		--icache-index "$(ICACHE_INDEX)" --dcache-index "$(DCACHE_INDEX)" \
		--period-ns "$(PERIOD_NS)" --seed "$(SEED)" --threads "$(EFINITY_THREADS)"

bitstream: $(OUT)/efinity/outflow/$(TOP).hex

$(OUT)/core-sim/Vcore_test: core_test.sv $(CORE) Makefile
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal -Wno-USEBEFOREDECL -DLIZARD_NATIVE --top-module core_test \
		-GICACHE_INDEX_BITS="$(ICACHE_INDEX)" -GDCACHE_INDEX_BITS="$(DCACHE_INDEX)" \
		--Mdir "$(OUT)/core-sim" $(CORE) core_test.sv

sim: $(OUT)/core-sim/Vcore_test sim-cache
	"$(OUT)/core-sim/Vcore_test"

$(OUT)/cache-sim/Vcache_test: lizard_dcache.sv cache_test.sv Makefile | $(OUT)
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal --top-module cache_test --Mdir "$(OUT)/cache-sim" $< cache_test.sv

sim-cache: $(OUT)/cache-sim/Vcache_test
	"$<"

sim-bram: | $(OUT)
	test -f "$(RAM_MODEL)"
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal -DLIZARD_EFX_BANKS --top-module cache_test --Mdir "$(OUT)/bram-sim" \
		lizard_dcache.sv cache_test.sv "$(RAM_MODEL)"
	"$(OUT)/bram-sim/Vcache_test"
