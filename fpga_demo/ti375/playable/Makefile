SHELL := /bin/bash
.DEFAULT_GOAL := bitstream

BUILD ?= build
OUT := $(abspath $(BUILD))
DOOM_SRC ?=
WAD ?= $(if $(DOOM_SRC),$(DOOM_SRC)/doom1.wad)
EFINITY_PYTHON ?= $(EFINITY_HOME)/bin/python3
PYTHON2 ?= python2
VERILATOR ?= verilator
RISCV_GCC ?= riscv64-unknown-elf-gcc
RISCV_OBJCOPY ?= riscv64-unknown-elf-objcopy
DCACHE_WAYS ?= 2
DIRECTION_PREDICTOR ?= hashed-perceptron
SPLIT_DATA_PORTS ?= $(if $(and $(filter 2,$(DCACHE_WAYS)),$(filter hashed-perceptron,$(DIRECTION_PREDICTOR))),1,0)
ifeq ($(SPLIT_DATA_PORTS),1)
DATA_PORT_RTL_FLAGS := -DLIZARD_SPLIT_DATA_PORTS
else ifneq ($(SPLIT_DATA_PORTS),0)
$(error SPLIT_DATA_PORTS must be 0 or 1)
endif
CACHE_MODE ?= $(if $(filter 2,$(DCACHE_WAYS)),two-miss,baseline)
ifneq ($(filter $(CACHE_MODE),baseline stream wb two-miss),$(CACHE_MODE))
$(error CACHE_MODE must be baseline, stream, wb, or two-miss)
endif
ifneq ($(CACHE_MODE),baseline)
CACHE_BUILD_ARGS += --stream-dcache
CACHE_RTL_FLAGS += -DLIZARD_DCACHE_STREAM
endif
ifneq ($(filter $(CACHE_MODE),wb two-miss),)
CACHE_BUILD_ARGS += --writeback-queue
CACHE_RTL_FLAGS += -DLIZARD_DCACHE_WB_QUEUE
CACHE_CPP_FLAGS += -DCACHE_WB_QUEUE
endif
ifeq ($(CACHE_MODE),two-miss)
CACHE_BUILD_ARGS += --second-miss-slot
CACHE_RTL_FLAGS += -DLIZARD_DCACHE_MISS_SLOT
CACHE_CPP_FLAGS += -DCACHE_SECOND_MISS
endif
MAP_THREADS ?= $(if $(filter 2,$(DCACHE_WAYS)),4,6)
ifeq ($(DCACHE_WAYS),2)
PERCEPTRON_INDEX_BITS ?= 9
PERCEPTRON_WEIGHT_BITS ?= 7
PERCEPTRON_HISTORIES ?= 0,4,8,12,20,32,48,64
PERCEPTRON_THRESHOLD ?= 16
PERCEPTRON_LOOKAHEAD ?= decode
PREDICTOR_ARGS = --direction-predictor $(DIRECTION_PREDICTOR)
ifeq ($(DIRECTION_PREDICTOR),hashed-perceptron)
LOAD_HINT_ARGS := $(if $(filter 1,$(SPLIT_DATA_PORTS)),--speculative-load-wakeup --equal-load-wakeup-priority)
ROUTE_THREADS ?= 4
ifneq ($(LOAD_HINT_ARGS),)
BOARD_MHZ ?= 165
ifeq ($(BOARD_MHZ),165)
SEED ?= 13
ROUTE_PERIOD_NS ?= 5.985
else
SEED ?= 53
endif
SIGNOFF_MHZ ?= $(if $(filter 163,$(BOARD_MHZ)),165,$(BOARD_MHZ))
else
BOARD_MHZ ?= 163
SEED ?= 59
endif
FAST_BTB_BRAM ?= 1
PREDICTOR_ARGS += --perceptron-index-bits $(PERCEPTRON_INDEX_BITS) \
                  --perceptron-weight-bits $(PERCEPTRON_WEIGHT_BITS) \
                  --perceptron-histories $(PERCEPTRON_HISTORIES) \
                  --perceptron-threshold $(PERCEPTRON_THRESHOLD) \
                  $(if $(filter 1,$(FAST_BTB_BRAM)),--perceptron-lookahead $(PERCEPTRON_LOOKAHEAD))
else ifeq ($(DIRECTION_PREDICTOR),gshare)
SEED ?= 13
ROUTE_THREADS ?= 4
endif
CPU_ARGS ?= --predictor gshare-precompute --fast-btb-bits 7 --late-btb-bits 8 \
            --direction-bits 12 --history-bits 12 --history-capture-bits 5 \
            --ras-depth 4 --ras-mode early-bram --store-load-forwarding \
            --oldest-ready-memory-slot --dual-retire $(PREDICTOR_ARGS) $(LOAD_HINT_ARGS)
RTL_ARGS = CPU_ARGS="$(CPU_ARGS)"
endif
ifeq ($(FAST_BTB_BRAM),1)
RTL_ARGS = CPU_ARGS="$(CPU_ARGS) --fast-btb-bram"
endif
CORE_RTL_FLAGS = $(if $(filter --dual-retire,$(CPU_ARGS)),-DLIZARD_DUAL_RETIRE) \
                 $(if $(filter --speculative-load-wakeup,$(CPU_ARGS)),-DLIZARD_SPECULATIVE_LOAD_WAKEUP)
ROUTE_THREADS ?= 5
BOARD_MHZ ?= 160
SIGNOFF_MHZ ?= $(BOARD_MHZ)
JOBS ?= 4

CORE := $(OUT)/core/proc.sv
GUEST := $(OUT)/guest/game.bin
CACHE_RTL := ../lizard_cached.sv ../lizard_dcache.sv ../../common/lizard_icache_associative.sv ../../common/lizard_line_port.sv

.PHONY: rtl guest bitstream sim cache-check
rtl:
	$(MAKE) -C .. rtl PROFILE=baseline BUILD="$(OUT)/core" PYTHON2="$(PYTHON2)" \
		SPLIT_DATA_PORTS="$(SPLIT_DATA_PORTS)" $(RTL_ARGS)

guest:
	test -n "$(DOOM_SRC)" && test -f "$(WAD)"
	$(MAKE) -C ../../ecp5 OUT="$(OUT)/guest" DOOM_SRC="$(DOOM_SRC)" \
		RISCV_GCC="$(RISCV_GCC)" RISCV_OBJCOPY="$(RISCV_OBJCOPY)" \
		GAME_DEFINES='-DI9_PLAYABLE -DWAD_WORD_IO' "$(GUEST)"

bitstream: guest rtl
	test -x "$(EFINITY_PYTHON)"
	env -u PYTHONPATH "$(EFINITY_PYTHON)" build.py --proc "$(CORE)" --game "$(GUEST)" \
		--wad "$(WAD)" --out "$(OUT)/efinity" $(if $(SEED),--seed "$(SEED)") --dcache-ways "$(DCACHE_WAYS)" \
		--map-threads "$(MAP_THREADS)" --route-threads "$(ROUTE_THREADS)" --board-mhz "$(BOARD_MHZ)" \
		--signoff-mhz "$(SIGNOFF_MHZ)" $(CACHE_BUILD_ARGS) \
		$(if $(ROUTE_PERIOD_NS),--route-period-ns "$(ROUTE_PERIOD_NS)")

sim: guest rtl
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --cc --exe --build --assert -j $(JOBS) \
		-O3 -CFLAGS "-O3 $(CACHE_CPP_FLAGS)" -Wno-fatal -Wno-USEBEFOREDECL --top-module ti375_game \
		-GCLOCK_MHZ=$(BOARD_MHZ) -DLIZARD_NATIVE -DLIZARD_ICACHE_LINE_BITS=6 -DLIZARD_DCACHE_LINE_BITS=6 \
		-DLIZARD_DCACHE_WAYS=$(DCACHE_WAYS) $(CACHE_RTL_FLAGS) $(CORE_RTL_FLAGS) $(DATA_PORT_RTL_FLAGS) \
		--Mdir "$(OUT)/game-sim" "$(CORE)" $(CACHE_RTL) ti375_game.sv "$(CURDIR)/game_sim.cpp"
	"$(OUT)/game-sim/Vti375_game" "$(GUEST)" "$(WAD)"
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --cc --exe --build --assert -j $(JOBS) \
		--top-module ti375_doom_video --Mdir "$(OUT)/video-sim" ti375_doom_video.sv "$(CURDIR)/video_sim.cpp"
	"$(OUT)/video-sim/Vti375_doom_video"

cache-check:
	mkdir -p "$(OUT)"
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) \
		-DLIZARD_DCACHE_WB_QUEUE -DLIZARD_DCACHE_MISS_SLOT \
		--Mdir "$(OUT)/axi-overlap" --top-module axi_overlap_test \
		ti375_axi_line.sv tests/axi-overlap-test.sv
	"$(OUT)/axi-overlap/Vaxi_overlap_test"
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-fatal \
		-DLIZARD_DCACHE_LINE_BITS=6 -DLIZARD_DCACHE_STREAM -DLIZARD_DCACHE_WB_QUEUE \
		-DLIZARD_DCACHE_MISS_SLOT $(DATA_PORT_RTL_FLAGS) \
		--Mdir "$(OUT)/dcache-overlap" --top-module dcache_overlap_test \
		../lizard_dcache.sv tests/dcache-overlap-test.sv
	"$(OUT)/dcache-overlap/Vdcache_overlap_test"
