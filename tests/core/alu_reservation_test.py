from pymtl import SimulationTool

from lizard.core.rtl.backend.early_wakeup_forwarding_alu import EarlyWakeupForwardingALU
from lizard.core.rtl.messages import AluFunc


def test_reservations_survive_writeback_backpressure():
  alu = EarlyWakeupForwardingALU()
  alu.elaborate()
  sim = SimulationTool(alu)
  sim.reset()

  def drive(reserve=None, execute=None, take=False, kill=0):
    alu.reserve_result_call.v = reserve is not None
    alu.reserve_result_tag.v = reserve or 0
    alu.reserve_result_dst_valid.v = bool(reserve)
    alu.in_peek_rdy.v = execute is not None
    alu.in_peek_msg.v = 0
    if execute is not None:
      tag, value, mask = execute
      alu.in_peek_msg.rd.v = tag
      alu.in_peek_msg.rd_val.v = bool(tag)
      alu.in_peek_msg.rs1.v = value - 1
      alu.in_peek_msg.imm.v = 1
      alu.in_peek_msg.alu_msg_func.v = AluFunc.ALU_FUNC_ADD
      alu.in_peek_msg.hdr_branch_mask.v = mask
    alu.take_call.v = take
    alu.kill_notify_msg.v = 0
    alu.kill_notify_msg.kill_mask.v = kill
    sim.eval_combinational()

  def forwarded():
    return {
        int(tag): int(value)
        for valid, tag, value in zip(alu.forward_call, alu.forward_tag, alu.forward_value)
        if valid
    }

  drive(reserve=1)
  assert alu.reserve_result_rdy and alu.wake_next_call
  assert not alu.in_take_call and forwarded() == {}
  sim.cycle()

  drive(reserve=2, execute=(1, 42, 0))
  assert alu.wake_next_tag == 2 and alu.in_take_call
  assert not alu.peek_rdy and forwarded() == {1: 42}
  sim.cycle()

  drive(reserve=3, execute=(2, 43, 0))
  assert alu.wake_next_tag == 3 and alu.peek_msg.rd == 1
  assert forwarded() == {1: 42, 2: 43}
  sim.cycle()

  drive(execute=(3, 44, 1))
  assert not alu.reserve_result_rdy and alu.in_take_call
  assert alu.peek_msg.rd == 1
  assert forwarded() == {1: 42, 2: 43, 3: 44}
  sim.cycle()

  drive(take=True)
  # The shared writeback grant does not grant a same-cycle credit.
  assert not alu.reserve_result_rdy and alu.peek_msg.rd == 1
  assert forwarded() == {1: 42, 2: 43, 3: 44}
  sim.cycle()

  drive(reserve=4, take=True)
  assert alu.reserve_result_rdy and alu.peek_msg.rd == 2
  assert forwarded() == {2: 43, 3: 44}
  sim.cycle()

  # The dispatch register drops the pending op on a redirect. The
  # completion queue also drops a buffered result under the same mask.
  drive(kill=1)
  assert not alu.in_take_call and not alu.peek_rdy
  assert forwarded() == {}
  sim.cycle()

  drive(reserve=0)
  assert alu.reserve_result_rdy and not alu.wake_next_call
  sim.cycle()

  drive(execute=(0, 99, 0))
  assert alu.in_take_call and forwarded() == {}
  sim.cycle()

  drive(take=True)
  assert alu.peek_rdy and not alu.peek_msg.rd_val
  sim.cycle()
