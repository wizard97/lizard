"""Elaboration options for the branch predictor."""

from enum import Enum


class PredictorMode(Enum):
  """Select when fetch predicts and which corrections it can apply."""

  SINGLE_CYCLE = 'single-cycle'
  FAST_BTB = 'fast-btb'
  PIPELINED_DIRECTION = 'pipelined-direction'
  PIPELINED_DIRECTION_AND_TARGET = 'pipelined-direction-and-target'
  PIPELINED_PRECOMPUTED_TARGETS = 'pipelined-precomputed-targets'
