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


def ReportResolvedBranchSpec(indirect=False):
  """Report the actual successor, direction, branch kind, and link hints."""
  args = {'pc': XLEN, 'target': XLEN, 'taken': 1, 'kind': BranchKind.bits,
          'is_call': 1, 'is_return': 1}
  if indirect:
    args['is_indirect'] = 1
  return MethodSpec('report_resolved_branch', args=args, rets=None,
                    call=True, rdy=False)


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


def RequestPredictionSpec(indirect=False):
  """Launch the lookup for an accepted instruction."""
  args = {'pc': XLEN, 'conditional': 1}
  if indirect:
    args['is_indirect'] = 1
  return MethodSpec('request_prediction', args=args, rets=None,
                    call=True, rdy=False)


def ReadPredictionSpec():
  """Return the prediction for the previously accepted fetch response."""
  return MethodSpec(
      'read_prediction', args=None,
      rets={'direction_valid': 1, 'taken': 1, 'target_valid': 1,
            'target': XLEN, 'ras_used': 1}, call=False, rdy=False)


def RequestFetchPredictionSpec():
  """Supply the PC accepted by the I-cache, or repeat the held PC on a stall."""
  return MethodSpec('request_fetch_prediction', args={'pc': XLEN}, rets=None,
                    call=False, rdy=False)


def BranchPredictorInterface(pipelined=False, indirect=False, parallel_btb=False):
  """Expose fetch prediction, observation, resolution, and maintenance."""
  fetched = {'control_flow': 1, 'is_call': 1, 'is_return': 1}
  if pipelined:
    fetched['pc'] = XLEN
  else:
    fetched['conditional'] = 1
  return Interface([
      PredictTargetSpec(),
      MethodSpec('observe_fetched_branch', args=fetched, rets=None,
                 call=True, rdy=False),
      ReportResolvedBranchSpec(indirect),
      HandleRedirectSpec(),
      InvalidateAllSpec(),
  ] + ([RequestPredictionSpec(indirect), ReadPredictionSpec()] if pipelined else []) +
      ([RequestFetchPredictionSpec()] if parallel_btb else []))
