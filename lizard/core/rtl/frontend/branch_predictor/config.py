"""Elaboration options for the target, return, and direction predictors."""

from enum import Enum

import attr


DEFAULT_PREDICTOR_ADDRESS_BITS = 23


class PredictorMode(Enum):
  """Select when fetch predicts and which corrections it can apply."""

  SINGLE_CYCLE = 'single-cycle'
  FAST_BTB = 'fast-btb'
  PIPELINED_DIRECTION = 'pipelined-direction'
  PIPELINED_DIRECTION_AND_TARGET = 'pipelined-direction-and-target'
  PIPELINED_PRECOMPUTED_TARGETS = 'pipelined-precomputed-targets'


class DirectionPredictorMode(Enum):
  """Select the direction predictor used by the pipelined frontend."""

  GSHARE = 'gshare'
  HASHED_PERCEPTRON = 'hashed-perceptron'


class FastBtbIndex(Enum):
  """Choose how the fast BTB indexes the word PC."""

  XOR = 'xor'
  RAW_PC = 'raw-pc'


class LookupStart(Enum):
  """Choose whether a predictor starts before the instruction arrives."""

  FETCH_RESPONSE = 'fetch-response'
  FETCH_REQUEST = 'fetch-request'


class JumpTargetScope(Enum):
  """Choose which jumps use the late target table."""

  DIRECT_AND_INDIRECT = 'direct-and-indirect'
  INDIRECT_ONLY = 'indirect-only'


class RasSnapshotRead(Enum):
  """Choose how the RAS reads recovery snapshots."""

  ASYNCHRONOUS = 'asynchronous'
  SYNCHRONOUS = 'synchronous'


@attr.s(frozen=True)
class TargetPredictorConfig(object):
  """Configure the fast bimodal BTB and the optional late jump table."""

  # Log2 of the number of entries in the fast BTB.
  fast_index_bits = attr.ib()

  # Hash two groups of word-PC bits, or use the low word-PC bits directly.
  indexing = attr.ib(default=FastBtbIndex.XOR)

  # Fetch-request lookup reads the fast BTB in parallel with the I-cache.
  lookup_start = attr.ib(default=LookupStart.FETCH_RESPONSE)

  # Log2 of the number of entries in the late jump table. Zero omits the table.
  jump_index_bits = attr.ib(default=0)

  # With precomputed direct targets, pass indirect-jump metadata to the predictor.
  jump_scope = attr.ib(default=JumpTargetScope.DIRECT_AND_INDIRECT)

  # Byte address width supported by all three predictors.
  address_bits = attr.ib(default=DEFAULT_PREDICTOR_ADDRESS_BITS)


@attr.s(frozen=True)
class ReturnAddressStackConfig(object):
  """Configure a same-cycle return prediction and its recovery snapshots."""

  # Number of return addresses held by the stack.
  depth = attr.ib()

  # Log2 of the snapshot count used to recover from a branch redirect.
  snapshot_bits = attr.ib()

  # Synchronous snapshots take a cycle to read. Return prediction stays combinational.
  snapshot_read = attr.ib(default=RasSnapshotRead.ASYNCHRONOUS)


@attr.s(frozen=True)
class GShareDirectionConfig(object):
  """Configure a pipelined gshare direction predictor."""

  # Log2 of the number of two-bit direction counters.
  index_bits = attr.ib()

  # Number of resolved conditional outcomes XORed into the counter index.
  history_bits = attr.ib()

  # Log2 of the table that remembers the counter index used at prediction time.
  capture_bits = attr.ib()


@attr.s(frozen=True)
class HashedPerceptronDirectionConfig(object):
  """Configure a pipelined hashed perceptron direction predictor."""

  # Log2 of the number of entries in each bank.
  index_bits = attr.ib()

  # Width of each signed saturating weight.
  weight_bits = attr.ib()

  # Conditional-history lengths used by the weight banks, one per bank.
  histories = attr.ib()

  # Train correct predictions whose absolute score is at most this value.
  threshold = attr.ib()

  # Log2 of the table that saves prediction-time history for training.
  capture_bits = attr.ib()

  # Width of the initialization counter and the PC fold for saved histories.
  clear_bits = attr.ib()

  # Fetch-request lookup starts weight reads before the instruction is accepted.
  lookup_start = attr.ib(default=LookupStart.FETCH_RESPONSE)
