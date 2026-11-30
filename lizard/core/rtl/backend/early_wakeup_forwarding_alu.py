from pymtl import *
from lizard.config.general import *
from lizard.core.rtl.backend.alu import ALUStage, ALUDropController
from lizard.core.rtl.backend.result_reservation import ReserveResultMethod
from lizard.core.rtl.controlflow import KillType
from lizard.core.rtl.messages import DEFAULT_BACKEND_TYPES
from lizard.util.rtl.arbiters import ArbiterInterface, PriorityArbiter
from lizard.util.rtl.interface import IncludeAll, Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.pipeline_stage import PipelineStageInterface
from lizard.util.rtl.register import Register, RegisterInterface


# One reservation can be in each of dispatch, execute, and writeback.
# Using only registered credits allows three successive admissions without
# depending on the current writeback grant.
ALU_RESULT_SLOTS = 3


class EarlyWakeupForwardingALU(Model):
  """Execute reserved operations independently of shared writeback grants."""

  def __init__(s, types=DEFAULT_BACKEND_TYPES):
    slots = ALU_RESULT_SLOTS
    message = types.execute()
    # PyMTL 2 cannot translate field references through an array of structs.
    rd = message._bitfields['rd']
    rd_lo, rd_hi = rd.start, rd.stop
    rd_valid = message._bitfields['rd_val'].start
    value = message._bitfields['result']
    value_lo, value_hi = value.start, value.stop
    UseInterface(s, Interface(
        [ReserveResultMethod(types.preg_nbits)],
        bases=[IncludeAll(PipelineStageInterface(message, KillType(types.spec_nbits)))]))
    s.require(
        MethodSpec('in_peek', args=None, rets={'msg': types.dispatch()},
                   call=False, rdy=True),
        MethodSpec('in_take', args=None, rets=None, call=True, rdy=False),
        MethodSpec('wake_next', args={'tag': types.preg_nbits}, rets=None,
                   call=True, rdy=False),
        MethodSpec('forward', args={'tag': types.preg_nbits, 'value': XLEN}, rets=None,
                   call=True, rdy=False, count=slots + 1),
    )

    s.alu = ALUStage(types)
    s.reserved = Wire(slots)
    s.reserved_reg = Register(RegisterInterface(Bits(slots)), reset_value=0)
    s.connect(s.reserved, s.reserved_reg.read_data)
    s.free = Wire(slots)
    s.live = Wire(slots)
    s.wb_mask = Wire(slots)
    s.wb_mask_reg = Register(RegisterInterface(Bits(slots), enable=True), reset_value=0)
    s.connect(s.wb_mask, s.wb_mask_reg.read_data)
    s.connect(s.wb_mask_reg.write_call, s.take_call)
    s.wb_grant = Wire(slots)
    s.executing = Wire(1)
    s.occupied = [Wire(1) for _ in range(slots)]
    s.result = [Wire(message) for _ in range(slots)]
    s.occupied_reg = [Register(RegisterInterface(1), reset_value=0)
                      for _ in range(slots)]
    s.result_reg = [Register(RegisterInterface(message, enable=True))
                    for _ in range(slots)]
    s.checked = [Wire(message) for _ in range(slots)]
    s.masked_result = [Wire(message) for _ in range(slots)]
    s.reserve_arb = PriorityArbiter(ArbiterInterface(slots))
    s.wb_arb = PriorityArbiter(ArbiterInterface(slots))
    s.wb_priority_arb = PriorityArbiter(ArbiterInterface(slots))

    s.connect(s.reserve_arb.grant_reqs, s.free)
    s.connect(s.wb_arb.grant_reqs, s.live)
    s.connect(s.alu.process_in_, s.in_peek_msg)
    s.connect(s.in_take_call, s.executing)
    s.connect(s.alu.process_call, s.executing)
    s.connect(s.wake_next_tag, s.reserve_result_tag)

    s.executed = Wire(message)
    s.connect(s.executed, s.alu.process_out)

    @s.combinational
    def accept():
      s.reserve_result_rdy.v = s.free != 0
      s.wake_next_call.v = (s.reserve_result_call and s.reserve_result_rdy and
                            s.reserve_result_dst_valid)
      s.executing.v = s.in_peek_rdy and s.reserved != 0
      s.forward_call[0].v = s.executing and s.executed.rd_val
      s.forward_tag[0].v = s.executed.rd
      s.forward_value[0].v = s.executed.result

    @s.combinational
    def select_writeback():
      s.wb_priority_arb.grant_reqs.v = s.live & s.wb_mask
      s.wb_grant.v = (s.wb_priority_arb.grant_grant
                      if s.wb_priority_arb.grant_grant != 0 else s.wb_arb.grant_grant)
      s.peek_rdy.v = s.live != 0
      for i in range(slots):
        s.masked_result[i].v = s.checked[i] if s.wb_grant[i] else 0
      s.peek_msg.v = 0
      for i in range(slots):
        s.peek_msg.v = s.peek_msg | s.masked_result[i]

    @s.combinational
    def track_reservation():
      s.reserved_reg.write_data.v = (s.reserve_arb.grant_grant
          if s.reserve_result_call and s.reserve_result_rdy else 0)
      # The write enable rotates priority only when shared writeback drains a result.
      s.wb_mask_reg.write_data.v = ~((s.wb_grant - 1) | s.wb_grant)

    s.drop = [ALUDropController(s.alu.interface) for _ in range(slots)]
    for i in range(slots):
      s.connect(s.occupied[i], s.occupied_reg[i].read_data)
      s.connect(s.result[i], s.result_reg[i].read_data)
      s.connect(s.drop[i].check_msg, s.kill_notify_msg)
      s.connect(s.drop[i].check_in_, s.result[i])
      s.connect(s.checked[i], s.drop[i].check_out)

      @s.combinational
      def lookup(i=i, port=i + 1):
        s.free[i].v = not s.occupied[i]
        s.live[i].v = s.occupied[i] and not s.reserved[i] and s.drop[i].check_keep
        s.forward_call[port].v = s.live[i] and s.checked[i][rd_valid]
        s.forward_tag[port].v = s.checked[i][rd_lo:rd_hi]
        s.forward_value[port].v = s.checked[i][value_lo:value_hi]

      @s.combinational
      def retain_result(i=i):
        s.occupied_reg[i].write_data.v = 0
        s.result_reg[i].write_call.v = 0
        s.result_reg[i].write_data.v = s.checked[i]
        if s.reserve_result_call and s.reserve_arb.grant_grant[i]:
          s.occupied_reg[i].write_data.v = 1
        elif s.reserved[i]:
          # A redirect can kill the dispatch register before it executes.
          s.occupied_reg[i].write_data.v = s.executing
          s.result_reg[i].write_call.v = s.executing and not s.reset
          s.result_reg[i].write_data.v = s.executed
        elif s.occupied[i]:
          s.occupied_reg[i].write_data.v = s.live[i] and not (
              s.take_call and s.wb_grant[i])
          s.result_reg[i].write_call.v = not s.reset

  def line_trace(s):
    return s.alu.line_trace()
