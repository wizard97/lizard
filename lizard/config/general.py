"""Architectural constants and per-core elaboration profiles."""

from enum import Enum as _Enum

import attr as _attr

from pymtl import *
from lizard.bitutil import clog2
from lizard.core.rtl.frontend.branch_predictor.config import (
    DirectionPredictorMode as _DirectionPredictorMode,
    PredictorMode as _PredictorMode)
from lizard.core.rtl.memoryflow import StoreForwardingMode as _StoreForwardingMode

XLEN = 64
XLEN_BYTES = XLEN // 8
ILEN = 32
ILEN_BYTES = ILEN // 8

CSR_SPEC_NBITS = 12
DECODED_IMM_LEN = 21
AREG_COUNT = 32
AREG_IDX_NBITS = clog2(AREG_COUNT)
BIT32_MASK = Bits(32, 0xFFFFFFFF)

# Stock core defaults and the internal widths derived from them.
DEFAULT_RESET_VECTOR = Bits(XLEN, 0x200)
DEFAULT_MCAUSE_NBITS = 4  # Trap cause width in core messages.
DEFAULT_MEM_MAX_SIZE = XLEN_BYTES
DEFAULT_MEM_SIZE_NBITS = clog2(DEFAULT_MEM_MAX_SIZE + 1)

DEFAULT_ROB_SIZE = 32
DEFAULT_INST_IDX_NBITS = clog2(DEFAULT_ROB_SIZE)
DEFAULT_PREG_COUNT = 64
DEFAULT_PREG_IDX_NBITS = clog2(DEFAULT_PREG_COUNT)

DEFAULT_MAX_SPEC_DEPTH = 2
DEFAULT_STORE_QUEUE_SIZE = 4

DEFAULT_MUL_NSTAGES = 4
DEFAULT_DIV_NSTEPS = 32
DEFAULT_USE_RADIX16_DIVIDER = False

DEFAULT_NUM_ISSUE_SLOTS = 16
DEFAULT_NUM_MEM_ISSUE_SLOTS = 8
DEFAULT_LOAD_SLOTS = 1
DEFAULT_STORE_CREDITS = 2
DEFAULT_ENABLE_BTB = 1
DEFAULT_BTB_INDEX_BITS = 3  # Eight entries in the stock core.
DEFAULT_DIRECTION_INDEX_BITS = 0
DEFAULT_HISTORY_BITS = 0
DEFAULT_HISTORY_CAPTURE_BITS = 0
DEFAULT_RAS_DEPTH = 0
DEFAULT_RAS_SNAPSHOT_BITS = 0
DEFAULT_FAST_BTB_INDEX_BITS = 7
DEFAULT_JUMP_TARGET_INDEX_BITS = 10

DEFAULT_PERCEPTRON_INDEX_BITS = 7
DEFAULT_PERCEPTRON_WEIGHT_BITS = 7
DEFAULT_PERCEPTRON_HISTORIES = (0, 4, 12, 24)
DEFAULT_PERCEPTRON_THRESHOLD = 16
DEFAULT_PERCEPTRON_CLEAR_BITS = 12


@_attr.s(frozen=True)
class ProcConfig(object):
  """Select per-core options at elaboration time.

  Pass this config into Proc to select an independent core instance.
  """

  # Issue entries for ALU, branch, CSR, multiply/divide, and store data.
  integer_issue_slots = _attr.ib(default=DEFAULT_NUM_ISSUE_SLOTS)

  # Issue entries for loads and store addresses.
  memory_issue_slots = _attr.ib(default=DEFAULT_NUM_MEM_ISSUE_SLOTS)

  # Number of tagged load slots in the LSU.
  load_slots = _attr.ib(default=DEFAULT_LOAD_SLOTS)

  # Maximum number of committed stores awaiting memory acknowledgment.
  store_credits = _attr.ib(default=DEFAULT_STORE_CREDITS)

  # Let ready store addresses issue ahead of older loads.
  prioritize_store_addresses = _attr.ib(default=False)

  # Let the oldest ready memory slot issue before younger store addresses.
  prioritize_oldest_memory_slot = _attr.ib(default=False)

  # Forward loads in cacheable RAM at addresses below 2**N. Zero disables it.
  store_forward_ram_bits = _attr.ib(default=0)

  # Select one covering store or independently select each requested byte.
  store_forwarding_mode = _attr.ib(default=_StoreForwardingMode.SINGLE)

  # Announce the ALU destination when dispatch reserves result capacity.
  alu_issue_time_wakeup = _attr.ib(default=False)

  # Wake dependents and forward registered load data before writeback.
  buffered_load_forwarding = _attr.ib(default=False)

  # Select the ready completion closest to the ROB head for writeback.
  oldest_ready_writeback = _attr.ib(default=False)

  # Allow fetch to redirect to a valid predicted target.
  enable_btb = _attr.ib(default=DEFAULT_ENABLE_BTB)

  # Select the staged predictor and its redirect policy.
  predictor_mode = _attr.ib(default=_PredictorMode.SINGLE_CYCLE)

  # Choose the late direction predictor for a pipelined predictor mode.
  direction_predictor = _attr.ib(default=_DirectionPredictorMode.GSHARE)

  # Start the fast target lookup on the I-cache request cycle.
  parallel_btb = _attr.ib(default=False)

  # Start weight SRAM reads with fetch and latch the result for decode.
  perceptron_lookahead = _attr.ib(default=False)

  # Log2 of the number of weights in each perceptron bank.
  perceptron_index_bits = _attr.ib(default=DEFAULT_PERCEPTRON_INDEX_BITS)

  # Width of a signed saturating perceptron weight.
  perceptron_weight_bits = _attr.ib(default=DEFAULT_PERCEPTRON_WEIGHT_BITS)

  # Number of conditional outcomes folded into each weight bank.
  perceptron_histories = _attr.ib(default=DEFAULT_PERCEPTRON_HISTORIES)

  # Train on a correct prediction when the absolute score is at most this value.
  perceptron_threshold = _attr.ib(default=DEFAULT_PERCEPTRON_THRESHOLD)

  # Width of the initialization counter and the PC fold for saved history tags.
  perceptron_clear_bits = _attr.ib(default=DEFAULT_PERCEPTRON_CLEAR_BITS)

  # Log2 of the number of entries in the fast bimodal BTB.
  fast_btb_index_bits = _attr.ib(default=DEFAULT_FAST_BTB_INDEX_BITS)

  # Use raw word-PC bits for the fast BTB index.
  fast_btb_raw_index = _attr.ib(default=False)

  # Log2 of the number of entries in the synchronous jump target table.
  jump_target_index_bits = _attr.ib(default=DEFAULT_JUMP_TARGET_INDEX_BITS)

  # Read RAS recovery snapshots from synchronous memory.
  ras_bram = _attr.ib(default=False)

  # Compare the taken and fall-through PCs before selecting a branch outcome.
  split_branch_resolution = _attr.ib(default=False)

  # Log2 of the number of entries in the tagged BTB.
  btb_index_bits = _attr.ib(default=DEFAULT_BTB_INDEX_BITS)

  # Log2 of the direction counter count. Zero disables direction prediction.
  direction_index_bits = _attr.ib(default=DEFAULT_DIRECTION_INDEX_BITS)

  # Number of past conditional outcomes XORed into the direction index.
  history_bits = _attr.ib(default=DEFAULT_HISTORY_BITS)

  # Log2 of the table that saves prediction indices for training.
  # Zero uses the direction counter table's index width.
  history_capture_bits = _attr.ib(default=DEFAULT_HISTORY_CAPTURE_BITS)

  # Number of return addresses held in the stack. Zero disables the stack.
  ras_depth = _attr.ib(default=DEFAULT_RAS_DEPTH)

  # Log2 of the number of stack snapshots available for redirect recovery.
  ras_snapshot_bits = _attr.ib(default=DEFAULT_RAS_SNAPSHOT_BITS)

  # Number of entries in the reorder buffer.
  rob_size = _attr.ib(default=DEFAULT_ROB_SIZE)

  # Number of physical registers available to the renamer.
  physical_registers = _attr.ib(default=DEFAULT_PREG_COUNT)

  # Number of branches that can have live speculation checkpoints.
  speculation_depth = _attr.ib(default=DEFAULT_MAX_SPEC_DEPTH)

  # Number of store IDs available for tracking store addresses and data.
  store_queue_size = _attr.ib(default=DEFAULT_STORE_QUEUE_SIZE)

  # Number of pipeline stages in the multiplier.
  multiply_stages = _attr.ib(default=DEFAULT_MUL_NSTAGES)

  # Select the radix-16 divider.
  radix16_divider = _attr.ib(default=DEFAULT_USE_RADIX16_DIVIDER)

  # Iteration count for the non-restoring divider.
  divide_steps = _attr.ib(default=DEFAULT_DIV_NSTEPS)

  @property
  def inst_idx_nbits(self):
    return clog2(self.rob_size)

  @property
  def preg_idx_nbits(self):
    return clog2(self.physical_registers)

  @property
  def spec_idx_nbits(self):
    return clog2(self.speculation_depth)

  @property
  def store_idx_nbits(self):
    return clog2(self.store_queue_size)


class CoreProfile(_Enum):
  """Named core profiles for the supported build targets."""

  FPGA_SMALL = 1
  FPGA_LARGE = 2
  ASIC_LARGE = 3


_ASIC_LARGE_CONFIG = ProcConfig()
_FPGA_SMALL_CONFIG = _attr.evolve(
    _ASIC_LARGE_CONFIG,
    integer_issue_slots=6,
    memory_issue_slots=3,
    load_slots=2,
    btb_index_bits=7,
    direction_index_bits=8,
    history_bits=2,
    history_capture_bits=5,
    ras_depth=4,
    ras_snapshot_bits=4,
    rob_size=8,
    physical_registers=40,
    store_queue_size=8,
    multiply_stages=2,
    radix16_divider=True)

_DEFAULT_CONFIGS = {
    CoreProfile.FPGA_SMALL: _FPGA_SMALL_CONFIG,
    CoreProfile.FPGA_LARGE: _attr.evolve(
        _FPGA_SMALL_CONFIG,
        prioritize_store_addresses=True,
        store_forward_ram_bits=23,
        store_forwarding_mode=_StoreForwardingMode.BYTE,
        prioritize_oldest_memory_slot=True,
        alu_issue_time_wakeup=True,
        buffered_load_forwarding=True,
        oldest_ready_writeback=True),
    CoreProfile.ASIC_LARGE: _ASIC_LARGE_CONFIG,
}


def DefaultConfig(profile):
  """Return the frozen core configuration for a build profile."""
  return _DEFAULT_CONFIGS[profile]
