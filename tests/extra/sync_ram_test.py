"""Read, write, and collision semantics of the shared 1R1W RAM."""

import pytest
from pymtl import SimulationTool
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface, SynchronousRAMLayout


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


@pytest.mark.parametrize('forward,gate', [(False, False), (True, False), (True, True)])
def test_padded_storage(forward, gate):
  """Use all seven logical bits on a 20-bit RAM, including a same-edge write."""
  layout = SynchronousRAMLayout(lane_bits=20, gate_forward_data=gate)
  ram = SynchronousRAM(SynchronousRAMInterface(
      7, 4, 1, 1, write_forwarding=forward, layout=layout, inspect=True))
  ram.elaborate()
  sim = SimulationTool(ram)
  sim.reset()
  assert ram.write_data[0].nbits == ram.read_result_data[0].nbits == 7
  assert ram.regs[0].nbits == 20

  ram.inspect_index.v = 1
  ram.set_read_address_addr[0].v = 1
  ram.write_call[0].v = 1
  ram.write_addr[0].v = 1
  ram.write_data[0].v = 0x41
  sim.cycle()
  ram.write_data[0].v = 0x7e
  sim.cycle()
  assert ram.read_result_data[0] == (0x7e if forward else 0x41)
  assert ram.inspect_word == 0x7e
  assert ram.regs[1] == 0x7e

  ram.write_addr[0].v = 2
  ram.write_data[0].v = 0x03
  sim.cycle()
  assert ram.read_result_data[0] == 0x7e
  ram.set_read_address_addr[0].v = 2
  ram.write_call[0].v = 0
  ram.write_data[0].v = 0x7f
  sim.cycle()
  assert ram.read_result_data[0] == 0x03


def test_storage_shapes():
  """A different physical width needs a distinct translated module."""
  names = []
  padded = SynchronousRAMLayout(lane_bits=20, narrow_bits=2)
  gated = SynchronousRAMLayout(lane_bits=20, narrow_bits=2, gate_forward_data=True)
  assert [padded.storage_bits(w) for w in (2, 7, 20, 35, 108)] == [2, 20, 20, 40, 120]
  for layout in (None, SynchronousRAMLayout(), padded, gated):
    ram = SynchronousRAM(SynchronousRAMInterface(
        7, 4, 1, 1, write_forwarding=True, layout=layout))
    ram.elaborate()
    names.append(ram.class_name)
  assert names[0] == names[1]
  assert len(set(names)) == 3
  with pytest.raises(ValueError):
    SynchronousRAMInterface(7, 4, 1, 1, layout=SynchronousRAMLayout(lane_bits=0))
  with pytest.raises(ValueError):
    SynchronousRAMInterface(8, 4, 1, 1, byte_enable=True, layout=padded)
  with pytest.raises(ValueError):
    SynchronousRAMInterface(7, 4, 2, 1, layout=padded)
