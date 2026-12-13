"""Single request port, with a foreground lookup alongside a background miss."""

from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.register import Register, RegisterInterface
from .interface import (
    Memory, DCacheInterface, memory_methods, MISALIGNED, WORD_BYTES, WORD_BITS, ADDR_BITS,
    OFFSET_BITS, WRITE_BIT, LOAD_TAG_BIT, TEST_HIGH, field_slice, READ, WRITE)
from .common import (
    Access, CacheArray, Merge, Reply, geometry, VALID_CLEAN, VALID_DIRTY, OFFSET_PAD)


class DirectMappedDCache(Model):
  """Serve single-port loads and stores around one locked write-back miss.

  index_bits sets total capacity to 16 << index_bits bytes.
  line_bits sets the line size to 1 << line_bits bytes.
  address_bits selects the low cacheable bits. Higher addresses bypass.
  distributed requests distributed RAM for the tag and status array.
  inspect adds a simulation-only byte lookup without taking a read port.
  """

  def __init__(s, index_bits=10, line_bits=4, address_bits=23, distributed=False, inspect=False):
    s.index_bits = index_bits
    sb, bb, tb = geometry(index_bits, line_bits, 1, address_bits)
    last = (1 << bb) - 1
    last_set = (1 << sb) - 1
    pad = ADDR_BITS - address_bits
    addr = Memory.req.addr
    index = field_slice(addr, line_bits, line_bits + sb)
    req_tag = field_slice(addr, line_bits + sb, address_bits)
    word = field_slice(addr, OFFSET_BITS, line_bits + sb)
    beat = field_slice(addr, OFFSET_BITS, line_bits)
    (IDLE, REPLY, FILL_SEND, FILL_RECV, WB_READ, WB_CAPTURE, WB_SEND, WB_RECV,
     BYPASS_SEND, BYPASS_RECV, SCAN_READ, SCAN_CHECK, SCAN_DONE, FAILED, CLEAR) = range(15)
    UseInterface(s, DCacheInterface(address_bits, inspect))
    s.require(*memory_methods())
    s.failed = Register(RegisterInterface(1))
    s.connect(s.events_writeback_fault, s.failed.read_data)

    s.state = Register(RegisterInterface(4))

    # fg holds the synchronous lookup. A miss transfers to bg and locks its set,
    # leaving other sets available for foreground hits.
    s.fg = Register(RegisterInterface(Memory.req))
    s.bg = Register(RegisterInterface(Memory.req))
    s.fg_valid = Register(RegisterInterface(1))
    s.retry = Register(RegisterInterface(1))
    s.beat = Register(RegisterInterface(bb))
    s.flushing = Register(RegisterInterface(1))
    s.scan = Register(RegisterInterface(sb))
    s.victim_tag = Register(RegisterInterface(tb))
    s.victim_word = Register(RegisterInterface(WORD_BITS))
    s.saved = Register(RegisterInterface(WORD_BITS))
    s.background_reply = Register(RegisterInterface(Memory.resp))

    # A following lookup may read the same row that a store is updating. Save the
    # tag and merged word for explicit forwarding.
    s.forward_meta = Register(RegisterInterface(1))
    s.forward_tag = Register(RegisterInterface(tb))
    s.forward_data = Register(RegisterInterface(1))
    s.forward_word = Register(RegisterInterface(WORD_BITS))
    s.meta = CacheArray(tb+2, sb, distributed, inspect)
    s.data = CacheArray(WORD_BITS, sb+bb, inspect=inspect)
    if inspect:
      s.connect(s.meta.inspect_index, s.inspect_address[line_bits:line_bits+sb])
      s.connect(s.data.inspect_index, s.inspect_address[OFFSET_BITS:line_bits+sb])

      @s.combinational
      def inspect_cache():
        s.inspect_byte[8].v = (s.meta.inspect_word[tb+1] and
                               s.meta.inspect_word[0:tb] == s.inspect_address[line_bits+sb:address_bits])
        for b in range(WORD_BYTES):
          if concat(Bits(OFFSET_PAD, 0), s.inspect_address[0:OFFSET_BITS]) == b:
            s.inspect_byte[0:8].v = s.data.inspect_word[8*b:8*b+8]

    s.fg_access = Access(address_bits)
    s.bg_access = Access(address_bits)
    s.fg_reply = Reply()
    s.bg_reply = Reply()
    s.merge = Merge()
    s.connect(s.fg_access.decode_req, s.fg.read_data)
    s.connect(s.bg_access.decode_req, s.bg.read_data)
    s.connect(s.fg_reply.pack_req, s.fg.read_data)
    s.connect(s.bg_reply.pack_req, s.bg.read_data)
    s.connect(s.bg_reply.pack_status, s.mem_recv_msg.stat)

    s.fg_index = Wire(sb)
    s.bg_index = Wire(sb)
    s.active = Wire(sb)
    s.valid = Wire(1)
    s.dirty = Wire(1)
    s.tag = Wire(tb)
    s.returned = Wire(1)
    s.fill = Wire(1)
    s.target = Wire(1)
    s.clean = Wire(1)
    s.locked = Wire(1)
    s.take = Wire(1)
    s.store = Wire(1)
    s.launch = Wire(1)
    s.accept = Wire(1)
    s.reread = Wire(1)
    s.read_fg = Wire(1)
    s.read_addr = Wire(sb+bb)

    # The backing port moves one 64-bit beat at a time. Uncached transfers preserve
    # the original address and length.
    @s.combinational
    def bus():
      s.fg_index.v = s.fg.read_data[index]
      s.bg_index.v = s.bg.read_data[index]
      s.active.v = s.scan.read_data if s.flushing.read_data else s.bg_index
      wb = s.state.read_data == WB_SEND
      bypass = s.state.read_data == BYPASS_SEND
      s.mem_send_call.v = s.mem_send_rdy and (wb or bypass or s.state.read_data == FILL_SEND)
      s.mem_recv_call.v = s.mem_recv_rdy and (
          s.state.read_data == WB_RECV or s.state.read_data == FILL_RECV or s.state.read_data == BYPASS_RECV)
      if bypass:
        s.mem_send_msg.v = s.bg.read_data
        s.mem_send_msg.data.v = s.bg.read_data.data if s.bg.read_data[WRITE_BIT] else 0
      else:
        s.mem_send_msg.type_.v = WRITE if wb else READ
        s.mem_send_msg.opaque.v = 0
        s.mem_send_msg.addr.v = concat(
            Bits(pad, 0), s.victim_tag.read_data if wb else s.bg.read_data[req_tag],
            s.active, s.beat.read_data, Bits(OFFSET_BITS, 0))
        s.mem_send_msg.len_.v = 0
        s.mem_send_msg.data.v = s.victim_word.read_data if wb else 0
      s.returned.v = s.mem_recv_call and s.mem_recv_rdy
      ok = s.returned and s.mem_recv_msg.stat == 0
      s.fill.v = s.state.read_data == FILL_RECV and ok
      s.target.v = s.bg.read_data[beat] == s.beat.read_data
      s.clean.v = s.state.read_data == WB_RECV and ok and s.beat.read_data == last
      s.events_refill.v = s.mem_send_call and s.state.read_data == FILL_SEND
      s.events_writeback.v = s.mem_send_call and wb
      s.events_fill_wait.v = s.state.read_data == FILL_SEND or s.state.read_data == FILL_RECV
      s.data_fence_done.v = s.state.read_data == SCAN_DONE

    # An older background reply owns the shared response port. A foreground store
    # also needs both RAM write ports to commit on this cycle.
    @s.combinational
    def lookup():
      s.valid.v = s.forward_meta.read_data or s.meta.read_data[tb+1]
      s.dirty.v = s.forward_meta.read_data or s.meta.read_data[tb]
      s.tag.v = s.forward_tag.read_data if s.forward_meta.read_data else s.meta.read_data[0:tb]
      hit = s.valid and s.tag == s.fg.read_data[req_tag]
      check = s.fg_valid.read_data and not s.retry.read_data and s.fg_access.decode_in_range
      ready = check and (not s.fg_access.decode_aligned or
                         (hit and (not s.fg.read_data[WRITE_BIT] or
                                   (not s.fill and not s.clean))))
      s.take.v = ready and s.state.read_data != REPLY and s.mb_recv_1_call
      s.events_hit.v = s.take and s.fg_access.decode_aligned
      s.store.v = s.events_hit and s.fg.read_data[WRITE_BIT]
      s.launch.v = s.state.read_data == IDLE and s.fg_valid.read_data and (
          not s.fg_access.decode_in_range or (check and s.fg_access.decode_aligned and not hit))
      s.events_miss.v = s.launch and s.fg_access.decode_in_range
      s.events_bypass.v = s.launch and not s.fg_access.decode_in_range
      writing = s.state.read_data >= WB_READ and s.state.read_data <= WB_RECV
      s.locked.v = s.events_fill_wait or writing
      s.events_hit_under_refill.v = s.events_hit and s.events_fill_wait
      s.events_hit_under_writeback.v = s.events_hit and writing
      s.mb_send_1_rdy.v = (not s.reset and (not s.fg_valid.read_data or s.take) and
                           not s.data_fence_request and not s.flushing.read_data and s.state.read_data != WB_READ and
                           s.state.read_data != CLEAR and not s.failed.read_data)
      s.accept.v = s.mb_send_1_call and s.mb_send_1_rdy
      s.mb_recv_1_rdy.v = s.state.read_data == REPLY or ready
      s.mb_recv_1_msg.v = s.background_reply.read_data if s.state.read_data == REPLY else s.fg_reply.pack_msg

    @s.combinational
    def values():
      s.fg_reply.pack_status.v = 0 if s.fg_access.decode_aligned else MISALIGNED
      s.fg_reply.pack_word.v = s.forward_word.read_data if s.forward_data.read_data else s.data.read_data
      s.bg_reply.pack_word.v = s.mem_recv_msg.data if s.target else s.saved.read_data
      s.merge.merge_prior.v = s.fg_reply.pack_word if s.store else s.mem_recv_msg.data
      s.merge.merge_data.v = s.fg_access.decode_data if s.store else s.bg_access.decode_data
      s.merge.merge_mask.v = s.fg_access.decode_mask if s.store else s.bg_access.decode_mask

    # A victim read owns the data port. Retry any displaced lookup once the port and
    # its set are available again.
    @s.combinational
    def arrays():
      s.reread.v = (s.fg_valid.read_data and s.retry.read_data and not (s.locked and s.fg_index == s.bg_index)
                    and s.state.read_data != WB_READ)
      s.read_fg.v = (s.accept and not (s.locked and s.mb_send_1_msg[index] == s.bg_index)) or s.reread
      s.read_addr.v = s.mb_send_1_msg[word] if s.accept else s.fg.read_data[word]
      s.data.lookup_call.v = s.state.read_data == WB_READ or s.read_fg
      s.data.lookup_index.v = concat(s.active, s.beat.read_data) if s.state.read_data == WB_READ else s.read_addr
      s.data.write_call.v = s.store or s.fill
      s.data.write_addr.v = (s.fg.read_data[word] if s.store else
                             concat(s.bg_index, s.beat.read_data))
      s.data.write_data.v = (
          s.merge.merge_word if s.store or (s.bg.read_data[WRITE_BIT] and s.target)
          else s.mem_recv_msg.data)
      s.meta.lookup_call.v = s.read_fg or s.state.read_data == SCAN_READ
      s.meta.lookup_index.v = s.scan.read_data if s.state.read_data == SCAN_READ else s.read_addr[bb:bb+sb]

      # Metadata packs valid and dirty above the tag. A line becomes visible only
      # after its last successful refill beat.
      s.meta.write_call.v = 1
      s.meta.write_addr.v = s.fg_index
      s.meta.write_data.v = 0
      if s.state.read_data == CLEAR:
        s.meta.write_addr.v = s.scan.read_data
      elif s.store:
        s.meta.write_data.v = concat(Bits(2, VALID_DIRTY), s.fg.read_data[req_tag])
      elif s.fill and s.beat.read_data == last:
        s.meta.write_addr.v = s.bg_index
        s.meta.write_data.v = concat(
            Bits(1, 1), s.bg.read_data[WRITE_BIT], s.bg.read_data[req_tag])
      elif s.clean:
        s.meta.write_addr.v = s.active
        if s.flushing.read_data:
          s.meta.write_data.v = concat(Bits(2, VALID_CLEAN), s.victim_tag.read_data)
      else:
        s.meta.write_call.v = s.events_miss and not (s.valid and s.dirty)

    @s.combinational
    def foreground():
      s.forward_meta.write_data.v = s.forward_meta.read_data
      s.forward_tag.write_data.v = s.forward_tag.read_data
      s.forward_data.write_data.v = s.forward_data.read_data
      s.forward_word.write_data.v = s.forward_word.read_data
      s.fg_valid.write_data.v = s.fg_valid.read_data
      s.retry.write_data.v = s.retry.read_data
      s.fg.write_data.v = s.fg.read_data
      # Explicit forwarding avoids FPGA read-during-write dependencies.
      if s.meta.lookup_call:
        s.forward_meta.write_data.v = s.store and s.fg_index == s.meta.lookup_index
        s.forward_tag.write_data.v = s.fg.read_data[req_tag]
      if s.read_fg:
        s.forward_data.write_data.v = s.store and s.read_addr == s.fg.read_data[word]
        s.forward_word.write_data.v = s.merge.merge_word
      if s.reset:
        s.fg_valid.write_data.v = 0
        s.retry.write_data.v = 0
      elif s.accept:
        s.fg.write_data.v = s.mb_send_1_msg
        s.fg_valid.write_data.v = 1
        s.retry.write_data.v = s.locked and s.mb_send_1_msg[index] == s.bg_index
      elif s.launch or s.take:
        s.fg_valid.write_data.v = 0
      elif s.reread:
        s.retry.write_data.v = 0
      elif s.state.read_data == WB_READ and s.fg_valid.read_data:
        s.retry.write_data.v = 1

    @s.combinational
    def background():
      s.state.write_data.v = s.state.read_data
      s.beat.write_data.v = s.beat.read_data
      s.flushing.write_data.v = s.flushing.read_data
      s.scan.write_data.v = s.scan.read_data
      s.failed.write_data.v = s.failed.read_data
      s.bg.write_data.v = s.bg.read_data
      s.victim_tag.write_data.v = s.victim_tag.read_data
      s.saved.write_data.v = s.saved.read_data
      s.background_reply.write_data.v = s.background_reply.read_data
      s.victim_word.write_data.v = s.victim_word.read_data
      if s.reset:
        s.state.write_data.v = CLEAR
        s.beat.write_data.v = 0
        s.flushing.write_data.v = 0
        s.scan.write_data.v = 0
        s.failed.write_data.v = 0
      elif s.state.read_data == CLEAR:
        s.scan.write_data.v = s.scan.read_data + 1
        if s.scan.read_data == last_set:
          s.state.write_data.v = IDLE
      elif s.state.read_data == IDLE:
        if s.launch:
          s.bg.write_data.v = s.fg.read_data
          if s.events_bypass:
            s.state.write_data.v = BYPASS_SEND
          else:
            s.beat.write_data.v = 0
            s.victim_tag.write_data.v = s.tag
            s.state.write_data.v = WB_READ if s.valid and s.dirty else FILL_SEND
        elif s.data_fence_request and not s.fg_valid.read_data:
          s.flushing.write_data.v = 1
          s.scan.write_data.v = 0
          s.state.write_data.v = SCAN_READ
      elif s.state.read_data == FILL_SEND and s.mem_send_call:
        s.state.write_data.v = FILL_RECV

      # Save the requested word if it arrives before the end of the line. The final
      # response must include any error from a later beat.
      elif s.state.read_data == FILL_RECV and s.returned:
        if s.target:
          s.saved.write_data.v = s.mem_recv_msg.data
        if s.beat.read_data == last or s.mem_recv_msg.stat != 0:
          s.background_reply.write_data.v = s.bg_reply.pack_msg
          s.state.write_data.v = REPLY
        else:
          s.beat.write_data.v = s.beat.read_data + 1
          s.state.write_data.v = FILL_SEND

      # Separate the SRAM read and capture so a stalled write request holds its
      # victim data stable.
      elif s.state.read_data == WB_READ:
        s.state.write_data.v = WB_CAPTURE
      elif s.state.read_data == WB_CAPTURE:
        s.victim_word.write_data.v = s.data.read_data
        s.state.write_data.v = WB_SEND
      elif s.state.read_data == WB_SEND and s.mem_send_call:
        s.state.write_data.v = WB_RECV
      elif s.state.read_data == WB_RECV and s.returned:
        if s.mem_recv_msg.stat != 0:
          s.failed.write_data.v = 1
          s.state.write_data.v = FAILED
        elif s.beat.read_data != last:
          s.beat.write_data.v = s.beat.read_data + 1
          s.state.write_data.v = WB_READ
        elif s.flushing.read_data:
          s.beat.write_data.v = 0
          s.scan.write_data.v = s.scan.read_data + 1
          s.state.write_data.v = SCAN_DONE if s.scan.read_data == last_set else SCAN_READ
        else:
          s.beat.write_data.v = 0
          s.state.write_data.v = FILL_SEND
      elif s.state.read_data == BYPASS_SEND and s.mem_send_call:
        s.state.write_data.v = BYPASS_RECV
      elif s.state.read_data == BYPASS_RECV and s.returned:
        # Keep the backing response and restore the load's second tag bit.
        s.background_reply.write_data.v = s.mem_recv_msg
        s.background_reply.write_data.test.v = concat(
            s.mem_recv_msg[TEST_HIGH],
            ~s.bg.read_data[WRITE_BIT] & s.bg.read_data[LOAD_TAG_BIT])
        s.state.write_data.v = REPLY
      elif s.state.read_data == REPLY and s.mb_recv_1_call:
        s.state.write_data.v = IDLE

      # A fence reuses the eviction path for each dirty set. Successful writeback
      # leaves the line valid and clean.
      elif s.state.read_data == SCAN_READ:
        s.state.write_data.v = SCAN_CHECK
      elif s.state.read_data == SCAN_CHECK:
        if s.valid and s.dirty:
          s.victim_tag.write_data.v = s.tag
          s.beat.write_data.v = 0
          s.state.write_data.v = WB_READ
        else:
          s.scan.write_data.v = s.scan.read_data + 1
          s.state.write_data.v = SCAN_DONE if s.scan.read_data == last_set else SCAN_READ
      elif s.state.read_data == SCAN_DONE and not s.data_fence_request:
        s.flushing.write_data.v = 0
        s.state.write_data.v = IDLE
