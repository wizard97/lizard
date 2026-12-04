"""Issue instruction reads, buffer responses, and select the next fetch PC."""

from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.drop_unit import DropUnit, DropUnitInterface
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.mem.rtl.memory_bus import MemMsgType, MemMsgStatus
from lizard.core.rtl.messages import FetchMsg, PipelineMsgStatus
from lizard.core.rtl.frontend.branch_predictor.config import PredictorMode
from lizard.core.rtl.frontend.branch_predictor.interface import BranchPredictorInterface
from lizard.core.rtl.frontend.branch_predictor.metadata import BranchMetadataDecoder
from lizard.core.rtl.frontend.imm_decoder import ImmDecoder, ImmDecoderInterface, ImmType
from lizard.msg.codes import ExceptionCode
from lizard.config.general import *
from lizard.util.rtl.pipeline_stage import PipelineStageInterface


def FetchInterface():
  """Expose the buffered instruction through the pipeline-stage methods."""
  return PipelineStageInterface(FetchMsg(), None)


class Fetch(Model):
  """Coordinate I-cache handshakes, predictor corrections, and redirects.

  Hold one accepted instruction for decode. A redirect discards an older
  outstanding fetch and saves the new PC until another request can start.
  """

  def __init__(s, fetch_interface, MemMsg, enable_btb,
               predictor_mode=PredictorMode.SINGLE_CYCLE, precompare_direction=False,
               parallel_btb=False):
    UseInterface(s, fetch_interface)
    s.MemMsg = MemMsg
    xlen = XLEN
    ilen = ILEN
    ilen_bytes = ILEN_BYTES
    pipelined = predictor_mode is not PredictorMode.SINGLE_CYCLE
    precompute_targets = int(predictor_mode is PredictorMode.PIPELINED_PRECOMPUTED_TARGETS)
    predictor_interface = BranchPredictorInterface(pipelined, precompute_targets, parallel_btb)
    s.require(
        MethodSpec(
            'mem_recv',
            args=None,
            rets={'msg': s.MemMsg.resp},
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'mem_send',
            args={'msg': s.MemMsg.req},
            rets=None,
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'check_redirect',
            args={},
            rets={
                'redirect': Bits(1),
                'target': Bits(xlen),
            },
            call=False,
            rdy=False,
        ),
        predictor_interface['predict_target'],
        predictor_interface['observe_fetched_branch'],
    )

    s.drop_unit = DropUnit(DropUnitInterface(s.MemMsg.resp))
    s.connect_m(s.drop_unit.input, s.mem_recv, {
        'msg': 'data',
    })
    # PYMTL_BROKEN
    s.drop_unit_output_data_data = Wire(s.drop_unit.output_data.data.nbits)
    s.connect(s.drop_unit_output_data_data, s.drop_unit.output_data.data)
    s.inst_from_mem = Wire(ILEN)
    # PYMTL_BROKEN
    @s.combinational
    def pymtl_is_broken_connect_does_not_work():
      s.inst_from_mem.v = s.drop_unit_output_data_data[0:ilen]

    s.fetch_val = Register(
        RegisterInterface(Bits(1), True, False), reset_value=0)
    s.fetch_msg = Register(RegisterInterface(FetchMsg(), True, False))

    s.in_flight = Register(
        RegisterInterface(Bits(1), True, False), reset_value=0)
    s.pc = Register(RegisterInterface(Bits(xlen), True, False), reset_value=0)
    s.redirect_pending = Register(
        RegisterInterface(Bits(1), enable=True), reset_value=0)
    s.redirect_address = Register(
        RegisterInterface(Bits(xlen), enable=True), reset_value=0)

    s.advance_f1 = Wire(1)
    s.advance_f0 = Wire(1)
    s.launch_redirect = Wire(1)
    s.launch_target = Wire(xlen)

    if parallel_btb:
      s.require(predictor_interface['request_fetch_prediction'])

      @s.combinational
      def request_fetch_prediction():
        # The next PC goes to both SRAMs, even if this edge repeats a held read.
        s.request_fetch_prediction_pc.v = (s.pc.write_data if s.advance_f0
                                             else s.pc.read_data)

    if pipelined:
      s.require(predictor_interface['request_prediction'],
                predictor_interface['read_prediction'])
      s.connect(s.request_prediction_pc, s.pc.read_data)
      s.connect(s.observe_fetched_branch_pc, s.pc.read_data)

      @s.combinational
      def launch_prediction():
        s.request_prediction_call.v = s.observe_fetched_branch_call

      s.accepted_last_cycle = Register(RegisterInterface(1), reset_value=0)
      s.corrected_valid = Register(RegisterInterface(1, enable=True), reset_value=0)
      s.corrected_successor = Register(RegisterInterface(xlen, enable=True))
      s.accepted_inst = Wire(ilen)
      s.is_conditional_branch = Wire(1)
      s.is_jal = Wire(1)
      s.is_jalr = Wire(1)
      s.correction_valid = Wire(1)
      s.candidate_successor = Wire(xlen)
      s.predictor_redirect = Wire(1)
      s.relative_target = Wire(xlen)
      s.relative_fallthrough = Wire(xlen)
      s.branch_imm_decoder = ImmDecoder(ImmDecoderInterface(xlen))
      s.connect(s.accepted_inst, s.fetch_msg.read_data.inst)
      s.connect(s.accepted_last_cycle.write_data, s.observe_fetched_branch_call)
      s.connect(s.corrected_successor.write_data, s.candidate_successor)
      s.connect(s.corrected_successor.write_call, s.predictor_redirect)

      if precompute_targets:
        s.target_register = Register(RegisterInterface(xlen, enable=True))
        s.fallthrough_register = Register(RegisterInterface(xlen, enable=True))
        s.connect(s.target_register.write_call, s.observe_fetched_branch_call)
        s.connect(s.fallthrough_register.write_call, s.observe_fetched_branch_call)
        s.connect(s.relative_target, s.target_register.read_data)
        s.connect(s.relative_fallthrough, s.fallthrough_register.read_data)
        s.connect(s.branch_imm_decoder.decode_inst, s.inst_from_mem)

        @s.combinational
        def compute_targets():
          # Compute the direct successors while the table read is pending.
          s.branch_imm_decoder.decode_type_.v = (
              ImmType.IMM_TYPE_J if s.inst_from_mem[0:7] == 0x6f else ImmType.IMM_TYPE_B)
          s.target_register.write_data.v = s.pc.read_data + s.branch_imm_decoder.decode_imm
          s.fallthrough_register.write_data.v = s.pc.read_data + ilen_bytes
      else:
        s.connect(s.branch_imm_decoder.decode_inst, s.accepted_inst)

        @s.combinational
        def compute_targets():
          s.branch_imm_decoder.decode_type_.v = (
              ImmType.IMM_TYPE_J if s.is_jal else ImmType.IMM_TYPE_B)
          s.relative_target.v = s.fetch_msg.read_data.hdr_pc + s.branch_imm_decoder.decode_imm
          s.relative_fallthrough.v = s.fetch_msg.read_data.hdr_pc + ilen_bytes

      if precompare_direction:

        # Instruction fields from the RV64I encoding used by this frontend.
        opcode_end = 7
        funct3_start, funct3_end = 12, 15
        branch_opcode, jal_opcode, jalr_opcode = 0x63, 0x6f, 0x67
        jalr_funct3 = 0

        @s.combinational
        def select_correction():
          s.is_conditional_branch.v = s.accepted_inst[0:opcode_end] == branch_opcode
          s.is_jal.v = s.accepted_inst[0:opcode_end] == jal_opcode
          s.is_jalr.v = (s.accepted_inst[0:opcode_end] == jalr_opcode and
                         s.accepted_inst[funct3_start:funct3_end] == jalr_funct3)
          s.correction_valid.v = 0
          s.candidate_successor.v = s.fetch_msg.read_data.pc_succ
          # Compare successors before the perceptron sum selects direction.
          target_differs = s.relative_target != s.fetch_msg.read_data.pc_succ
          fallthrough_differs = s.relative_fallthrough != s.fetch_msg.read_data.pc_succ
          indirect_differs = s.read_prediction_target != s.fetch_msg.read_data.pc_succ
          if s.is_conditional_branch and s.read_prediction_direction_valid:
            s.candidate_successor.v = (
                s.relative_target if s.read_prediction_taken else s.relative_fallthrough)
            s.correction_valid.v = (
                target_differs if s.read_prediction_taken else fallthrough_differs)
          elif s.is_jal and precompute_targets:
            s.candidate_successor.v = s.relative_target
            s.correction_valid.v = target_differs
          elif ((s.is_jal or s.is_jalr) and
                s.read_prediction_target_valid and not s.read_prediction_ras_used):
            s.candidate_successor.v = s.read_prediction_target
            s.correction_valid.v = indirect_differs
          s.predictor_redirect.v = (
              enable_btb and s.accepted_last_cycle.read_data and s.fetch_val.read_data and
              not s.check_redirect_redirect and s.correction_valid)
      else:
        @s.combinational
        def select_correction():
          s.is_conditional_branch.v = s.accepted_inst[0:7] == 0x63
          s.is_jal.v = s.accepted_inst[0:7] == 0x6f
          s.is_jalr.v = s.accepted_inst[0:7] == 0x67 and s.accepted_inst[12:15] == 0
          s.correction_valid.v = 0
          s.candidate_successor.v = s.fetch_msg.read_data.pc_succ
          if s.is_conditional_branch and s.read_prediction_direction_valid:
            s.correction_valid.v = 1
            s.candidate_successor.v = (
                s.relative_target if s.read_prediction_taken else s.relative_fallthrough)
          elif s.is_jal and precompute_targets:
            s.correction_valid.v = 1
            s.candidate_successor.v = s.relative_target
          elif ((s.is_jal or s.is_jalr) and
                s.read_prediction_target_valid and not s.read_prediction_ras_used):
            s.correction_valid.v = 1
            s.candidate_successor.v = s.read_prediction_target
          s.predictor_redirect.v = (
              enable_btb and s.accepted_last_cycle.read_data and s.fetch_val.read_data and
              not s.check_redirect_redirect and s.correction_valid and
              s.candidate_successor != s.fetch_msg.read_data.pc_succ)

      @s.combinational
      def apply_predictor_redirect():
        s.launch_redirect.v = s.check_redirect_redirect or s.predictor_redirect
        s.launch_target.v = (s.check_redirect_target if s.check_redirect_redirect
                             else s.candidate_successor)
        # Decode still receives the branch itself with its corrected successor.
        s.peek_msg.v = s.fetch_msg.read_data
        if s.predictor_redirect:
          s.peek_msg.pc_succ.v = s.candidate_successor
        elif s.corrected_valid.read_data:
          s.peek_msg.pc_succ.v = s.corrected_successor.read_data

        consumed = s.check_redirect_redirect or s.take_call or s.fetch_msg.write_call
        s.corrected_valid.write_call.v = consumed or s.predictor_redirect
        s.corrected_valid.write_data.v = not consumed
    else:
      s.connect(s.launch_redirect, s.check_redirect_redirect)
      s.connect(s.launch_target, s.check_redirect_target)
      s.connect(s.peek_msg, s.fetch_msg.read_data)

    @s.combinational
    def handle_advance():
      s.advance_f1.v = s.drop_unit.output_rdy and (not s.fetch_val.read_data or
                                                   s.take_call)
      s.advance_f0.v = not s.in_flight.read_data or s.drop_unit.drop_status_occurred or s.advance_f1

    s.connect(s.redirect_address.write_call, s.launch_redirect)
    s.connect(s.redirect_address.write_data, s.launch_target)

    @s.combinational
    def handle_redirect():
      # Hold the target while the drop unit waits for the older response.
      s.redirect_pending.write_call.v = s.launch_redirect or s.advance_f0
      s.redirect_pending.write_data.v = not s.advance_f0
      s.predict_target_pc.v = s.pc.read_data
      s.drop_unit.drop_call.v = s.launch_redirect and s.in_flight.read_data
      s.pc.write_call.v = s.advance_f0
      if s.launch_redirect:
        s.pc.write_data.v = s.launch_target
      elif s.redirect_pending.read_data:
        s.pc.write_data.v = s.redirect_address.read_data
      elif s.predict_target_valid and enable_btb:
        s.pc.write_data.v = s.predict_target_target
      else:
        s.pc.write_data.v = s.pc.read_data + ilen_bytes

    s.connect(s.in_flight.write_data, 1)
    s.connect(s.in_flight.write_call, s.advance_f0)
    if precompute_targets:

      @s.combinational
      def classify_indirect_jump():
        s.request_prediction_is_indirect.v = (
            s.inst_from_mem[0:7] == 0x67 and s.inst_from_mem[12:15] == 0)

    s.branch_metadata = BranchMetadataDecoder()
    s.connect(s.branch_metadata.decode_inst, s.inst_from_mem)
    s.connect(s.predict_target_is_return, s.branch_metadata.decode_is_return)
    s.connect(s.predict_target_jalr_imm_is_zero,
              s.branch_metadata.decode_jalr_imm_is_zero)
    s.connect(s.observe_fetched_branch_control_flow,
              s.branch_metadata.decode_control_flow)
    if pipelined:
      s.connect(s.request_prediction_conditional, s.branch_metadata.decode_conditional)
    else:
      s.connect(s.observe_fetched_branch_conditional,
                s.branch_metadata.decode_conditional)
    s.connect(s.observe_fetched_branch_is_call, s.branch_metadata.decode_is_call)
    s.connect(s.observe_fetched_branch_is_return,
              s.branch_metadata.decode_is_return)

    @s.combinational
    def observe_instruction():
      s.observe_fetched_branch_call.v = (
          s.fetch_msg.write_call and s.drop_unit.output_data.stat == MemMsgStatus.OK)

    @s.combinational
    def handle_f1():
      s.fetch_val.write_call.v = 0
      s.fetch_val.write_data.v = 0
      s.fetch_msg.write_call.v = 0
      s.fetch_msg.write_data.v = 0
      s.drop_unit.output_call.v = 0

      if s.check_redirect_redirect:
        # invalidate the output
        s.peek_rdy.v = 0
        # write a 0 into the valid register
        s.fetch_val.write_call.v = 1
      else:
        s.peek_rdy.v = s.fetch_val.read_data

        if s.drop_unit.output_rdy and (not s.fetch_val.read_data or
                                       s.take_call):
          s.fetch_val.write_call.v = 1
          s.fetch_val.write_data.v = 1
          s.fetch_msg.write_call.v = 1
          s.drop_unit.output_call.v = 1

          s.fetch_msg.write_data.hdr_pc.v = s.pc.read_data
          if s.drop_unit.output_data.stat != MemMsgStatus.OK:
            s.fetch_msg.write_data.hdr_status.v = PipelineMsgStatus.PIPELINE_MSG_STATUS_EXCEPTION_RAISED
            if s.drop_unit.output_data.stat == MemMsgStatus.ADDRESS_MISALIGNED:
              s.fetch_msg.write_data.exception_info_mcause.v = ExceptionCode.INSTRUCTION_ADDRESS_MISALIGNED
            elif s.drop_unit.output_data.stat == MemMsgStatus.ACCESS_FAULT:
              s.fetch_msg.write_data.exception_info_mcause.v = ExceptionCode.INSTRUCTION_ACCESS_FAULT
            # save the faulting PC as mtval
            s.fetch_msg.write_data.exception_info_mtval.v = s.pc.read_data
          else:
            s.fetch_msg.write_data.hdr_status.v = PipelineMsgStatus.PIPELINE_MSG_STATUS_VALID
            s.fetch_msg.write_data.inst.v = s.inst_from_mem
            s.fetch_msg.write_data.pc_succ.v = s.pc.write_data
        elif s.take_call:
          # someone is calling, but we are stalled, so give them output but
          # unset valid
          s.fetch_val.write_call.v = 1
          s.fetch_val.write_data.v = 0

    # handle_f0
    s.connect(s.mem_send_msg.type_, int(MemMsgType.READ))

    @s.combinational
    def write_addr():
      s.mem_send_msg.addr.v = s.pc.write_data

    s.connect(s.mem_send_msg.len_, ilen_bytes)
    # can only send it if advancing
    s.connect(s.mem_send_call, s.advance_f0)

  def line_trace(s):
    pc = s.pc.read_data.hex()[2:]
    empty = ' ' * len(pc)
    if s.advance_f1:
      trace = pc
    elif s.peek_rdy:
      trace = '#{}'.format(empty[1:])
    else:
      trace = empty
    return trace
