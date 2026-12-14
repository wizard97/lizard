"""Early target prediction and registered late correction."""

from pymtl import *
from lizard.config.general import XLEN
from lizard.core.rtl.frontend.branch_predictor.bimodal_btb import BimodelBtb
from lizard.core.rtl.frontend.branch_predictor.config import (
    FastBtbIndex, GShareDirectionConfig, HashedPerceptronDirectionConfig,
    JumpTargetScope, LookupStart, RasSnapshotRead)
from lizard.core.rtl.frontend.branch_predictor.interface import BranchKind, BranchPredictorInterface
from lizard.core.rtl.frontend.branch_predictor.jump_target_buffer import PipelinedTargetBuffer
from lizard.core.rtl.frontend.branch_predictor.direction_predictor import PipelinedGShare
from lizard.core.rtl.frontend.branch_predictor.hashed_perceptron import PipelinedHashedPerceptron
from lizard.core.rtl.frontend.branch_predictor.ras import ReturnAddressStack
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.register import Register, RegisterInterface


class PipelinedBranchPredictor(Model):
  """Use the RAS or fast BTB immediately, then return a registered prediction.

  A conditional branch gets a synchronous gshare or perceptron result.
  The late jump table can supply a synchronous tagged target. Fetch decides
  whether either result should replace the prediction carried by the instruction.
  """

  def __init__(s, target_predictor_config, ras_config, direction_predictor_config,
               ram_layout=None):
    """Build a predictor from its elaboration-time component configurations.

    target_predictor_config (TargetPredictorConfig) selects fast BTB indexing
    and lookup timing, the optional jump table, and the shared address width.
    ras_config (ReturnAddressStackConfig) selects stack depth and recovery
    storage. Use None to omit return prediction.
    direction_predictor_config is a GShareDirectionConfig or a
    HashedPerceptronDirectionConfig. Use None to omit late direction correction.
    ram_layout optionally selects physical packing and forwarding register
    enables for the synchronous predictor memories.
    """
    target = target_predictor_config
    address_bits = target.address_bits
    parallel_btb = target.lookup_start is LookupStart.FETCH_REQUEST
    indirect_targets_only = target.jump_scope is JumpTargetScope.INDIRECT_ONLY
    UseInterface(s, BranchPredictorInterface(True, indirect_targets_only, parallel_btb))
    s.btb = BimodelBtb(
        target.fast_index_bits, address_bits,
        target.indexing is FastBtbIndex.RAW_PC, parallel_btb, ram_layout=ram_layout)
    if parallel_btb:
      s.connect_m(s.btb.request_fetch_prediction, s.request_fetch_prediction)
    s.connect(s.btb.predict_target_pc, s.predict_target_pc)
    s.connect(s.btb.record_outcome_pc, s.report_resolved_branch_pc)
    s.connect(s.btb.record_outcome_target, s.report_resolved_branch_target)
    s.connect(s.btb.record_outcome_taken, s.report_resolved_branch_taken)
    s.connect(s.btb.record_outcome_conditional, s.report_resolved_branch_kind)
    s.connect(s.btb.record_outcome_call, s.report_resolved_branch_call)
    s.connect_m(s.btb.invalidate_all, s.invalidate_all)

    s.ras_valid = Wire(1)
    s.ras_target = Wire(XLEN)
    if ras_config is not None:
      s.ras = ReturnAddressStack(
          ras_config.depth, address_bits, ras_config.snapshot_bits,
          ras_config.snapshot_read is RasSnapshotRead.SYNCHRONOUS, ram_layout=ram_layout)
      s.connect(s.ras.predict_return_is_return, s.predict_target_is_return)
      s.connect(s.ras.predict_return_jalr_imm_is_zero,
                s.predict_target_jalr_imm_is_zero)
      s.connect(s.ras_valid, s.ras.predict_return_valid)
      s.connect(s.ras_target, s.ras.predict_return_target)
      s.connect(s.ras.observe_fetched_branch_pc, s.observe_fetched_branch_pc)
      s.connect(s.ras.observe_fetched_branch_call, s.observe_fetched_branch_call)
      s.connect(s.ras.observe_fetched_branch_control_flow,
                s.observe_fetched_branch_control_flow)
      s.connect(s.ras.observe_fetched_branch_is_call, s.observe_fetched_branch_is_call)
      s.connect(s.ras.observe_fetched_branch_is_return, s.observe_fetched_branch_is_return)
      s.connect(s.ras.observe_resolved_branch_pc, s.report_resolved_branch_pc)
      s.connect(s.ras.observe_resolved_branch_is_call, s.report_resolved_branch_is_call)
      s.connect(s.ras.observe_resolved_branch_is_return, s.report_resolved_branch_is_return)
      s.connect(s.ras.observe_resolved_branch_call, s.report_resolved_branch_call)
      s.connect_m(s.ras.handle_redirect, s.handle_redirect)
      s.connect_m(s.ras.invalidate_all, s.invalidate_all)
    else:
      s.connect(s.ras_valid, 0)
      s.connect(s.ras_target, 0)

    s.ras_used = Register(RegisterInterface(1), reset_value=0)
    s.connect(s.read_prediction_ras_used, s.ras_used.read_data)

    @s.combinational
    def predict():
      s.predict_target_valid.v = s.ras_valid or s.btb.predict_target_valid
      s.predict_target_target.v = s.ras_target if s.ras_valid else s.btb.predict_target_target
      s.ras_used.write_data.v = s.observe_fetched_branch_call and s.ras_valid

    s.pc_supported = Wire(1)
    s.target_supported = Wire(1)

    @s.combinational
    def check_address_range():
      s.pc_supported.v = ((s.report_resolved_branch_pc >> address_bits) == 0 and
                          s.report_resolved_branch_pc[0:2] == 0)
      s.target_supported.v = ((s.report_resolved_branch_target >> address_bits) == 0 and
                              s.report_resolved_branch_target[0:2] == 0)

    direction_config = direction_predictor_config
    if direction_config is not None:
      if isinstance(direction_config, GShareDirectionConfig):
        s.direction = PipelinedGShare(
            direction_config.index_bits, direction_config.history_bits,
            direction_config.capture_bits, address_bits)
      else:
        assert isinstance(direction_config, HashedPerceptronDirectionConfig)
        lookahead = direction_config.lookup_start is LookupStart.FETCH_REQUEST
        assert not lookahead or parallel_btb
        s.direction = PipelinedHashedPerceptron(
            direction_config.index_bits, direction_config.weight_bits,
            direction_config.histories, direction_config.threshold,
            direction_config.capture_bits, address_bits,
            direction_config.clear_bits, lookahead=lookahead,
            ram_layout=ram_layout)
        if lookahead:
          s.connect_m(s.direction.request_fetch_prediction, s.request_fetch_prediction)
      s.connect(s.direction.request_prediction_pc, s.request_prediction_pc)
      s.connect(s.direction.train_pc, s.report_resolved_branch_pc)
      s.connect(s.direction.train_taken, s.report_resolved_branch_taken)
      s.connect(s.read_prediction_direction_valid, s.direction.predict_direction_valid)
      s.connect(s.read_prediction_taken, s.direction.predict_direction_taken)
      s.connect_m(s.direction.invalidate_all, s.invalidate_all)

      @s.combinational
      def direction():
        s.direction.request_prediction_call.v = (
            s.request_prediction_call and s.request_prediction_conditional)
        s.direction.train_call.v = (s.report_resolved_branch_call and s.pc_supported and
                                    s.report_resolved_branch_kind == BranchKind.CONDITIONAL)
    else:
      s.connect(s.read_prediction_direction_valid, 0)
      s.connect(s.read_prediction_taken, 0)

    if target.jump_index_bits:
      s.jump_targets = PipelinedTargetBuffer(
          target.jump_index_bits, address_bits, ram_layout=ram_layout)
      s.connect(s.jump_targets.request_target_pc, s.request_prediction_pc)
      s.connect(s.jump_targets.record_target_pc, s.report_resolved_branch_pc)
      s.connect(s.jump_targets.record_target_target, s.report_resolved_branch_target)
      s.connect_m(s.jump_targets.invalidate_all, s.invalidate_all)
      s.connect(s.read_prediction_target_valid, s.jump_targets.predict_target_valid)
      s.connect(s.read_prediction_target, s.jump_targets.predict_target_target)

      s.observe_jump = Wire(1)
      s.train_jump = Wire(1)
      if indirect_targets_only:
        s.connect(s.observe_jump, s.request_prediction_is_indirect)
        s.connect(s.train_jump, s.report_resolved_branch_is_indirect)
      else:
        s.connect(s.observe_jump, 1)

        @s.combinational
        def select_jump_training():
          s.train_jump.v = s.report_resolved_branch_kind == BranchKind.JUMP

      @s.combinational
      def jump():
        s.jump_targets.request_target_call.v = s.request_prediction_call and s.observe_jump
        s.jump_targets.record_target_call.v = (
            s.report_resolved_branch_call and s.pc_supported and s.target_supported and
            s.report_resolved_branch_taken and s.train_jump)
    else:
      s.connect(s.read_prediction_target_valid, 0)
      s.connect(s.read_prediction_target, 0)
