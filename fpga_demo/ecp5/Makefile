SHELL := /bin/bash
.DELETE_ON_ERROR:
.DEFAULT_GOAL := bitstream

ROOT := $(abspath ../..)
BUILD ?= build
OUT := $(abspath $(BUILD))
PYTHON2 ?= python2
PYTHON3 ?= python3
YOSYS ?= yosys
NEXTPNR ?= nextpnr-ecp5
ECPPACK ?= ecppack
VERILATOR ?= verilator
RISCV_GCC ?= riscv64-unknown-elf-gcc
RISCV_OBJCOPY ?= riscv64-unknown-elf-objcopy
SEED ?= 11
CLOCK ?= 32.5
CLOCK_KHZ_30 := 30000
CLOCK_KHZ_31.5 := 31500
CLOCK_KHZ_32.5 := 32500
CLOCK_KHZ_33 := 33000
CLOCK_KHZ_33.75 := 33750
CLOCK_KHZ_34.375 := 34375
CLOCK_KHZ_35 := 35000
SYS_KHZ := $(CLOCK_KHZ_$(CLOCK))
SYS_MHZ := $(firstword $(subst ., ,$(CLOCK)))
ICACHE_INDEX ?= 10
ICACHE_LINE_BITS ?= 4
DCACHE_INDEX ?= 10
CACHE ?= classic
ifeq ($(CLOCK),32.5)
REQUEST_BYPASS ?= 1
ICACHE_WAYS ?= 4
ICACHE_RTL ?= ../ti375/lizard_icache.sv
DIRECTION_PREDICTOR ?= $(if $(and $(filter classic,$(CACHE)),$(filter 4,$(ICACHE_WAYS))),hashed-perceptron,gshare)
FAST_BTB_ARGS := --fast-btb-bits 6
ifeq ($(DIRECTION_PREDICTOR),hashed-perceptron)
JOBS ?= 4
PREDICTOR_ARGS := --fast-btb-bram --direction-predictor hashed-perceptron \
                  --perceptron-index-bits 7 --perceptron-weight-bits 7 \
                  --perceptron-histories 0,4,12,24 --perceptron-threshold 16 \
                  --perceptron-lookahead decode --force-predictor-ebr
else ifeq ($(DIRECTION_PREDICTOR),gshare)
JOBS ?= 2
FAST_BTB_ARGS += --fast-btb-raw-index
PREDICTOR_ARGS :=
else
$(error DIRECTION_PREDICTOR must be hashed-perceptron or gshare)
endif
CPU_ARGS ?= $(strip --profile 35 --mem-issue 4 --prioritize-store-addresses --alu-issue-time-wakeup \
            --buffered-load-forwarding --writeback oldest --early-load-wakeup \
            --predictor gshare-precompute $(FAST_BTB_ARGS) --direction-bits 8 --history-bits 2 \
            --history-capture-bits 5 --late-btb-bits 8 --ras-mode early-bram $(PREDICTOR_ARGS))
else ifeq ($(CLOCK),31.5)
JOBS ?= 2
REQUEST_BYPASS ?= 1
CPU_ARGS ?= --profile 35 --mem-issue 4 --prioritize-store-addresses --alu-issue-time-wakeup --buffered-load-forwarding --writeback oldest
else
JOBS ?= 4
REQUEST_BYPASS ?= 0
CPU_ARGS ?= --profile $(if $(filter 30 33,$(CLOCK)),33,35)
endif
ICACHE_WAYS ?= 1
ifeq ($(ICACHE_WAYS),4)
override ICACHE_RTL := ../common/lizard_icache_associative.sv
ICACHE_FLAGS := -DLIZARD_ICACHE_LINE_BITS=$(ICACHE_LINE_BITS)
else ifeq ($(ICACHE_WAYS),1)
ICACHE_RTL ?= lizard_icache.sv
else
$(error ICACHE_WAYS must be 1 or 4)
endif
TOP := lizard_i9_playable
ifeq ($(SYS_KHZ),)
$(error CLOCK must select 30, 31.5, 32.5, 33, 33.75, 34.375, or 35 MHz)
endif
ifeq ($(CACHE),split)
CACHE_FLAGS := -DI9_SPLIT_CACHE
CACHE_CPU_ARGS := --split-ports
CORE := $(OUT)/proc.sv $(ICACHE_RTL) ../ti375/lizard_dcache.sv ../ti375/lizard_cached.sv
else ifeq ($(CACHE),classic)
CORE := $(OUT)/proc.sv $(ICACHE_RTL) $(OUT)/lizard_dcache.sv lizard_cached.sv
else
$(error CACHE must be classic or split)
endif
BOARD := $(addprefix playable/,i9_game_bus.sv i9_game_io.sv i9_sdram.sv i9_spi_read.sv i9_tmds.sv i9_video.sv lizard_i9_playable.sv)
PLLS := playable/i9_video_pll.v i9_pll_30.v i9_pll_33.v i9_pll_35.v
CONFIG := $(OUT)/configuration
CPU_SRC := $(shell find $(ROOT)/lizard -name '*.py')
FLASH ?= $(OUT)/sim_flash.bin
BITSTREAM ?= $(OUT)/lizard-i9-$(CLOCK)mhz.bit
WAD ?= $(if $(DOOM_SRC),$(DOOM_SRC)/doom1.wad)
PUREDOOM_HEADER := $(if $(DOOM_SRC),$(DOOM_SRC)/PureDOOM.h)
GAME_DEFINES ?= -DI9_PLAYABLE -DWAD_WORD_IO -DI9_FRAME_DMA
GAME_FLAGS := -O3 -fno-inline-functions -fno-peel-loops -fno-unswitch-loops -g -std=gnu11 \
	-fsigned-char -fwrapv -fno-strict-aliasing -mstrict-align -march=rv64im_zicsr_zifencei \
	-mabi=lp64 -ffreestanding -fno-tree-loop-distribute-patterns -nostdlib \
	$(GAME_DEFINES)

.PHONY: rtl bitstream sim sim-bus sim-dhrystone flash FORCE
rtl: $(OUT)/proc.sv

$(OUT):
	mkdir -p "$@"

$(CONFIG): FORCE | $(OUT)
	@printf '%s\n' '$(CLOCK)|$(ICACHE_INDEX)|$(DCACHE_INDEX)|$(CPU_ARGS)|$(SEED)|$(CACHE)|$(REQUEST_BYPASS)|$(ICACHE_RTL)|$(ICACHE_WAYS)|$(ICACHE_LINE_BITS)' > "$@.tmp"
	@cmp -s "$@.tmp" "$@" && rm "$@.tmp" || mv "$@.tmp" "$@"

$(OUT)/proc.sv: gen_rtl.py ../predictor_ram.py ../rtl_ports.py $(CPU_SRC) $(CONFIG) | $(OUT)
	cd "$(OUT)" && env -u PYTHONHOME PYTHONHASHSEED=0 PYTHONPATH="$(ROOT)$${PYTHONPATH:+:$$PYTHONPATH}" \
		$(PYTHON2) "$(CURDIR)/gen_rtl.py" $(CPU_ARGS) $(CACHE_CPU_ARGS)

$(OUT)/lizard_dcache.sv: lizard_dcache.sv | $(OUT)
	sed 's/ram_style = "block"/ram_style = "distributed"/' "$<" > "$@"

$(OUT)/mapped.json: $(CORE) $(BOARD) $(PLLS) Makefile
	$(YOSYS) -Q \
		-p 'read_verilog -DLIZARD_NATIVE $(CACHE_FLAGS) $(ICACHE_FLAGS) -sv $(CORE) $(BOARD) $(PLLS)' \
		-p 'chparam -set SYS_MHZ $(SYS_MHZ) -set SYS_KHZ $(SYS_KHZ) -set DATA_PIPE 1 -set ICACHE_INDEX_BITS $(ICACHE_INDEX) -set DCACHE_INDEX_BITS $(DCACHE_INDEX) -set REQUEST_FIFO_BYPASS $(REQUEST_BYPASS) $(TOP)' \
		-p 'synth_ecp5 -top $(TOP) -json $@' > "$(OUT)/synth.log" 2>&1

$(OUT)/routed.config: $(OUT)/mapped.json playable/i9_playable.lpf Makefile
	$(NEXTPNR) --45k --package CABGA381 --speed 6 --freq $(CLOCK) --seed $(SEED) --threads $(JOBS) \
		--parallel-refine --placer-heap-timingweight 45 --router router1 \
		--lpf playable/i9_playable.lpf --json "$<" --textcfg "$@" \
		--report "$(OUT)/timing.json" > "$(OUT)/route.log" 2>&1

$(OUT)/lizard-i9-$(CLOCK)mhz.bit: $(OUT)/routed.config
	$(ECPPACK) --compress "$<" "$@"

bitstream: $(OUT)/lizard-i9-$(CLOCK)mhz.bit

$(OUT)/board-sim/V$(TOP): $(CORE) $(BOARD) playable/oddr_model.sv playable/board_sim.cpp Makefile
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --cc --exe --build -j $(JOBS) --assert -O3 \
		-Wno-fatal -Wno-USEBEFOREDECL -DI9_SIM -DLIZARD_NATIVE $(CACHE_FLAGS) $(ICACHE_FLAGS) --top-module $(TOP) \
		-GSYS_MHZ=$(SYS_MHZ) -GSYS_KHZ=$(SYS_KHZ) -GICACHE_INDEX_BITS=$(ICACHE_INDEX) -GDCACHE_INDEX_BITS=$(DCACHE_INDEX) -GDATA_PIPE=1 -GREQUEST_FIFO_BYPASS=$(REQUEST_BYPASS) \
		--Mdir "$(OUT)/board-sim" -CFLAGS '-O3 -DI9_CPU_KHZ=$(SYS_KHZ)' \
		$(CORE) $(BOARD) playable/oddr_model.sv "$(CURDIR)/playable/board_sim.cpp" > "$(OUT)/sim-build.log" 2>&1

$(OUT)/include/PureDOOM.h: prepare_puredoom.py $(PUREDOOM_HEADER) | $(OUT)
	test -n "$(PUREDOOM_HEADER)" && test -f "$(PUREDOOM_HEADER)"
	mkdir -p "$(@D)"
	$(PYTHON3) -E prepare_puredoom.py "$(PUREDOOM_HEADER)" "$@"

$(OUT)/game.elf: $(OUT)/include/PureDOOM.h memory.ld start.S doom_guest.c freestanding.c playable/i9_controls.h Makefile
	$(RISCV_GCC) $(GAME_FLAGS) -fmacro-prefix-map="$(OUT)/include"=puredoom -I"$(OUT)/include" -Iplayable -T memory.ld \
		start.S doom_guest.c freestanding.c -lgcc -o "$@"

$(OUT)/game.bin: $(OUT)/game.elf
	$(RISCV_OBJCOPY) -O binary "$<" "$@"

$(OUT)/sim_flash.bin: $(OUT)/game.bin playable/flash_image.py $(WAD)
	test -n "$(WAD)" && test -f "$(WAD)"
	$(PYTHON3) -E playable/flash_image.py /dev/null "$<" "$(WAD)" "$@"

sim: $(OUT)/board-sim/V$(TOP) $(FLASH)
	"$(OUT)/board-sim/V$(TOP)" "$(FLASH)"

sim-dhrystone: $(OUT)/board-sim/V$(TOP) $(DHRYSTONE_FLASH)
	test -n "$(DHRYSTONE_FLASH)" && test -f "$(DHRYSTONE_FLASH)"
	"$(OUT)/board-sim/V$(TOP)" "$(DHRYSTONE_FLASH)" dhrystone

$(OUT)/flash.bin: $(BITSTREAM) $(OUT)/game.bin playable/flash_image.py $(WAD) FORCE
	test -n "$(WAD)" && test -f "$(WAD)"
	$(PYTHON3) -E playable/flash_image.py "$<" "$(OUT)/game.bin" "$(WAD)" "$@"

flash: $(OUT)/flash.bin

sim-bus: | $(OUT)
	env -u PYTHONHOME -u PYTHONPATH $(VERILATOR) --binary --timing --assert -j $(JOBS) --top-module i9_game_bus_tb \
		--Mdir "$(OUT)/bus-sim" playable/i9_game_bus.sv playable/tests/i9_game_bus_tb.sv
	"$(OUT)/bus-sim/Vi9_game_bus_tb"
