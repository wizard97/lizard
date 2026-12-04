from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.drop_unit import DropUnit, DropUnitInterface
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.mem.rtl.memory_bus import MemMsgType, MemMsgStatus
from lizard.core.rtl.messages import FetchMsg, PipelineMsgStatus
from lizard.core.rtl.frontend.imm_decoder import ImmDecoder, ImmDecoderInterface, ImmType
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
        MethodSpec(
            'btb_read',
            args={
                'key': XLEN,
            },
            rets={
                'value': XLEN,
                'valid': Bits(1)
            },
            call=False,
            rdy=False,
        ),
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

    s.advance_f1 = Wire(1)
    s.advance_f0 = Wire(1)
    s.redirect_pending = Wire(1)
    s.redirect_address = Wire(xlen)
    s.launch_redirect = Wire(1)
    s.launch_target = Wire(xlen)

    if NATIVE_CORE and PREDICTOR_MODE != 'baseline':
      s.late_direction_valid = InPort(1)
      s.late_taken = InPort(1)
      s.late_target_valid = InPort(1)
      s.late_target = InPort(xlen)
      s.late_ras_used = InPort(1)
      s.late_pending = Wire(1)
      s.late_redirect = Wire(1)
      s.late_successor = Wire(xlen)
      s.late_inst = Wire(ilen)
      s.late_is_conditional = Wire(1)
      s.late_is_jal = Wire(1)
      s.late_is_jalr = Wire(1)
      if LATE_DIRECTION_PREDICTOR == 'hashed-perceptron':
        s.late_disagrees = Wire(1)
      else:
        s.late_candidate = Wire(1)
      s.direct_jumps = Wire(1)
      s.relative_target = Wire(xlen)
      s.relative_fallthrough = Wire(xlen)
      s.corrected_valid = Wire(1)
      s.corrected_successor = Wire(xlen)
      s.late_immediate = ImmDecoder(ImmDecoderInterface(xlen))
      s.connect(s.late_inst, s.fetch_msg.read_data.inst)
      s.connect(s.direct_jumps, int(PREDICTOR_MODE in ('gshare-direct', 'gshare-precompute')))

      if PREDICTOR_MODE == 'gshare-precompute':
        s.connect(s.late_immediate.decode_inst, s.inst_from_mem)

        @s.combinational
        def early_immediate():
          s.late_immediate.decode_type_.v = (ImmType.IMM_TYPE_J if s.inst_from_mem[0:7] == 0x6f
                                            else ImmType.IMM_TYPE_B)

        @s.tick_rtl
        def capture_relative_target():
          if s.prediction_accept:
            s.relative_target.n = s.pc.read_data + s.late_immediate.decode_imm
            s.relative_fallthrough.n = s.pc.read_data + ilen_bytes
      else:
        s.connect(s.late_immediate.decode_inst, s.late_inst)

        @s.combinational
        def late_immediate():
          s.late_immediate.decode_type_.v = (ImmType.IMM_TYPE_J if s.late_is_jal
                                            else ImmType.IMM_TYPE_B)
          s.relative_target.v = s.fetch_msg.read_data.hdr_pc + s.late_immediate.decode_imm
          s.relative_fallthrough.v = s.fetch_msg.read_data.hdr_pc + ilen_bytes

      if LATE_DIRECTION_PREDICTOR == 'hashed-perceptron':
        @s.combinational
        def check_late_prediction():
          s.late_is_conditional.v = s.late_inst[0:7] == 0x63
          s.late_is_jal.v = s.late_inst[0:7] == 0x6f
          s.late_is_jalr.v = s.late_inst[0:7] == 0x67 and s.late_inst[12:15] == 0
          s.late_disagrees.v = 0
          s.late_successor.v = s.fetch_msg.read_data.pc_succ
          relative_differs = s.relative_target != s.fetch_msg.read_data.pc_succ
          fallthrough_differs = s.relative_fallthrough != s.fetch_msg.read_data.pc_succ
          indirect_differs = s.late_target != s.fetch_msg.read_data.pc_succ
          if s.late_is_conditional and s.late_direction_valid:
            if s.late_taken:
              s.late_successor.v = s.relative_target
              s.late_disagrees.v = relative_differs
            else:
              s.late_successor.v = s.relative_fallthrough
              s.late_disagrees.v = fallthrough_differs
          elif s.late_is_jal and s.direct_jumps:
            s.late_successor.v = s.relative_target
            s.late_disagrees.v = relative_differs
          elif (s.late_is_jal or s.late_is_jalr) and s.late_target_valid and not s.late_ras_used:
            s.late_successor.v = s.late_target
            s.late_disagrees.v = indirect_differs
          s.late_redirect.v = (s.late_pending and s.fetch_val.read_data and
                               not s.check_redirect_redirect and s.late_disagrees)
      else:
        @s.combinational
        def check_late_prediction():
          s.late_is_conditional.v = s.late_inst[0:7] == 0x63
          s.late_is_jal.v = s.late_inst[0:7] == 0x6f
          s.late_is_jalr.v = s.late_inst[0:7] == 0x67 and s.late_inst[12:15] == 0
          s.late_candidate.v = 0
          s.late_successor.v = s.fetch_msg.read_data.pc_succ
          if s.late_is_conditional and s.late_direction_valid:
            s.late_candidate.v = 1
            if s.late_taken:
              s.late_successor.v = s.relative_target
            else:
              s.late_successor.v = s.relative_fallthrough
          elif s.late_is_jal and s.direct_jumps:
            s.late_candidate.v = 1
            s.late_successor.v = s.relative_target
          elif (s.late_is_jal or s.late_is_jalr) and s.late_target_valid and not s.late_ras_used:
            s.late_candidate.v = 1
            s.late_successor.v = s.late_target
          s.late_redirect.v = (s.late_pending and s.fetch_val.read_data and
                               not s.check_redirect_redirect and s.late_candidate and
                               s.late_successor != s.fetch_msg.read_data.pc_succ)

      @s.combinational
      def route_late_prediction():
        s.launch_redirect.v = s.check_redirect_redirect or s.late_redirect
        s.launch_target.v = (s.check_redirect_target if s.check_redirect_redirect
                             else s.late_successor)
        # The branch itself is still valid for decode and rename.
        s.peek_msg.v = s.fetch_msg.read_data
        if s.late_redirect:
          s.peek_msg.pc_succ.v = s.late_successor
        elif s.corrected_valid:
          s.peek_msg.pc_succ.v = s.corrected_successor

      @s.tick_rtl
      def remember_late_prediction():
        # The RAM result belongs to the instruction accepted on the prior edge.
        s.late_pending.n = not s.reset and s.prediction_accept
        if s.reset or s.check_redirect_redirect or s.take_call or s.fetch_msg.write_call:
          s.corrected_valid.n = 0
        elif s.late_redirect:
          s.corrected_valid.n = 1
          s.corrected_successor.n = s.late_successor
    else:
      s.connect(s.launch_redirect, s.check_redirect_redirect)
      s.connect(s.launch_target, s.check_redirect_target)
      s.connect(s.peek_msg, s.fetch_msg.read_data)

    @s.combinational
    def handle_advance():
      s.advance_f1.v = s.drop_unit.output_rdy and (not s.fetch_val.read_data or
                                                   s.take_call)
      s.advance_f0.v = not s.in_flight.read_data or s.drop_unit.drop_status_occurred or s.advance_f1

    @s.tick_rtl
    def remember_redirect():
      # Hold the target while the drop unit waits for the older response.
      if s.reset:
        s.redirect_pending.n = 0
        s.redirect_address.n = 0
      elif s.launch_redirect:
        s.redirect_pending.n = not s.advance_f0
        s.redirect_address.n = s.launch_target
      elif s.advance_f0:
        s.redirect_pending.n = 0

    if NATIVE_CORE and PERCEPTRON_LOOKAHEAD == 'response':
      s.early_direction_valid = InPort(1)
      s.early_taken_direction = InPort(1)
      s.early_conditional = Wire(1)
      s.early_direction_pc = Wire(xlen)
      s.early_override = Wire(1)

      @s.combinational
      def select_conditional_target():
        # The instruction is usable only when the old fetch is being accepted.
        s.early_conditional.v = (s.early_direction_valid and s.advance_f1 and
                                 s.drop_unit.output_data.stat == MemMsgStatus.OK and
                                 s.inst_from_mem[0:7] == 0x63)
        if s.early_taken_direction:
          s.early_direction_pc.v = s.pc.read_data + s.late_immediate.decode_imm
        else:
          s.early_direction_pc.v = s.pc.read_data + ilen_bytes

      @s.combinational
      def handle_redirect():
        s.btb_read_key.v = s.pc.read_data
        s.drop_unit.drop_call.v = s.launch_redirect and s.in_flight.read_data
        s.pc.write_call.v = s.advance_f0
        guess = Bits(xlen, 0)
        if s.btb_read_valid and enable_btb:
          guess = s.btb_read_value
        else:
          guess = s.pc.read_data + ilen_bytes
        s.early_override.v = 0
        if s.launch_redirect:
          s.pc.write_data.v = s.launch_target
        elif s.redirect_pending:
          s.pc.write_data.v = s.redirect_address
        elif s.early_conditional:
          s.pc.write_data.v = s.early_direction_pc
          s.early_override.v = s.early_direction_pc != guess
        else:
          s.pc.write_data.v = guess
    else:
      @s.combinational
      def handle_redirect():
        s.btb_read_key.v = s.pc.read_data
        s.drop_unit.drop_call.v = s.launch_redirect and s.in_flight.read_data
        s.pc.write_call.v = s.advance_f0
        if s.launch_redirect:
          s.pc.write_data.v = s.launch_target
        elif s.redirect_pending:
          s.pc.write_data.v = s.redirect_address
        elif s.btb_read_valid and enable_btb:
          s.pc.write_data.v = s.btb_read_value
        else:
          s.pc.write_data.v = s.pc.read_data + ilen_bytes

    s.connect(s.in_flight.write_data, 1)
    s.connect(s.in_flight.write_call, s.advance_f0)
    if NATIVE_CORE:
      s.prediction_inst = OutPort(ILEN)
      s.prediction_accept = OutPort(1)
      s.connect(s.prediction_inst, s.inst_from_mem)

      @s.combinational
      def accept_prediction():
        s.prediction_accept.v = (s.fetch_msg.write_call and
                                s.drop_unit.output_data.stat == MemMsgStatus.OK)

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

    if NATIVE_CORE and FAST_BTB_BRAM:
      s.fast_btb_pc = OutPort(xlen)

      @s.combinational
      def look_ahead_btb():
        # Repeat the current read while its I-cache response is pending.
        # Training can replace that entry even while fetch is held.
        s.fast_btb_pc.v = s.pc.write_data if s.advance_f0 else s.pc.read_data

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
