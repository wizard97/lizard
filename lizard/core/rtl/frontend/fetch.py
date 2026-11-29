from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.drop_unit import DropUnit, DropUnitInterface
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.mem.rtl.memory_bus import MemMsgType, MemMsgStatus
from lizard.core.rtl.messages import FetchMsg, PipelineMsgStatus
from lizard.core.rtl.frontend.branch_predictor.interface import BranchPredictorInterface
from lizard.core.rtl.frontend.branch_predictor.metadata import BranchMetadataDecoder
from lizard.msg.codes import ExceptionCode
from lizard.config.general import *
from lizard.util.rtl.pipeline_stage import PipelineStageInterface


def FetchInterface():
  return PipelineStageInterface(FetchMsg(), None)


class Fetch(Model):

  def __init__(s, fetch_interface, MemMsg, enable_btb):
    UseInterface(s, fetch_interface)
    s.MemMsg = MemMsg
    xlen = XLEN
    ilen = ILEN
    ilen_bytes = ilen / 8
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
        BranchPredictorInterface()['predict_target'],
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

    @s.combinational
    def handle_advance():
      s.advance_f1.v = s.drop_unit.output_rdy and (not s.fetch_val.read_data or
                                                   s.take_call)
      s.advance_f0.v = not s.in_flight.read_data or s.drop_unit.drop_status_occurred or s.advance_f1

    s.connect(s.redirect_address.write_call, s.check_redirect_redirect)
    s.connect(s.redirect_address.write_data, s.check_redirect_target)

    @s.combinational
    def handle_redirect():
      # Hold the target while the drop unit waits for the older response.
      s.redirect_pending.write_call.v = s.check_redirect_redirect or s.advance_f0
      s.redirect_pending.write_data.v = not s.advance_f0
      s.predict_target_pc.v = s.pc.read_data
      s.drop_unit.drop_call.v = s.check_redirect_redirect and s.in_flight.read_data
      s.pc.write_call.v = s.advance_f0
      if s.check_redirect_redirect:
        s.pc.write_data.v = s.check_redirect_target
      elif s.redirect_pending.read_data:
        s.pc.write_data.v = s.redirect_address.read_data
      elif s.predict_target_valid and enable_btb:
        s.pc.write_data.v = s.predict_target_target
      else:
        s.pc.write_data.v = s.pc.read_data + ilen_bytes

    s.connect(s.in_flight.write_data, 1)
    s.connect(s.in_flight.write_call, s.advance_f0)
    s.connect(s.peek_msg, s.fetch_msg.read_data)
    s.require(BranchPredictorInterface()['observe_fetched_branch'])
    s.branch_metadata = BranchMetadataDecoder()
    s.connect(s.branch_metadata.decode_inst, s.inst_from_mem)
    s.connect(s.predict_target_is_return, s.branch_metadata.decode_is_return)
    s.connect(s.predict_target_jalr_imm_is_zero,
              s.branch_metadata.decode_jalr_imm_is_zero)
    s.connect(s.observe_fetched_branch_control_flow,
              s.branch_metadata.decode_control_flow)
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
