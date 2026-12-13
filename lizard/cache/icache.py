"""Blocking fetch cache with one outstanding 64-bit refill beat."""

from pymtl import *
from lizard.bitutil import clog2
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.register import Register, RegisterInterface
from .interface import (
    ICacheInterface, memory_methods, MISALIGNED, ACCESS_FAULT, WORD_BITS, ADDR_BITS,
    OFFSET_BITS, STATUS_BITS, READ, Memory, field_slice)
from .common import CacheArray, geometry


INSTRUCTION_BITS = 32
INSTRUCTION_BYTES = INSTRUCTION_BITS // 8
INSTRUCTION_OFFSET = clog2(INSTRUCTION_BYTES)
EPOCH_BITS = 8
LAST_EPOCH = (1 << EPOCH_BITS) - 1


class ICache(Model):
  """Cache instruction fetches with one outstanding refill beat.

  index_bits sets total capacity to 16 << index_bits bytes.
  line_bits sets the line size to 1 << line_bits bytes.
  ways selects a direct-mapped cache (1) or tree pseudo-LRU (4).
  address_bits sets the number of low address bits accepted for fetch.
  A fetch with nonzero upper bits returns an access fault.

  The direct-mapped cache uses a valid vector. The four-way cache
  invalidates by advancing an epoch and scrubs the tags on wrap.
  """

  def __init__(s, index_bits=10, line_bits=4, ways=4, address_bits=23):
    assert ways in (1, 4)
    s.index_bits = index_bits
    sb, bb, tb = geometry(index_bits, line_bits, ways, address_bits)
    sets = 1 << sb
    last_set = sets - 1
    padding = ADDR_BITS - address_bits
    set_start = line_bits
    tag_start = set_start + sb
    last = (1 << bb) - 1
    IDLE, LOOKUP, SEND, RECEIVE, REPLY = range(5)

    UseInterface(s, ICacheInterface())
    s.require(*memory_methods())

    addr = Memory.req.addr
    word_index = field_slice(addr, OFFSET_BITS, tag_start)
    set_index = field_slice(addr, set_start, tag_start)
    fetch_address = field_slice(addr, 0, address_bits)
    misaligned = field_slice(addr, 0, INSTRUCTION_OFFSET)
    high_address = field_slice(addr, address_bits, ADDR_BITS)
    low_inst = field_slice(Memory.resp.data, 0, INSTRUCTION_BITS)
    high_inst = field_slice(Memory.resp.data, INSTRUCTION_BITS, WORD_BITS)
    s.state = Register(RegisterInterface(3))
    s.address = Register(RegisterInterface(address_bits))
    s.opaque = Register(RegisterInterface(1))
    s.fault = Register(RegisterInterface(STATUS_BITS))
    s.beat = Register(RegisterInterface(bb))
    s.fill_way = Register(RegisterInterface(2))
    s.cancel = Register(RegisterInterface(1))
    s.reply_word = Register(RegisterInterface(INSTRUCTION_BITS))
    s.reply_status = Register(RegisterInterface(STATUS_BITS))
    s.index = Wire(sb)
    s.tag = Wire(tb)
    s.accept = Wire(1)
    s.write = Wire(1)
    s.install = Wire(1)
    s.scrub = Wire(1)
    s.hit = Wire(1)
    s.hit_data = Wire(WORD_BITS)
    s.victim = Wire(2)
    s.status = Wire(STATUS_BITS)
    s.word = Wire(INSTRUCTION_BITS)

    # A consumed hit or buffered reply frees the request slot on the same edge.
    # Address bit 2 selects one instruction from the 64-bit RAM word.
    @s.combinational
    def handshake():
      s.index.v = s.address.read_data[line_bits:line_bits+sb]
      s.tag.v = s.address.read_data[line_bits+sb:address_bits]
      s.mb_recv_0_rdy.v = (s.state.read_data == REPLY or
                            (s.state.read_data == LOOKUP and not s.scrub and (s.fault.read_data != 0 or s.hit)))
      s.mb_send_0_rdy.v = not s.reset and (s.state.read_data == IDLE or (s.mb_recv_0_rdy and s.mb_recv_0_call))
      s.accept.v = s.mb_send_0_call and s.mb_send_0_rdy
      s.status.v = s.reply_status.read_data if s.state.read_data == REPLY else s.fault.read_data
      s.word.v = s.reply_word.read_data if s.state.read_data == REPLY else (
          s.hit_data[INSTRUCTION_BITS:WORD_BITS] if s.address.read_data[INSTRUCTION_OFFSET]
          else s.hit_data[0:INSTRUCTION_BITS])
      s.mb_recv_0_msg.type_.v = READ
      s.mb_recv_0_msg.opaque.v = s.opaque.read_data
      s.mb_recv_0_msg.test.v = 0
      s.mb_recv_0_msg.stat.v = s.status
      s.mb_recv_0_msg.len_.v = INSTRUCTION_BYTES
      s.mb_recv_0_msg.data.v = zext(s.word, WORD_BITS) if s.status == 0 else 0
      s.mem_send_call.v = s.state.read_data == SEND and s.mem_send_rdy
      s.mem_send_msg.type_.v = READ
      s.mem_send_msg.opaque.v = 0
      s.mem_send_msg.addr.v = concat(Bits(padding, 0), s.address.read_data[line_bits:address_bits],
                                     s.beat.read_data, Bits(OFFSET_BITS, 0))
      s.mem_send_msg.len_.v = 0
      s.mem_send_msg.data.v = 0
      s.mem_recv_call.v = s.state.read_data == RECEIVE and s.mem_recv_rdy
      s.write.v = s.mem_recv_call and s.mem_recv_msg.stat == 0

      # Refill data can arrive after invalidation. Only publish the tag if the
      # entire line arrived without cancellation.
      s.install.v = s.write and s.beat.read_data == last and not s.cancel.read_data and not s.scrub and not s.invalidate_instructions_call
      s.events_hit.v = s.state.read_data == LOOKUP and s.fault.read_data == 0 and s.hit and s.mb_recv_0_call
      s.events_miss.v = s.state.read_data == LOOKUP and not s.scrub and s.fault.read_data == 0 and not s.hit
      s.events_fill_wait.v = s.state.read_data == SEND or s.state.read_data == RECEIVE

    # Launch tag and data reads together for every way. The registered address
    # identifies their outputs on the following cycle.
    s.data = [CacheArray(WORD_BITS, sb + bb) for _ in range(ways)]
    s.tags = [CacheArray(tb + (EPOCH_BITS if ways == 4 else 0), sb) for _ in range(ways)]
    for w in range(ways):
      s.connect(s.data[w].lookup_call, s.accept)
      s.connect(s.data[w].lookup_index, s.mb_send_0_msg[word_index])
      s.connect(s.data[w].write_data, s.mem_recv_msg.data)
      s.connect(s.tags[w].lookup_call, s.accept)
      s.connect(s.tags[w].lookup_index, s.mb_send_0_msg[set_index])

      @s.combinational
      def write_word(w=w):
        s.data[w].write_call.v = s.write and s.fill_way.read_data == w
        s.data[w].write_addr.v = concat(s.index, s.beat.read_data)

    if ways == 1:
      s.valid_bits = Register(RegisterInterface(sets))
      s.lookup_valid = Register(RegisterInterface(1))
      s.connect(s.scrub, 0)
      s.connect(s.victim, 0)
      s.connect(s.hit_data, s.data[0].read_data)
      s.connect(s.tags[0].write_addr, s.index)
      s.connect(s.tags[0].write_data, s.tag)
      s.connect(s.tags[0].write_call, s.install)

      @s.combinational
      def direct_hit():
        s.hit.v = s.lookup_valid.read_data and s.tags[0].read_data == s.tag

      # Sample the valid bit alongside the synchronous tag lookup. A miss clears the
      # old line before its data is overwritten.
      @s.combinational
      def validity():
        s.valid_bits.write_data.v = s.valid_bits.read_data
        s.lookup_valid.write_data.v = s.lookup_valid.read_data
        if s.reset or s.invalidate_instructions_call:
          s.valid_bits.write_data.v = 0
        elif s.events_miss or s.install:
          s.valid_bits.write_data[s.index].v = s.install
        if s.accept:
          s.lookup_valid.write_data.v = (
              s.valid_bits.read_data[s.mb_send_0_msg[set_index]] and
              not s.invalidate_instructions_call)
    else:
      # Four-way tags carry an epoch. Incrementing it invalidates all ways at once.
      # On wrap, clear every row before reusing epoch 1.
      s.scrubbing = Register(RegisterInterface(1))
      s.connect(s.scrub, s.scrubbing.read_data)
      s.epoch = Register(RegisterInterface(EPOCH_BITS))
      s.row = Register(RegisterInterface(sb))
      s.invalidated = Register(RegisterInterface(1))
      s.valid = Wire(4)
      s.hits = Wire(4)
      s.plru = AsynchronousRAM(AsynchronousRAMInterface(3, sets, 1, 1))
      s.connect(s.plru.read_addr[0], s.index)
      s.recent = Wire(2)
      s.lru = Wire(3)
      s.connect(s.lru, s.plru.read_data[0])
      for w in range(4):
        @s.combinational
        def compare(w=w):
          s.valid[w].v = s.tags[w].read_data[tb:tb+EPOCH_BITS] == s.epoch.read_data
          s.hits[w].v = s.valid[w] and s.tags[w].read_data[0:tb] == s.tag
          s.tags[w].write_addr.v = s.row.read_data if s.scrub else s.index
          s.tags[w].write_call.v = (s.scrub or (s.events_miss and s.victim == w) or
                                  (s.install and s.fill_way.read_data == w))
          s.tags[w].write_data.v = concat(s.epoch.read_data, s.tag) if s.install else 0

      @s.combinational
      def select_way():
        s.hit.v = not s.invalidated.read_data and s.hits != 0
        # A resident tag is unique within its set. Combine the enabled
        # ways in parallel instead of giving later ways priority.
        s.hit_data.v = 0
        for i in range(4):
          if s.hits[i]:
            s.hit_data.v = s.hit_data | s.data[i].read_data

        # The root bit picks a pair of ways. Its child picks a victim within the
        # pair. An invalid way always wins over this tree choice.
        s.victim.v = concat(s.lru[2], s.lru[1] if s.lru[2] else s.lru[0])
        if not s.valid[0]:
          s.victim.v = 0
        elif not s.valid[1]:
          s.victim.v = 1
        elif not s.valid[2]:
          s.victim.v = 2
        elif not s.valid[3]:
          s.victim.v = 3
        s.recent.v = s.fill_way.read_data if s.install else concat(s.hits[3] | s.hits[2],
                                                         s.hits[3] | s.hits[1])

      @s.combinational
      def invalidate_and_replace():
        s.epoch.write_data.v = s.epoch.read_data
        s.scrubbing.write_data.v = s.scrubbing.read_data
        s.row.write_data.v = s.row.read_data
        s.invalidated.write_data.v = s.invalidated.read_data
        if s.reset:
          s.epoch.write_data.v = 1
          s.scrubbing.write_data.v = 1
          s.row.write_data.v = 0
        elif s.scrub:
          if s.row.read_data == last_set:
            s.scrubbing.write_data.v = 0
          s.row.write_data.v = s.row.read_data + 1
        elif s.invalidate_instructions_call:
          if s.epoch.read_data == LAST_EPOCH:
            s.epoch.write_data.v = 1
            s.scrubbing.write_data.v = 1
            s.row.write_data.v = 0
          else:
            s.epoch.write_data.v = s.epoch.read_data + 1
        if s.accept:
          s.invalidated.write_data.v = s.invalidate_instructions_call or s.scrub
        elif s.invalidate_instructions_call:
          s.invalidated.write_data.v = 1

      # Point each visited branch away from the most recently used way. Preserve the
      # untouched half of the replacement tree.
      @s.combinational
      def replace():
        s.plru.write_call[0].v = s.scrub or s.events_hit or s.install
        s.plru.write_addr[0].v = s.row.read_data if s.scrub else s.index
        s.plru.write_data[0].v = 0
        if not s.scrub:
          if s.recent[1]:
            s.plru.write_data[0].v = concat(Bits(1, 0), ~s.recent[0], s.lru[0])
          else:
            s.plru.write_data[0].v = concat(Bits(1, 1), s.lru[1], ~s.recent[0])

    @s.combinational
    def controller():
      s.state.write_data.v = s.state.read_data
      s.beat.write_data.v = s.beat.read_data
      s.fill_way.write_data.v = s.fill_way.read_data
      s.cancel.write_data.v = s.cancel.read_data
      s.address.write_data.v = s.address.read_data
      s.opaque.write_data.v = s.opaque.read_data
      s.fault.write_data.v = s.fault.read_data
      s.reply_word.write_data.v = s.reply_word.read_data
      s.reply_status.write_data.v = s.reply_status.read_data
      if s.reset:
        s.state.write_data.v = IDLE
        s.beat.write_data.v = 0
        s.fill_way.write_data.v = 0
        s.cancel.write_data.v = 0
      elif s.accept:
        s.address.write_data.v = s.mb_send_0_msg[fetch_address]
        s.opaque.write_data.v = s.mb_send_0_msg.opaque
        s.fault.write_data.v = (
            MISALIGNED if s.mb_send_0_msg[misaligned] != 0 else
            ACCESS_FAULT if s.mb_send_0_msg[high_address] != 0 else 0)
        s.state.write_data.v = LOOKUP
      else:
        if s.invalidate_instructions_call:
          s.cancel.write_data.v = 1
        if s.events_miss:
          s.beat.write_data.v = 0
          s.fill_way.write_data.v = s.victim
          s.cancel.write_data.v = s.invalidate_instructions_call
          s.state.write_data.v = SEND
        elif s.mb_recv_0_rdy and s.mb_recv_0_call:
          s.state.write_data.v = IDLE
        elif s.mem_send_call:
          s.state.write_data.v = RECEIVE
        elif s.mem_recv_call:
          # Capture the requested instruction when its beat arrives. Keep receiving
          # the line before returning the final status.
          if s.address.read_data[OFFSET_BITS:line_bits] == s.beat.read_data:
            s.reply_word.write_data.v = (
                s.mem_recv_msg[high_inst] if s.address.read_data[INSTRUCTION_OFFSET]
                else s.mem_recv_msg[low_inst])
          if s.beat.read_data == last or s.mem_recv_msg.stat != 0:
            s.reply_status.write_data.v = s.mem_recv_msg.stat
            s.state.write_data.v = REPLY
          else:
            s.beat.write_data.v = s.beat.read_data + 1
            s.state.write_data.v = SEND
