"""Core-side methods and the backing memory contract for Lizard caches."""

from lizard.bitutil import clog2
from lizard.core.rtl.backend.commit import DataFenceSpec
from lizard.mem.rtl.memory_bus import MemMsg, MemMsgStatus, MemMsgType, split_data_port_methods
from lizard.util.rtl.interface import Interface
from lizard.util.rtl.method import MethodSpec


# The processor uses a 64-bit word, one opaque bit and two response test bits.
Memory = MemMsg(opaque_nbits=1, test_nbits=2, addr_nbits=64, data_nbytes=8)

# Methods and registers carry Memory.req and Memory.resp. Derive the
# widths of individual data paths and control bits from those types.
ADDR_BITS = Memory.addr_nbits
WORD_BYTES = Memory.data_nbytes
WORD_BITS = Memory.req.data.nbits
OFFSET_BITS = clog2(WORD_BYTES)
LEN_BITS = Memory.req.len_.nbits
STATUS_BITS = Memory.resp.stat.nbits
READ = int(MemMsgType.READ)
WRITE = int(MemMsgType.WRITE)
MISALIGNED = int(MemMsgStatus.ADDRESS_MISALIGNED)
ACCESS_FAULT = int(MemMsgStatus.ACCESS_FAULT)

# The cache accepts READ and WRITE. Their low opcode bit selects a write.
WRITE_BIT = Memory.req.type_.slice.start
# Loads carry a second transaction tag bit in the unused request data.
# It returns in the low bit of the response test field.
LOAD_TAG_BIT = Memory.req.data.slice.start
# Preserve the backing memory's other test bit on uncached replies.
TEST_HIGH = Memory.resp.test.slice.stop - 1


def field_slice(field, start, stop):
  """Return a message slice for bits [start:stop] of a MemMsg field.

  field is a bit field such as Memory.req.addr. Both bounds are relative
  to that field, with start inclusive and stop exclusive.

  PyMTL emits one flat part-select for a constant slice. Slicing a field
  directly in a combinational block produces chained selects that Yosys
  can interpret relative to the wrong field.
  """
  assert 0 <= start < stop <= field.nbits
  return slice(field.slice.start + start, field.slice.start + stop)


def memory_methods():
  """A cache calls these methods on its backing store."""
  return (MethodSpec('mem_recv', rets={'msg': Memory.resp}),
          MethodSpec('mem_send', args={'msg': Memory.req}))


def events(data=False):
  """Return the event signals, including data-cache counters when data is true."""
  fields = dict(hit=1, miss=1, fill_wait=1)
  if data:
    fields.update(bypass=1, refill=1, writeback=1, hit_under_refill=1,
                  hit_under_writeback=1, writeback_fault=1)
  return MethodSpec('events', rets=fields, call=False, rdy=False)


class ICacheInterface(Interface):
  """Expose fetch request, response, invalidation and event methods."""
  def __init__(s):
    # A response can free the request slot on the same edge.
    super(ICacheInterface, s).__init__([
        MethodSpec('invalidate_instructions', rdy=False),
        MethodSpec('mb_recv_0', rets={'msg': Memory.resp}),
        MethodSpec('mb_send_0', args={'msg': Memory.req}),
        events(),
    ])


class DCacheInterface(Interface):
  """Describe the core and line-buffer methods of a data cache.

  address_bits sets the cacheable address width. inspect adds a byte probe
  for simulation. With line_bits omitted, requests use a single channel.
  Supplying line_bits selects split load and store channels and sets the
  line size to 1 << line_bits bytes. hints adds the split-port load forecast.
  """
  def __init__(s, address_bits, inspect=False, line_bits=None, hints=False):
    methods = [DataFenceSpec()]
    if line_bits is None:
      methods.extend([MethodSpec('mb_recv_1', rets={'msg': Memory.resp}),
                      MethodSpec('mb_send_1', args={'msg': Memory.req})])
    else:
      split = {m.name: m for m in split_data_port_methods(Memory)}
      # Admitted stores precede loads, including same-cycle forwarding.
      methods.extend(split[name] for name in (
          'mb_recv_store', 'mb_recv_load', 'mb_send_store', 'mb_send_load'))
      # The memory adapter pulls pending lines. Completion is independent
      # of acceptance, so a stalled write cannot block a secondary read.
      methods.extend([
          MethodSpec('take_write', rets={'address': address_bits, 'data': 8 << line_bits}),
          MethodSpec('take_read', rets={'address': address_bits}),
          MethodSpec('finish_write', args={'failed': 1}, rdy=False),
          MethodSpec('finish_read', args={'failed': 1}, rdy=False),
      ])
      if hints:
        methods.append(MethodSpec('load_hint', rets={'admit': 1, 'valid': 1, 'tag': 2},
                                  call=False, rdy=False))
    if inspect:
      methods.append(MethodSpec('inspect', args={'address': address_bits},
                                rets={'byte': 9}, call=False, rdy=False))
    super(DCacheInterface, s).__init__(methods + [events(data=True)])
