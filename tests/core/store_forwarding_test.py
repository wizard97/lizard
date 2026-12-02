import pytest
from pymtl import SimulationTool, TranslationTool

from lizard.config.general import StoreForwardingMode
from lizard.core.rtl.memoryflow import MemoryFlowManager, MemoryFlowManagerInterface
from lizard.mem.rtl.memory_bus import MemoryBusInterface


@pytest.mark.parametrize('translate', [False, True])
@pytest.mark.parametrize('mode', [StoreForwardingMode.SINGLE, StoreForwardingMode.BYTE])
def test_forwarding_mixed_store_sizes(mode, translate):
  bus = MemoryBusInterface(2, 1, 2, 64, 8)
  interface = MemoryFlowManagerInterface(64, 8, 4, 4, store_forwarding=True)
  mem = MemoryFlowManager(interface, bus.MemMsg, 2, forward_ram_bits=23,
                          forwarding_mode=mode, age_ordered_hazards=False)
  if translate:
    mem = TranslationTool(mem)
  mem.elaborate()
  sim = SimulationTool(mem)
  sim.reset()

  def address(slot, sequence, addr, size):
    mem.enter_store_address_id_.v = slot
    mem.enter_store_address_seq.v = sequence
    mem.enter_store_address_addr.v = addr
    mem.enter_store_address_size.v = size
    mem.enter_store_address_call.v = 1
    sim.cycle()
    mem.enter_store_address_call.v = 0

  def data(slot, value):
    mem.enter_store_data_id_.v = slot
    mem.enter_store_data_data.v = value
    mem.enter_store_data_call.v = 1
    sim.cycle()
    mem.enter_store_data_call.v = 0

  def lookup(live, expected):
    mem.store_pending_live_mask.v = live
    sim.eval_combinational()
    assert bool(mem.store_pending_forward_valid) == (expected is not None)
    if expected is not None:
      assert int(mem.store_pending_forward_data) & 0xffffffff == expected

  mem.get_head_rdy.v = 1
  mem.get_head_seq.v = 14
  mem.store_pending_seq.v = 2
  mem.store_pending_addr.v = 0x104
  mem.store_pending_size.v = 4
  address(0, 15, 0x100, 8)
  data(0, 0x76543210FEDCBA98)
  lookup(0b0001, 0x76543210)
  lookup(0b0011, None)  # An unresolved store address blocks forwarding.

  address(1, 0, 0x106, 2)
  lookup(0b0011, None)  # The younger writer has no data yet.
  data(1, 0x4567)
  merged = 0x45673210 if mode == StoreForwardingMode.BYTE else None
  lookup(0b0011, merged)

  address(2, 3, 0x104, 4)
  data(2, 0xDEADBEEF)
  lookup(0b0111, merged)  # Sequence 3 is younger than the load after wrap.
  assert mem.store_pending_pending

  address(3, 1, 0x800104, 4)
  data(3, 0x11223344)
  lookup(0b1011, None)  # An older store outside RAM blocks the bypass.
