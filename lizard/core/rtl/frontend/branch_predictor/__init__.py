"""Single-cycle fetch prediction from a tagged BTB, gshare, and a RAS."""

from pymtl import *
from lizard.core.rtl.frontend.branch_predictor.btb import BranchTargetBuffer
from lizard.core.rtl.frontend.branch_predictor.gshare import GShare
from lizard.core.rtl.frontend.branch_predictor.interface import (
    BranchKind, BranchPredictorInterface)
from lizard.core.rtl.frontend.branch_predictor.ras import ReturnAddressStack
from lizard.util.rtl.interface import UseInterface


class BranchPredictor(Model):
  """Pick a fetch successor from the lookup PC and decoded return metadata.

  A RAS hit wins, then a matching BTB target gated by gshare for a
  conditional branch. The caller presents metadata from the same fetch
  response and calls observe_fetched_branch when it accepts that response.
  Branch execution reports the actual outcome and previously decoded hints.
  """

  def __init__(s, target_bits, direction_bits, history_bits, ras_depth,
               snapshot_bits, capture_bits=0, address_bits=23):
    UseInterface(s, BranchPredictorInterface())

    s.btb = BranchTargetBuffer(target_bits, address_bits, bool(direction_bits))
    s.connect(s.btb.predict_target_pc, s.predict_target_pc)
    s.connect(s.btb.record_outcome_pc, s.report_resolved_branch_pc)
    s.connect(s.btb.record_outcome_target, s.report_resolved_branch_target)
    s.connect(s.btb.record_outcome_taken, s.report_resolved_branch_taken)
    # The one-bit resolved branch kind also serves as the BTB's conditional bit.
    s.connect(s.btb.record_outcome_conditional, s.report_resolved_branch_kind)
    s.connect(s.btb.record_outcome_call, s.report_resolved_branch_call)
    s.connect_m(s.btb.invalidate_all, s.invalidate_all)

    s.predict_taken = Wire(1)
    if direction_bits:
      s.direction = GShare(direction_bits, history_bits, capture_bits,
                           address_bits)
      s.connect(s.direction.request_prediction_pc, s.predict_target_pc)
      s.connect(s.direction.train_pc, s.report_resolved_branch_pc)
      s.connect(s.direction.train_taken, s.report_resolved_branch_taken)
      s.connect_m(s.direction.invalidate_all, s.invalidate_all)

      @s.combinational
      def train_direction():
        s.direction.request_prediction_call.v = (
            s.observe_fetched_branch_call and s.observe_fetched_branch_conditional)
        s.direction.train_call.v = (
            s.report_resolved_branch_call and
            s.report_resolved_branch_kind == BranchKind.CONDITIONAL and
            (s.report_resolved_branch_pc >> address_bits) == 0 and
            s.report_resolved_branch_pc[0:2] == 0)
        s.predict_taken.v = (not s.btb.predict_target_conditional or
                             s.direction.retrieve_prediction_taken)
    else:
      s.connect(s.predict_taken, 1)

    if ras_depth:
      s.ras = ReturnAddressStack(ras_depth, address_bits, snapshot_bits)
      s.connect(s.ras.predict_return_is_return, s.predict_target_is_return)
      s.connect(s.ras.predict_return_jalr_imm_is_zero,
                s.predict_target_jalr_imm_is_zero)
      s.connect(s.ras.observe_fetched_branch_pc, s.predict_target_pc)
      s.connect(s.ras.observe_fetched_branch_call, s.observe_fetched_branch_call)
      s.connect(s.ras.observe_fetched_branch_control_flow,
                s.observe_fetched_branch_control_flow)
      s.connect(s.ras.observe_fetched_branch_is_call, s.observe_fetched_branch_is_call)
      s.connect(s.ras.observe_fetched_branch_is_return, s.observe_fetched_branch_is_return)
      s.connect_m(s.ras.handle_redirect, s.handle_redirect)
      s.connect_m(s.ras.invalidate_all, s.invalidate_all)
      s.connect(s.ras.observe_resolved_branch_pc, s.report_resolved_branch_pc)
      s.connect(s.ras.observe_resolved_branch_is_call, s.report_resolved_branch_is_call)
      s.connect(s.ras.observe_resolved_branch_is_return, s.report_resolved_branch_is_return)
      s.connect(s.ras.observe_resolved_branch_call, s.report_resolved_branch_call)

      @s.combinational
      def predict():
        s.predict_target_valid.v = (s.ras.predict_return_valid or
                                    (s.btb.predict_target_valid and s.predict_taken))
        s.predict_target_target.v = (s.ras.predict_return_target
                                     if s.ras.predict_return_valid
                                     else s.btb.predict_target_target)
    else:

      @s.combinational
      def predict():
        s.predict_target_valid.v = s.btb.predict_target_valid and s.predict_taken
        s.predict_target_target.v = s.btb.predict_target_target
