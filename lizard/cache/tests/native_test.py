"""Standalone PyMTL checks with known memory contents, no demo checkout required."""

from pymtl import Model, SimulationTool

from lizard.cache import DirectMappedDCache, ICache, SplitPortDCache
from lizard.cache.interface import Memory, WORD_BITS, field_slice
from lizard.core.rtl.proc import Proc, ProcInterface
from lizard.util.rtl.interface import Interface, UseInterface


class CachedCore(Model):
  """Check connections between the processor and the method-based caches."""

  def __init__(s):
    UseInterface(s, Interface([]))
    s.core = Proc(ProcInterface(), Memory)
    s.fetch = ICache(index_bits=9)
    s.data = SplitPortDCache(index_bits=9)
    for method in ('mb_send_0', 'mb_recv_0', 'invalidate_instructions'):
      s.connect_m(getattr(s.core, method), getattr(s.fetch, method))
    for method in ('mb_send_load', 'mb_recv_load', 'mb_send_store',
                   'mb_recv_store', 'data_fence'):
      s.connect_m(getattr(s.core, method), getattr(s.data, method))


def test_core_methods():
  CachedCore().elaborate()


def boot(cache):
  """Elaborate and reset cache, then return its simulation driver."""
  cache.elaborate()
  sim = SimulationTool(cache)
  sim.reset()
  sim.eval_combinational()
  return sim


def test_message_slices():
  # Different low bits in addr and data catch a slice relative to the
  # whole message. Also check the exclusive upper bound of a field.
  req = Memory.req.mk_wr(1, 0xabcde01234567895, 1, 0x02)
  addr = Memory.req.addr
  assert int(req[field_slice(addr, 0, 3)]) == 5
  assert int(req[field_slice(addr, 12, 20)]) == 0x67
  assert int(req[field_slice(addr, addr.nbits - 8, addr.nbits)]) == 0xab


def test_fetch():
  for beats in (2, 8):
    cache = ICache(index_bits=9, line_bits=4 if beats == 2 else 6)
    sim = boot(cache)
    cache.mem_send_rdy.v = 1
    # Admit a request during the reset scrub and select the last 32-bit instruction.
    address = 0x400 + 8*beats - 4
    cache.mb_send_0_msg.v = Memory.req.mk_rd(1, address, 4)
    cache.mb_send_0_call.v = 1
    sim.cycle()
    cache.mb_send_0_call.v = 0
    count = 0
    for cycle in range(600):
      if cache.mem_send_call:
        assert int(cache.mem_send_msg) == int(Memory.req.mk_rd(0, 0x400 + 8*count, 0))
        sim.cycle()
        cache.mem_recv_rdy.v = 1
        cache.mem_recv_msg.v = ((0xaabb0000 + count) << 32) | count
        count += 1
        sim.cycle()
        cache.mem_recv_rdy.v = 0
      elif cache.mb_recv_0_rdy:
        break
      else:
        sim.cycle()
    assert count == beats and cache.mb_recv_0_rdy
    assert int(cache.mb_recv_0_msg) == int(Memory.resp.mk_rd(1, 4, 0xaabb0000 + beats - 1))
    cache.mb_send_0_call.v = 1
    cache.mb_recv_0_call.v = 1
    sim.cycle()
    assert cache.mb_recv_0_rdy and cache.events_hit


def check_data(cache, split, beats):
  """Test a cold store, a stalled load and a dirty eviction on cache.

  split selects separate load and store methods. beats gives the number
  of backing memory words in one line.
  """
  sim = boot(cache)
  send_call = cache.mb_send_load_call if split else cache.mb_send_1_call
  send_msg = cache.mb_send_load_msg if split else cache.mb_send_1_msg
  recv_call = cache.mb_recv_load_call if split else cache.mb_recv_1_call
  recv_rdy = cache.mb_recv_load_rdy if split else cache.mb_recv_1_rdy
  recv_msg = cache.mb_recv_load_msg if split else cache.mb_recv_1_msg
  store_msg = cache.mb_send_store_msg if split else send_msg
  store_call = cache.mb_send_store_call if split else send_call
  address = 0x400 + 8*(beats-1)
  cache.mem_send_rdy.v = 1
  ack_call = cache.mb_recv_store_call if split else recv_call
  ack_rdy = cache.mb_recv_store_rdy if split else recv_rdy
  ready = cache.mb_send_store_rdy if split else cache.mb_send_1_rdy
  for cycle in range(1100):
    if ready:
      break
    sim.cycle()
  assert ready
  cache.inspect_address.v = address + 3
  # Write a byte into the last beat of a cold line.
  store = Memory.req.mk_wr(0, address + 3, 1, 0xab)
  store_msg.v = store
  store_call.v = 1
  sim.cycle()
  store_call.v = 0
  acknowledgments = 0

  def store_cycle():
    sim.eval_combinational()
    ack_call.v = ack_rdy
    taken = int(ack_rdy)
    sim.cycle()
    ack_call.v = 0
    return taken

  count = 0
  for cycle in range(100):
    if cache.mem_send_call:
      assert int(cache.mem_send_msg) == int(Memory.req.mk_rd(0, 0x400 + 8*count, 0))
      acknowledgments += store_cycle()
      cache.mem_recv_rdy.v = 1
      for i in range(beats if split else 1):
        cache.mem_recv_msg.v = 0x1234000000000000 + count
        count += 1
        acknowledgments += store_cycle()
      cache.mem_recv_rdy.v = 0
    elif cache.inspect_byte[8]:
      break
    else:
      acknowledgments += store_cycle()
  assert count == beats and int(cache.inspect_byte) == 0x1ab
  for i in range(5):
    acknowledgments += store_cycle()

  assert acknowledgments == 1
  # Both load-tag bits must survive a hit and a stalled response.
  recv_call.v = 0
  load = Memory.req.mk_rd(1, address, 0)
  load.data = 1
  send_msg.v = load
  send_call.v = 1
  sim.cycle()
  send_call.v = 0
  expected = 0x12340000ab000000 + beats - 1
  reply = Memory.resp.mk_rd(1, 0, expected)
  reply.test = 1
  for i in range(3):
    assert recv_rdy and int(recv_msg) == int(reply)
    sim.cycle()
  recv_call.v = 1
  cache.data_fence_request.v = 1
  sim.cycle()
  recv_call.v = 0

  # Check the entire dirty victim, including the untouched beats.
  written = []
  for cycle in range(2500):
    if cache.data_fence_done:
      break
    if split and cache.take_write_rdy:
      cache.take_write_call.v = 1
      assert int(cache.take_write_address) == 0x400
      written.extend(int(cache.take_write_data[WORD_BITS*i:WORD_BITS*(i+1)]) for i in range(beats))
      sim.cycle()
      cache.take_write_call.v = 0
      cache.finish_write_call.v = 1
      sim.cycle()
      cache.finish_write_call.v = 0
    elif cache.mem_send_call:
      assert cache.events_writeback
      assert int(cache.mem_send_msg.addr) == 0x400 + len(written)*8
      written.append(int(cache.mem_send_msg.data))
      sim.cycle()
      cache.mem_recv_rdy.v = 1
      cache.mem_recv_msg.v = 0
      sim.cycle()
      cache.mem_recv_rdy.v = 0
    else:
      sim.cycle()
  assert cache.data_fence_done and not cache.events_writeback_fault
  assert written == [0x1234000000000000 + i for i in range(beats-1)] + [expected]


def test_data():
  check_data(DirectMappedDCache(index_bits=9, inspect=True), False, 2)
  check_data(SplitPortDCache(index_bits=10, overlap=True, hints=False,
                             mask_only_writes=True, inspect=True), True, 8)
  for overlap in (False, True):
    check_data(SplitPortDCache(index_bits=10, overlap=overlap, hints=overlap, inspect=True), True, 8)


if __name__ == '__main__':
  test_core_methods()
  test_message_slices()
  test_fetch()
  test_data()
  print('PASS native PyMTL cache checks')
