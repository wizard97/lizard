from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.core.rtl.frontend.branch_predictor.interface import ReportResolvedBranchSpec
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.comparator import Comparator, ComparatorInterface, CMPFunc
from lizard.util.rtl.lookup_table import LookupTable, LookupTableInterface
from lizard.bitutil import clog2
from lizard.core.rtl.messages import DEFAULT_BACKEND_TYPES, BranchType, OpClass
from lizard.util.rtl.pipeline_stage import gen_stage, StageInterface, DropControllerInterface
from lizard.core.rtl.kill_unit import PipelineKillDropController
from lizard.core.rtl.controlflow import KillType, branch_resolution_args
from lizard.config.general import *


def BranchInterface(types=DEFAULT_BACKEND_TYPES, split_branch_resolution=False,
                    report_indirect=False):
  interface = StageInterface(types.dispatch(), types.execute())
  interface.SplitBranchResolution = split_branch_resolution
  interface.ReportIndirect = report_indirect
  return interface


class BranchStage(Model):

  def __init__(s, branch_interface):
    UseInterface(s, branch_interface)
    imm_len = s.interface.In.imm.nbits
    data_len = XLEN
    spec_idx_len = s.interface.In.hdr_spec.nbits
    seq_idx_nbits = s.interface.In.hdr_seq.nbits
    speculative_mask_nbits = s.interface.In.hdr_branch_mask.nbits

    s.require(
        MethodSpec(
            'cflow_redirect',
            args=branch_resolution_args(data_len, seq_idx_nbits, spec_idx_len,
                                        speculative_mask_nbits, s.interface.SplitBranchResolution),
            rets={},
            call=True,
            rdy=False,
        ),
        ReportResolvedBranchSpec(s.interface.ReportIndirect),
    )

    s.connect(s.process_accepted, 1)

    s.cmp_ = Comparator(ComparatorInterface(data_len), chunk_bits=8)
    s.msg_ = Wire(s.interface.In)
    s.msg_imm_ = Wire(imm_len)
    s.imm_ = Wire(data_len)

    s.take_branch_ = Wire(1)
    s.branch_target_ = Wire(data_len)
    s.branch_target_pcimm_ = Wire(data_len)
    s.branch_target_rs1imm_ = Wire(data_len)
    s.branch_target_fallthrough_ = Wire(data_len)

    OP_LUT_MAP = {
        BranchType.BRANCH_TYPE_EQ: CMPFunc.CMP_EQ,
        BranchType.BRANCH_TYPE_NE: CMPFunc.CMP_NE,
        BranchType.BRANCH_TYPE_LT: CMPFunc.CMP_LT,
        BranchType.BRANCH_TYPE_GE: CMPFunc.CMP_GE,
    }
    s.op_lut_ = LookupTable(
        LookupTableInterface(s.interface.In.branch_msg_type_.nbits,
                             CMPFunc.bits), OP_LUT_MAP)

    # Connect to disptach get method
    s.connect(s.msg_, s.process_in_)

    # Connect lookup opmap
    s.connect(s.op_lut_.lookup_in_, s.msg_.branch_msg_type_)
    s.connect(s.cmp_.exec_func, s.op_lut_.lookup_out)
    # Connect up cmp call
    s.connect(s.cmp_.exec_src0, s.msg_.rs1)
    s.connect(s.cmp_.exec_src1, s.msg_.rs2)
    s.connect(s.cmp_.exec_unsigned, s.msg_.branch_msg_unsigned)
    s.connect(s.cmp_.exec_call, s.process_call)

    # Connect up to controlflow redirect method
    s.connect(s.cflow_redirect_spec_idx, s.msg_.hdr_spec)
    s.connect(s.cflow_redirect_seq, s.msg_.hdr_seq)
    s.connect(s.cflow_redirect_branch_mask, s.msg_.hdr_branch_mask)
    if s.interface.SplitBranchResolution:
      s.connect(s.cflow_redirect_taken, s.cmp_.exec_res)
      s.connect(s.cflow_redirect_taken_target, s.branch_target_pcimm_)
      s.connect(s.cflow_redirect_fallthrough, s.branch_target_fallthrough_)

      @s.combinational
      def classify_resolution():
        s.cflow_redirect_conditional.v = s.msg_.op_class == OpClass.OP_CLASS_BRANCH
        s.cflow_redirect_jump_target.v = (s.branch_target_rs1imm_ if s.msg_.rs1_val
                                         else s.branch_target_pcimm_)
    else:
      s.connect(s.cflow_redirect_target, s.branch_target_)
    s.connect(s.cflow_redirect_force, 0)
    s.connect(s.cflow_redirect_call, s.process_call)

    @s.combinational
    def set_take_branch():
      s.take_branch_.v = s.cmp_.exec_res or s.msg_.op_class == OpClass.OP_CLASS_JUMP

    @s.combinational
    def compute_target():
      s.msg_imm_.v = s.msg_.imm
      # PYMTL_BROKEN: sext(s.msg_.imm) does not create valid verilog
      # Vivado errors: "range is not allowed in prefix"
      s.imm_.v = sext(s.msg_imm_, data_len)
      s.branch_target_pcimm_.v = s.msg_.hdr_pc + s.imm_
      s.branch_target_rs1imm_.v = s.msg_.rs1 + s.imm_
      s.branch_target_rs1imm_[0].v = 0
      s.branch_target_fallthrough_.v = s.msg_.hdr_pc + ILEN_BYTES

      if s.take_branch_:
        # Branch or JAL
        if s.msg_.op_class == OpClass.OP_CLASS_BRANCH or not s.msg_.rs1_val:
          s.branch_target_.v = s.branch_target_pcimm_
        else:
          s.branch_target_.v = s.branch_target_rs1imm_
      else:
        s.branch_target_.v = s.branch_target_fallthrough_

    @s.combinational
    def set_value_reg_input():
      s.process_out.v = 0
      s.process_out.hdr.v = s.msg_.hdr
      s.process_out.result.v = s.msg_.hdr_pc + ILEN_BYTES
      s.process_out.rd.v = s.msg_.rd
      s.process_out.rd_val.v = s.msg_.rd_val
      s.process_out.areg_d.v = s.msg_.areg_d

    @s.combinational
    def report_branch():
      s.report_resolved_branch_pc.v = s.msg_.hdr_pc
      s.report_resolved_branch_target.v = s.branch_target_
      s.report_resolved_branch_taken.v = s.take_branch_
      # BranchKind.CONDITIONAL is encoded as the conditional bit.
      s.report_resolved_branch_kind.v = s.msg_.op_class == OpClass.OP_CLASS_BRANCH
      s.report_resolved_branch_is_call.v = (
          s.msg_.op_class == OpClass.OP_CLASS_JUMP and s.msg_.jump_msg_is_call)
      s.report_resolved_branch_is_return.v = (
          s.msg_.op_class == OpClass.OP_CLASS_JUMP and s.msg_.jump_msg_is_return)
      s.report_resolved_branch_call.v = s.process_call

    if s.interface.ReportIndirect:

      @s.combinational
      def report_indirect_jump():
        s.report_resolved_branch_is_indirect.v = (
            s.msg_.op_class == OpClass.OP_CLASS_JUMP and s.msg_.rs1_val)

  def line_trace(s):
    return s.process_in_.hdr_seq.hex()[2:]


def BranchDropController(stage_interface):
  out = stage_interface.Out
  return PipelineKillDropController(
      DropControllerInterface(out, out, KillType(out.hdr_branch_mask.nbits)))


Branch = gen_stage(BranchStage, BranchDropController, drop_from_stage=True)
