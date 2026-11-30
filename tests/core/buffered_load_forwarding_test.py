from pymtl import Bits, SimulationTool

from lizard.core.rtl.controlflow import KillType
from lizard.util.rtl.issue_queue import (AbstractIssueType, CompactingIssueQueue,
                                        IssueQueueInterface)


def test_buffered_load_notification_only_bypasses_selection():
  slot = AbstractIssueType(Bits(6), Bits(8), Bits(2))
  interface = IssueQueueInterface(slot(), KillType(2), 2)
  queue = CompactingIssueQueue(interface, 2, True,
                               bypass_last_notification=True)
  queue.elaborate()
  sim = SimulationTool(queue)
  sim.reset()

  queue.add_call.v = 1
  queue.add_value.v = 0
  queue.add_value.src0_val.v = 1
  queue.add_value.src0.v = 7
  queue.add_value.opaque.v = 42
  sim.cycle()
  queue.add_call.v = 0
  sim.eval_combinational()
  assert not queue.remove_rdy

  queue.notify_call[1].v = 1
  queue.notify_tag[1].v = 8
  sim.eval_combinational()
  assert not queue.remove_rdy

  queue.notify_tag[1].v = 7
  sim.eval_combinational()
  assert queue.remove_rdy and queue.remove_value.opaque == 42
  sim.cycle()

  queue.notify_call[1].v = 0
  sim.eval_combinational()
  assert not queue.remove_rdy

  queue.notify_call[1].v = 1
  queue.remove_call.v = 1
  sim.eval_combinational()
  assert queue.remove_rdy and queue.remove_value.opaque == 42
  sim.cycle()

  queue.notify_call[1].v = 0
  queue.remove_call.v = 0
  sim.eval_combinational()
  assert not queue.remove_rdy
