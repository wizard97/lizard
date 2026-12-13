"""Exercise each split-port component through its methods in isolation."""

from pymtl import SimulationTool
from lizard.cache.interface import Memory
from lizard.cache._split.arrays import CacheArrays
from lizard.cache._split.layout import Layout, IDLE
from lizard.cache._split.miss import MissEngine
from lizard.cache._split.pipeline import ProbePipeline
from lizard.cache._split.slots import RequestQueue


def boot(model):
  """Elaborate and reset model, then return its simulation driver."""
  model.elaborate()
  sim = SimulationTool(model)
  sim.reset()
  sim.eval_combinational()
  return sim


def test_same_edge_forwarding():
  queue = RequestQueue(Layout(9, 6, 2, 23), overlap=True)
  sim = boot(queue)
  queue.status_state.v = IDLE
  queue.mb_send_store_msg.v = Memory.req.mk_wr(0, 0x400, 0, 0xabcd)
  queue.mb_send_load_msg.v = Memory.req.mk_rd(0, 0x400, 0)
  queue.mb_send_load_call.v = 1
  queue.mb_send_store_call.v = 1
  sim.eval_combinational()
  assert queue.mb_send_load_rdy and queue.mb_send_store_rdy
  assert queue.incoming_candidate and queue.incoming_hazard
  sim.cycle()
  queue.mb_send_load_call.v = 0
  queue.mb_send_store_call.v = 0
  queue.picked_ld.v = 0
  queue.picked_valid.v = 1
  sim.eval_combinational()
  assert queue.picked_forward and queue.picked_conflict
  sim.cycle()
  sim.cycle()
  assert queue.responses_pending and int(queue.responses_data) == 0xabcd


def test_four_store_lanes():
  """A full store queue forwards each byte from its youngest writer."""
  queue = RequestQueue(Layout(9, 6, 2, 23), overlap=True)
  sim = boot(queue)
  queue.status_state.v = IDLE
  queue.mb_send_store_call.v = 1
  # Overwrite parts of the first word. The byte at offset 3 has three
  # potential writers. Each store must keep its original shifted payload.
  stores = [(0, 0, 0x1122334455667788), (2, 2, 0xaabb),
            (3, 1, 0xcc), (6, 2, 0xddee)]
  for offset, length, data in stores:
    queue.mb_send_store_msg.v = Memory.req.mk_wr(0, 0x400 + offset, length, data)
    sim.eval_combinational()
    assert queue.mb_send_store_rdy
    sim.cycle()
  queue.mb_send_store_call.v = 0
  queue.mb_send_load_msg.v = Memory.req.mk_rd(0, 0x400, 0)
  queue.mb_send_load_call.v = 1
  sim.eval_combinational()
  assert queue.mb_send_load_rdy and not queue.mb_send_store_rdy
  sim.cycle()
  queue.mb_send_load_call.v = 0
  queue.picked_ld.v = 0
  queue.picked_valid.v = 1
  for i, (offset, length, data) in enumerate(stores):
    queue.probed_st.v = 4 + i
    sim.eval_combinational()
    assert int(queue.probed_store_data) == data << (8 * offset)
  assert queue.picked_forward
  sim.cycle()
  sim.cycle()
  assert queue.responses_pending
  assert int(queue.responses_data) == 0xddee3344ccbb7788


def test_buffered_hits():
  """Four outstanding hits keep their own size, offset and transaction tag."""
  queue = RequestQueue(Layout(9, 6, 2, 23), overlap=True)
  sim = boot(queue)
  queue.status_state.v = IDLE
  queue.issue_fast.v = 1
  queue.mb_send_load_call.v = 1
  cases = [(7, 1, 0x88), (2, 2, 0x4433), (4, 4, 0x88776655),
           (0, 0, 0x8877665544332211)]
  # Stall consumption until all four slots contain a reply.
  for i, (offset, length, value) in enumerate(cases):
    request = Memory.req.mk_rd(i & 1, 0x400 + offset, length)
    request.data = i >> 1
    queue.mb_send_load_msg.v = request
    sim.eval_combinational()
    assert queue.mb_send_load_rdy
    sim.cycle()
    queue.probed_ld.v = i
    queue.resolve_load_hit.v = 1
    queue.resolve_word.v = 0x8877665544332211
  queue.mb_send_load_call.v = 0
  queue.issue_fast.v = 0
  sim.cycle()
  queue.resolve_load_hit.v = 0
  queue.resolve_word.v = 0
  sim.eval_combinational()
  assert not queue.mb_send_load_rdy
  for i, (offset, length, value) in enumerate(cases):
    assert int(queue.responses_reply) == 1 << i
    expected = Memory.resp.mk_rd(i & 1, length, value)
    expected.test = i >> 1
    assert int(queue.responses_data) == int(expected)
    queue.responses_reply_owner.v = 1 << i
    queue.retire_reply.v = 1
    sim.cycle()
  assert not queue.responses_pending


def test_probe_replay():
  pipe = ProbePipeline(Layout(9, 6, 2, 23), overlap=True, hints=True)
  sim = boot(pipe)
  pipe.status_state.v = IDLE
  pipe.incoming_candidate.v = 1
  pipe.incoming_hazard.v = 1
  pipe.incoming_slot.v = 2
  sim.eval_combinational()
  assert pipe.lookup_load_call and pipe.issue_fast
  sim.cycle()
  pipe.incoming_candidate.v = 0
  pipe.probed_ld_cached.v = 1
  sim.eval_combinational()
  assert int(pipe.probed_ld) == 2
  assert not pipe.compare_load_valid and not pipe.start_call
  assert not pipe.mb_recv_load_rdy


def test_array_install():
  # Compare both tag copies after installing the same line into one way.
  arrays = CacheArrays(Layout(9, 6, 2, 23), inspect=False)
  sim = boot(arrays)
  arrays.service_active.v = 3
  arrays.service_way.v = 1
  arrays.service_tag.v = 7
  arrays.service_beat.v = 7
  arrays.service_data.v = 0x4455
  arrays.service_fill.v = 1
  arrays.service_install.v = 1
  sim.cycle()
  arrays.service_install.v = 0
  arrays.service_fill.v = 0
  arrays.lookup_load_index.v = 3
  arrays.lookup_store_index.v = 3
  arrays.lookup_load_row.v = 3 * 8 + 7
  arrays.lookup_load_call.v = 1
  arrays.lookup_store_call.v = 1
  arrays.compare_load_valid.v = 1
  arrays.compare_store_valid.v = 1
  arrays.compare_load_tag.v = 7
  arrays.compare_store_tag.v = 7
  sim.cycle()
  assert arrays.compare_ld_hit and arrays.compare_st_hit
  assert int(arrays.compare_word) == 0x4455


def test_early_completion():
  layout = Layout(9, 6, 2, 23)
  miss = MissEngine(layout)
  sim = boot(miss)
  for _ in range(1 << layout.set_bits):
    sim.cycle()
  assert miss.status_state == IDLE
  miss.start_call.v = 1
  miss.start_req.v = Memory.req.mk_rd(0, 0x400, 0)
  miss.start_index.v = 0x400 >> layout.line_bits
  miss.start_slot.v = 2
  miss.start_cached.v = 1
  sim.cycle()
  miss.start_call.v = 0
  miss.mem_send_rdy.v = 1
  sim.eval_combinational()
  assert miss.mem_send_call and int(miss.mem_send_msg) == int(Memory.req.mk_rd(0, 0x400, 0))
  sim.cycle()
  miss.mem_send_rdy.v = 0
  miss.mem_recv_rdy.v = 1
  for beat in range(8):
    miss.mem_recv_msg.v = 0x1234 + beat
    sim.eval_combinational()
    assert miss.mem_recv_call and miss.status_locked
    assert bool(miss.service_install) == (beat == 7)
    assert bool(miss.completed_valid) == (beat == 0)
    if beat == 0:
      assert int(miss.completed_slot) == 2 and int(miss.completed_msg) == 0x1234
    sim.cycle()
  miss.mem_recv_rdy.v = 0
  sim.eval_combinational()
  assert not miss.completed_valid
  sim.cycle()
  assert miss.status_state == IDLE


if __name__ == '__main__':
  test_same_edge_forwarding()
  test_four_store_lanes()
  test_buffered_hits()
  test_probe_replay()
  test_array_install()
  test_early_completion()
  print('PASS split-port submodel checks')
