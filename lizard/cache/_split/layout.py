"""Address slices and state encodings shared by the split-port cache."""

from ..common import geometry
from ..interface import Memory, OFFSET_BITS, field_slice

# Four load slots followed by four stores. Slot IDs and the one-hot
# admission logic in RequestQueue assume these two groups of four.
LOAD_SLOTS = 4
STORE_SLOTS = 4
STORE_INDEX_BITS = (STORE_SLOTS - 1).bit_length()
SLOTS = LOAD_SLOTS + STORE_SLOTS
STORE_MASK = ((1 << STORE_SLOTS) - 1) << LOAD_SLOTS
SLOT_BITS = (SLOTS - 1).bit_length()
BANK_ROW_BITS = 9  # 512 words per SRAM bank


# Per-slot phases and the independent miss engine state. The writeback
# and refill states must stay contiguous for the range checks in bus().
FREE, QUEUED, PICKED, PROBE, RETRY, BACKGROUND, DONE = range(7)
(CLEAR, IDLE, WB_READ, WB_CAPTURE, WB_WAIT, SEND, RECEIVE, FINISH,
 UNC_SEND, UNC_RECV, SCAN_READ, SCAN_CHECK, SCAN_DONE, FAILED, SIDE) = range(15)


class Layout(object):
  """Derive address slices and bank counts for the split cache.

  index_bits sets capacity to 16 << index_bits bytes. line_bits counts
  the offset bits within a line. ways gives the number of lines per set.
  address_bits counts the low address bits used in the cache. Each bank
  holds 512 words, so the beat and upper set bits form its row index.
  """

  def __init__(self, index_bits, line_bits, ways, address_bits):
    self.ways = ways
    self.address_bits = address_bits
    self.line_bits = line_bits
    self.set_bits, self.beat_bits, self.tag_bits = geometry(
        index_bits, line_bits, ways, address_bits)
    # Each bank index uses the row bits left after selecting the beat.
    self.bank_bits = self.set_bits + self.beat_bits - BANK_ROW_BITS
    assert self.bank_bits >= 0
    self.banks = 1 << self.bank_bits
    self.mux_bits = max(1, self.bank_bits + (ways - 1))

    # Views of the request address used by the queue, probes and miss engine.
    tag_start = line_bits + self.set_bits
    addr = Memory.req.addr
    self.beat = field_slice(addr, OFFSET_BITS, line_bits)
    self.index = field_slice(addr, line_bits, tag_start)
    self.tag = field_slice(addr, tag_start, address_bits)
    self.word = field_slice(addr, OFFSET_BITS, address_bits)
    self.line = field_slice(addr, line_bits, address_bits)

  def __repr__(self):
    # PyMTL uses constructor arguments to specialize generated module names.
    return 'Layout(sets={},line={},ways={},address={})'.format(
        self.set_bits, self.line_bits, self.ways, self.address_bits)
