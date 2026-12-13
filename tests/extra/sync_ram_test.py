"""Read, write, and collision semantics of the shared 1R1W RAM."""

from pymtl import SimulationTool
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


def make_ram(**options):
  """Build a four-word test RAM with options forwarded to SynchronousRAMInterface."""
  ram = SynchronousRAM(SynchronousRAMInterface(32, 4, 1, 1, **options))
  ram.elaborate()
  sim = SimulationTool(ram)
  sim.reset()
  ram.write_addr[0].v = 2
  ram.set_read_address_addr[0].v = 2
  ram.write_call[0].v = 1
  ram.write_data[0].v = 0x11223344
  return ram, sim


def test_read_enable_and_byte_mask():
  ram, sim = make_ram(read_enable=True, byte_enable=True, inspect=True)
  ram.inspect_index.v = 2
  ram.write_mask[0].v = 0xf
  sim.cycle()
  ram.set_read_address_call[0].v = 1
  ram.write_data[0].v = 0xaabbccdd
  ram.write_mask[0].v = 0x5
  sim.cycle()
  assert ram.read_result_data[0] == 0x11223344
  assert ram.inspect_word == 0x11bb33dd
  ram.set_read_address_call[0].v = 0
  ram.write_mask[0].v = 0
  sim.cycle()
  assert ram.read_result_data[0] == 0x11223344
  ram.set_read_address_call[0].v = 1
  ram.write_call[0].v = 0
  sim.cycle()
  assert ram.read_result_data[0] == 0x11bb33dd


def test_default_and_forwarded_collisions():
  for forward in (False, True):
    ram, sim = make_ram(write_forwarding=forward)
    sim.cycle()
    ram.write_data[0].v = 0x55667788
    sim.cycle()
    assert ram.read_result_data[0] == (0x55667788 if forward else 0x11223344)
    ram.write_call[0].v = 0
    sim.cycle()
    assert ram.read_result_data[0] == 0x55667788
