"""Method contracts between the predictor and its pipeline callers."""

from lizard.bitutil import bit_enum
from lizard.config.general import XLEN
from lizard.util.rtl.interface import Interface
from lizard.util.rtl.method import MethodSpec


# A resolved branch kind is one bit: JUMP = 0, CONDITIONAL = 1.
BranchKind = bit_enum('BranchKind', 1, 'JUMP', 'CONDITIONAL')


def PredictTargetSpec():
  """Look up a successor using the fetch PC and decoded return metadata."""
  return MethodSpec(
      'predict_target',
      args={'pc': XLEN, 'is_return': 1, 'jalr_imm_is_zero': 1},
      rets={'target': XLEN, 'valid': 1}, call=False, rdy=False)


def ReportResolvedBranchSpec():
  """Report the actual successor, direction, branch kind, and link hints."""
  return MethodSpec(
      'report_resolved_branch',
      args={'pc': XLEN, 'target': XLEN, 'taken': 1, 'kind': BranchKind.bits,
            'is_call': 1, 'is_return': 1},
      rets=None, call=True, rdy=False)


def HandleRedirectSpec():
  """Apply the live frontend redirect from control flow.

  A branch redirect uses the resolved branch PC for RAS snapshot lookup.
  A commit redirect restores the resolved RAS state.
  """
  return MethodSpec(
      'handle_redirect', args={'branch_redirect': 1, 'commit_redirect': 1},
      rets=None, call=False, rdy=False)


def InvalidateAllSpec():
  """Invalidate predictor state when a fence retires."""
  return MethodSpec('invalidate_all', args=None, rets=None, call=True, rdy=False)


def BranchPredictorInterface():
  """Expose fetch prediction, observation, resolution, and maintenance."""
  return Interface([
      PredictTargetSpec(),
      MethodSpec(
          'observe_fetched_branch',
          args={'control_flow': 1, 'conditional': 1, 'is_call': 1,
                'is_return': 1},
          rets=None, call=True, rdy=False),
      ReportResolvedBranchSpec(),
      HandleRedirectSpec(),
      InvalidateAllSpec(),
  ])
