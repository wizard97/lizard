from pymtl import *
from lizard.config.general import *
from lizard.core.rtl.backend.alu import ALUStage, ALUDropController
from lizard.core.rtl.controlflow import KillType
from lizard.core.rtl.messages import DispatchMsg, ExecuteMsg
from lizard.util.rtl.arbiters import ArbiterInterface, PriorityArbiter
from lizard.util.rtl.interface import IncludeAll, Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.pipeline_stage import PipelineStageInterface


# One reservation can be in each of dispatch, execute, and writeback.
# Using only registered credits allows three successive admissions without
# depending on the current writeback grant.
ALU_RESULT_SLOTS = 3


def ALUReserveResultMethod():
  return MethodSpec(
      'reserve_result',
      args={'tag': PREG_IDX_NBITS, 'dst_valid': 1},
      rets=None,
      call=True,
      rdy=True,
  )


class ReservedALU(Model):
  """Execute reserved operations independently of shared writeback grants."""

  def __init__(s):
    slots = ALU_RESULT_SLOTS
    message = ExecuteMsg()
    # PyMTL 2 cannot translate field references through an array of structs.
    rd = message._bitfields['rd']
    rd_lo, rd_hi = rd.start, rd.stop
    rd_valid = message._bitfields['rd_val'].start
    value = message._bitfields['result']
    value_lo, value_hi = value.start, value.stop
    UseInterface(s, Interface(
        [ALUReserveResultMethod()],
        bases=[IncludeAll(PipelineStageInterface(message, KillType(MAX_SPEC_DEPTH)))]))
    s.require(
        MethodSpec('in_peek', args=None, rets={'msg': DispatchMsg()},
                   call=False, rdy=True),
        MethodSpec('in_take', args=None, rets=None, call=True, rdy=False),
        MethodSpec('wake_next', args={'tag': PREG_IDX_NBITS}, rets=None,
                   call=True, rdy=False),
        MethodSpec('forward', args={'tag': PREG_IDX_NBITS, 'value': XLEN}, rets=None,
                   call=True, rdy=False, count=slots + 1),
    )

    s.alu = ALUStage()
    s.reserved = Wire(slots)
    s.free = Wire(slots)
    s.live = Wire(slots)
    s.wb_mask = Wire(slots)
    s.wb_grant = Wire(slots)
    s.executing = Wire(1)
    s.occupied = [Wire(1) for _ in range(slots)]
    s.result = [Wire(message) for _ in range(slots)]
    s.checked = [Wire(message) for _ in range(slots)]
    s.masked_result = [Wire(message) for _ in range(slots)]
    s.reserve_arb = PriorityArbiter(ArbiterInterface(slots))
    s.wb_arb = PriorityArbiter(ArbiterInterface(slots))
    s.wb_priority_arb = PriorityArbiter(ArbiterInterface(slots))

    s.connect(s.reserve_arb.grant_reqs, s.free)
    s.connect(s.wb_arb.grant_reqs, s.live)
    if SPECULATIVE_LOAD_WAKEUP:
      s.load_bypass_src = InPort(2)
      s.load_bypass_value = InPort(XLEN)
      s.forwarded_input = Wire(DispatchMsg())
      s.connect(s.alu.process_in_, s.forwarded_input)

      @s.combinational
      def apply_load_bypass():
        s.forwarded_input.v = s.in_peek_msg
        if s.load_bypass_src[0]:
          s.forwarded_input.rs1.v = s.load_bypass_value
        if s.load_bypass_src[1]:
          s.forwarded_input.rs2.v = s.load_bypass_value
    else:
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

    @s.tick_rtl
    def track_reservation():
      if s.reset:
        s.reserved.n = 0
        s.wb_mask.n = 0
      else:
        s.reserved.n = (s.reserve_arb.grant_grant
                        if s.reserve_result_call and s.reserve_result_rdy else 0)
        if s.take_call:
          # Rotate writeback priority only when a result actually drains.
          s.wb_mask.n = ~((s.wb_grant - 1) | s.wb_grant)

    s.drop = [ALUDropController() for _ in range(slots)]
    for i in range(slots):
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

      @s.tick_rtl
      def retain_result(i=i):
        if s.reset:
          s.occupied[i].n = 0
        elif s.reserve_result_call and s.reserve_arb.grant_grant[i]:
          s.occupied[i].n = 1
        elif s.reserved[i]:
          # A redirect can kill the dispatch register before it executes.
          s.occupied[i].n = s.executing
          if s.executing:
            s.result[i].n = s.executed
        elif s.occupied[i]:
          s.occupied[i].n = s.live[i] and not (s.take_call and s.wb_grant[i])
          s.result[i].n = s.checked[i]

  def line_trace(s):
    return s.alu.line_trace()
