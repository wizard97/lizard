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
SPLIT_DATA_PORTS ?= 0
ifeq ($(SPLIT_DATA_PORTS),1)
DATA_PORT_ARGS := --split-data-ports
DATA_PORT_RTL_FLAGS := -DLIZARD_SPLIT_DATA_PORTS
else ifneq ($(SPLIT_DATA_PORTS),0)
$(error SPLIT_DATA_PORTS must be 0 or 1)
endif
ifeq ($(PROFILE),baseline)
CPU_ARGS ?= --predictor gshare-precompute --fast-btb-bits 8 --direction-bits 8 --history-bits 2 --history-capture-bits 5 --late-btb-bits 8 --ras-mode early-bram --store-load-forwarding
PERIOD_NS ?= 6.239
ICACHE_WAYS ?= 4
ICACHE_LINE_BITS ?= 6
LINE_TRANSFERS ?= 1
SEED ?= $(if $(filter 1,$(LINE_TRANSFERS)),23,7)
ICACHE_INDEX ?= 11
else
CPU_ARGS ?=
PERIOD_NS ?= 6.66666666667
endif
ICACHE_INDEX ?= $(if $(filter doom32,$(PROFILE)),11,10)
ICACHE_WAYS ?= 1
ICACHE_LINE_BITS ?= 4
DCACHE_INDEX ?= 11
LINE_TRANSFERS ?= 0
ifeq ($(LINE_TRANSFERS),1)
ifneq ($(ICACHE_WAYS)/$(ICACHE_LINE_BITS),4/6)
$(error LINE_TRANSFERS=1 requires ICACHE_WAYS=4 and ICACHE_LINE_BITS=6)
endif
LINE_RTL := ../common/lizard_line_port.sv
LINE_SMOKE := sim-line-port
CORE_CACHE_FLAGS := -DLIZARD_DCACHE_LINE_BITS=6
endif
SEED ?= 7
EFINITY_PYTHON ?= $(EFINITY_HOME)/bin/python3
TOP := lizard_ti375_timing
ifeq ($(ICACHE_WAYS),4)
ICACHE_RTL := ../common/lizard_icache_associative.sv
ICACHE_FLAGS := -DLIZARD_ICACHE_LINE_BITS=$(ICACHE_LINE_BITS)
ICACHE_SMOKE := sim-icache
else ifeq ($(ICACHE_WAYS),1)
ICACHE_RTL := lizard_icache.sv
else
$(error ICACHE_WAYS must be 1 or 4)
endif
CORE := $(OUT)/proc.sv lizard_cached.sv lizard_dcache.sv $(ICACHE_RTL)
RAM_MODEL := $(EFINITY_HOME)/sim_models/verilog/efx_ram10.v
CPU_SRC := $(shell find $(ROOT)/lizard -name '*.py')

.PHONY: rtl bitstream sim sim-icache sim-cache sim-bram sim-line-port FORCE
rtl: $(OUT)/proc.sv

$(OUT):
	mkdir -p "$@"

$(OUT)/configuration: FORCE | $(OUT)
	@printf '%s\n' '$(PROFILE)|$(CPU_ARGS)|$(SPLIT_DATA_PORTS)|$(ICACHE_INDEX)|$(DCACHE_INDEX)|$(PERIOD_NS)|$(SEED)|$(EFINITY_THREADS)|$(ICACHE_WAYS)|$(ICACHE_LINE_BITS)|$(LINE_TRANSFERS)' > "$@.tmp"
	@cmp -s "$@.tmp" "$@" && rm "$@.tmp" || mv "$@.tmp" "$@"

$(OUT)/proc.sv: gen_rtl.py ../predictor_ram.py ../rtl_ports.py $(CPU_SRC) $(OUT)/configuration | $(OUT)
	env -u PYTHONHOME PYTHONHASHSEED=0 PYTHONPATH="$(ROOT)$${PYTHONPATH:+:$$PYTHONPATH}" \
		$(PYTHON2) gen_rtl.py --out "$@" --profile "$(PROFILE)" $(CPU_ARGS) $(DATA_PORT_ARGS)

$(OUT)/efinity/outflow/$(TOP).hex: $(CORE) $(LINE_RTL) $(TOP).sv build_efinity.py Makefile
	test -x "$(EFINITY_PYTHON)"
	env -u PYTHONPATH "$(EFINITY_PYTHON)" build_efinity.py --proc "$<" --out "$(OUT)/efinity" \
		--icache-index "$(ICACHE_INDEX)" --dcache-index "$(DCACHE_INDEX)" \
		--icache-ways "$(ICACHE_WAYS)" --icache-line-bits "$(ICACHE_LINE_BITS)" \
		--period-ns "$(PERIOD_NS)" --seed "$(SEED)" --threads "$(EFINITY_THREADS)" \
		$(if $(filter 1,$(LINE_TRANSFERS)),--line-transfers)

bitstream: $(OUT)/efinity/outflow/$(TOP).hex

$(OUT)/core-sim/Vcore_test: core_test.sv $(CORE) Makefile
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal -Wno-USEBEFOREDECL -DLIZARD_NATIVE $(ICACHE_FLAGS) $(CORE_CACHE_FLAGS) $(DATA_PORT_RTL_FLAGS) --top-module core_test \
		-GICACHE_INDEX_BITS="$(ICACHE_INDEX)" -GDCACHE_INDEX_BITS="$(DCACHE_INDEX)" \
		--Mdir "$(OUT)/core-sim" $(CORE) core_test.sv

sim: $(OUT)/core-sim/Vcore_test sim-cache $(ICACHE_SMOKE) $(LINE_SMOKE)
	"$(OUT)/core-sim/Vcore_test"

$(OUT)/icache-sim/Vicache_test: ../common/lizard_icache_associative.sv icache_test.sv $(OUT)/configuration
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal -DLIZARD_ICACHE_LINE_BITS=$(ICACHE_LINE_BITS) --top-module icache_test \
		-GICACHE_INDEX_BITS=$(ICACHE_INDEX) --Mdir "$(OUT)/icache-sim" $< icache_test.sv

sim-icache: $(OUT)/icache-sim/Vicache_test
	"$<"

$(OUT)/cache-sim/Vcache_test: lizard_dcache.sv cache_test.sv Makefile $(OUT)/configuration | $(OUT)
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal $(CORE_CACHE_FLAGS) --top-module cache_test --Mdir "$(OUT)/cache-sim" $< cache_test.sv

sim-cache: $(OUT)/cache-sim/Vcache_test
	"$<"

sim-bram: | $(OUT)
	test -f "$(RAM_MODEL)"
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-Wno-fatal -DLIZARD_EFX_BANKS $(CORE_CACHE_FLAGS) --top-module cache_test --Mdir "$(OUT)/bram-sim" \
		lizard_dcache.sv cache_test.sv "$(RAM_MODEL)"
	"$(OUT)/bram-sim/Vcache_test"


$(OUT)/line-port/Vlizard_line_port_test: ../common/lizard_line_port.sv ../common/lizard_line_port_test.sv | $(OUT)
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
	    --top-module lizard_line_port_test --Mdir "$(OUT)/line-port" $^

sim-line-port: $(OUT)/line-port/Vlizard_line_port_test
	"$<"
