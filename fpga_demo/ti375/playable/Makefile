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
MAP_THREADS ?= $(if $(filter 2,$(DCACHE_WAYS)),4,6)
ifeq ($(DCACHE_WAYS),2)
CPU_ARGS ?= --predictor gshare-precompute --fast-btb-bits 7 --late-btb-bits 8 --direction-bits 12 --history-bits 12 --history-capture-bits 5 --ras-depth 4 --ras-mode early-bram --store-load-forwarding
RTL_ARGS = CPU_ARGS="$(CPU_ARGS)"
endif
ROUTE_THREADS ?= 5
JOBS ?= 4

CORE := $(OUT)/core/proc.sv
GUEST := $(OUT)/guest/game.bin
CACHE_RTL := ../lizard_cached.sv ../lizard_dcache.sv ../../common/lizard_icache_associative.sv ../../common/lizard_line_port.sv

.PHONY: rtl guest bitstream sim
rtl:
	$(MAKE) -C .. rtl PROFILE=baseline BUILD="$(OUT)/core" PYTHON2="$(PYTHON2)" $(RTL_ARGS)

guest:
	test -n "$(DOOM_SRC)" && test -f "$(WAD)"
	$(MAKE) -C ../../ecp5 OUT="$(OUT)/guest" DOOM_SRC="$(DOOM_SRC)" \
		RISCV_GCC="$(RISCV_GCC)" RISCV_OBJCOPY="$(RISCV_OBJCOPY)" \
		GAME_DEFINES='-DI9_PLAYABLE -DWAD_WORD_IO' "$(GUEST)"

bitstream: guest rtl
	test -x "$(EFINITY_PYTHON)"
	env -u PYTHONPATH "$(EFINITY_PYTHON)" build.py --proc "$(CORE)" --game "$(GUEST)" \
		--wad "$(WAD)" --out "$(OUT)/efinity" $(if $(SEED),--seed "$(SEED)") --dcache-ways "$(DCACHE_WAYS)" \
		--map-threads "$(MAP_THREADS)" --route-threads "$(ROUTE_THREADS)"

sim: guest rtl
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --cc --exe --build --assert -j $(JOBS) \
		-O3 -CFLAGS -O3 -Wno-fatal -Wno-USEBEFOREDECL --top-module ti375_game \
		-GCLOCK_MHZ=160 -DLIZARD_NATIVE -DLIZARD_ICACHE_LINE_BITS=6 -DLIZARD_DCACHE_LINE_BITS=6 \
		-DLIZARD_DCACHE_WAYS=$(DCACHE_WAYS) \
		--Mdir "$(OUT)/game-sim" "$(CORE)" $(CACHE_RTL) ti375_game.sv "$(CURDIR)/game_sim.cpp"
	"$(OUT)/game-sim/Vti375_game" "$(GUEST)" "$(WAD)"
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --cc --exe --build --assert -j $(JOBS) \
		--top-module ti375_doom_video --Mdir "$(OUT)/video-sim" ti375_doom_video.sv "$(CURDIR)/video_sim.cpp"
	"$(OUT)/video-sim/Vti375_doom_video"
