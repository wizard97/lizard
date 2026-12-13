"""Primary refill, overlapping line read, dirty eviction and fence scan."""

from pymtl import Model, Bits, Wire, concat, zext
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from ..interface import (
    Memory, DCacheInterface, memory_methods, WORD_BITS, ADDR_BITS, OFFSET_BITS, WRITE_BIT,
    LOAD_TAG_BIT, TEST_HIGH, READ)
from ..common import Access, Merge, Reply, VALID_DIRTY, LOOP_BITS
from .layout import (
    CLEAR, IDLE, WB_READ, WB_CAPTURE, WB_WAIT, SEND, RECEIVE, FINISH, UNC_SEND, UNC_RECV,
    SCAN_READ, SCAN_CHECK, SCAN_DONE, FAILED, SIDE, SLOT_BITS)
from .methods import miss_methods, service_method, status_method, completion_method, empty_method


class MissEngine(Model):
  """Track the primary refill, its dirty victim and a second clean read.

  layout sizes the address, line buffers, beat counter and tag metadata.
  The engine holds a set lock through installation even if the requested
  beat has already been returned to the queue.
  """

  def __init__(s, layout):
    core = DCacheInterface(layout.address_bits, line_bits=layout.line_bits)
    external = [core[name] for name in ('data_fence', 'take_read', 'take_write',
                                        'finish_read', 'finish_write', 'events')]
    methods = external + [status_method(layout), completion_method()]
    UseInterface(s, Interface(methods + miss_methods(layout)))
    width = 8 << layout.line_bits
    s.require(*memory_methods())
    s.require(MethodSpec('read_buffer', rets={'data': width}, call=False, rdy=False),
              empty_method(),
              service_method(layout))
    s.write_address = Register(RegisterInterface(layout.address_bits))
    s.write_line = Register(RegisterInterface(width))
    s.connect(s.take_write_address, s.write_address.read_data)
    s.connect(s.take_write_data, s.write_line.read_data)
    s.failed = Register(RegisterInterface(1))
    s.connect(s.events_writeback_fault, s.failed.read_data)
    build_miss_storage(s, layout)
    build_miss_engine(s, layout)
    connect_service(s, layout)


def build_miss_storage(s, layout):
  """Allocate the primary and secondary miss registers on s using layout."""
  sb, bb, tb = layout.set_bits, layout.beat_bits, layout.tag_bits
  address_bits = layout.address_bits

  # Primary miss engine, independent dirty victim buffer, secondary load slot.
  s.state = Register(RegisterInterface(4))
  s.active = Register(RegisterInterface(sb))
  s.active_way = Register(RegisterInterface(1))
  s.engine = Register(RegisterInterface(Memory.req))
  s.slot = Register(RegisterInterface(SLOT_BITS))
  s.replied = Register(RegisterInterface(1))
  s.engine_reply = Register(RegisterInterface(Memory.resp))
  s.beat = Register(RegisterInterface(bb))
  s.capture = Register(RegisterInterface(bb))
  s.victim_tag = Register(RegisterInterface(tb))

  # A fence walks each set and way after the request queue drains. A dirty line
  # stays dirty until its writeback succeeds.
  s.scan = Register(RegisterInterface(sb))
  s.scan_way = Register(RegisterInterface(1))
  s.scanning = Register(RegisterInterface(1))
  s.scan_dirty = Wire(1)
  s.scan_clean = Wire(1)
  s.scan_last = Wire(1)

  # The victim buffer remains occupied from capture through completion, including
  # the interval after the adapter accepts the line.
  s.write_pending = Register(RegisterInterface(1))
  s.write_sent = Register(RegisterInterface(1))

  # The adapter can return the secondary line while the primary refill still owns
  # the SRAM write port. Remember its status until handoff.
  s.side_valid = Register(RegisterInterface(1))
  s.side_sent = Register(RegisterInterface(1))
  s.side_returned = Register(RegisterInterface(1))
  s.side_failed = Register(RegisterInterface(1))
  s.serving_side = Register(RegisterInterface(1))
  s.side_slot = Register(RegisterInterface(SLOT_BITS))
  s.side_way = Register(RegisterInterface(1))
  s.side_req = Register(RegisterInterface(Memory.req))
  s.side_index = Wire(sb)

  # The active set is reserved until installation. A load can consume its requested
  # beat early, but other probes must still respect the lock.
  s.locked = Wire(1)
  s.victim_read = Wire(1)
  s.fill = Wire(1)
  s.install = Wire(1)
  s.target = Wire(1)
  s.early = Wire(1)
  s.reply_word = Wire(WORD_BITS)
  s.fill_data = Wire(WORD_BITS)
  s.fill_access = Access(address_bits)
  s.merge = Merge()
  s.connect(s.fill_access.decode_req, s.engine.read_data)
  s.connect(s.merge.merge_prior, s.reply_word)
  s.connect(s.merge.merge_mask, s.fill_access.decode_mask)
  s.connect(s.merge.merge_data, s.fill_access.decode_data)
  s.fill_reply = Reply()
  s.connect(s.fill_reply.pack_req, s.engine.read_data)
  s.connect(s.fill_reply.pack_word, s.reply_word)


def build_miss_engine(s, layout):
  """Drive the line ports on s using the beat and address widths in layout."""
  line_bits, address_bits = layout.line_bits, layout.address_bits
  index, line, tag, beat = layout.index, layout.line, layout.tag, layout.beat
  beats = 1 << layout.beat_bits
  last, pad = beats - 1, ADDR_BITS - address_bits

  # A refill cannot overtake a pending write to the same line. Uncached operations
  # wait for every outstanding write.
  @s.combinational
  def bus():
    s.side_index.v = s.side_req.read_data[index]
    s.take_read_address.v = concat(s.side_req.read_data[line], Bits(line_bits, 0))
    s.take_read_rdy.v = (s.side_valid.read_data and not s.side_sent.read_data and
                           not (s.write_pending.read_data and s.write_address.read_data == s.take_read_address))
    s.take_write_rdy.v = s.write_pending.read_data and not s.write_sent.read_data
    collision = (s.write_pending.read_data and
                 s.write_address.read_data[line_bits:address_bits] == s.engine.read_data[line])
    s.mem_send_call.v = s.mem_send_rdy and ((s.state.read_data == SEND and not collision) or
                                         (s.state.read_data == UNC_SEND and not s.write_pending.read_data))
    s.mem_recv_call.v = s.mem_recv_rdy and (
        s.state.read_data == RECEIVE or s.state.read_data == UNC_RECV)
    if s.state.read_data == UNC_SEND:
      s.mem_send_msg.v = s.engine.read_data
      s.mem_send_msg.data.v = s.engine.read_data.data if s.engine.read_data[WRITE_BIT] else 0
    else:
      s.mem_send_msg.type_.v = READ
      s.mem_send_msg.opaque.v = 0
      s.mem_send_msg.addr.v = concat(Bits(pad, 0), s.engine.read_data[tag], s.active.read_data,
                                    s.beat.read_data, Bits(OFFSET_BITS, 0))
      s.mem_send_msg.len_.v = 0
      s.mem_send_msg.data.v = 0
    s.locked.v = (not s.scanning.read_data and
                  ((s.state.read_data >= WB_READ and s.state.read_data <= FINISH) or s.state.read_data == SIDE))
    s.victim_read.v = ((s.state.read_data == WB_READ and not s.write_pending.read_data) or
                       (s.state.read_data == WB_CAPTURE and s.capture.read_data != last))
    s.fill.v = ((s.state.read_data == RECEIVE and s.mem_recv_call and
                 s.mem_recv_msg.stat == 0)
                or (s.state.read_data == SIDE and s.side_returned.read_data and not s.side_failed.read_data))
    s.install.v = s.fill and s.beat.read_data == last
    s.target.v = s.beat.read_data == s.engine.read_data[beat]
    s.early.v = s.fill and s.target and not s.engine.read_data[WRITE_BIT]
    s.reply_word.v = s.mem_recv_msg.data
    s.fill_reply.pack_status.v = s.mem_recv_msg.stat

    # The primary path streams beats. For a secondary miss, read those beats from
    # the complete line held by the adapter.
    if s.serving_side.read_data:
      for k in range(beats):
        if zext(s.beat.read_data, LOOP_BITS) == k:
          s.reply_word.v = s.read_buffer_data[k*WORD_BITS:k*WORD_BITS+WORD_BITS]
      # The secondary port returns a single failure flag as the low status bit.
      s.fill_reply.pack_status.v = 1 if s.side_failed.read_data else 0

  @s.combinational
  def events():
    s.fill_data.v = (
        s.merge.merge_word if s.engine.read_data[WRITE_BIT] and s.target else s.reply_word)
    s.data_fence_done.v = s.state.read_data == SCAN_DONE
    s.events_hit.v = s.record_hit_call
    s.events_miss.v = (s.start_call and s.start_cached) or s.secondary_call
    s.events_bypass.v = s.start_call and not s.start_cached
    s.events_refill.v = s.mem_send_call and s.state.read_data == SEND
    s.events_writeback.v = s.take_write_rdy and s.take_write_call
    s.events_fill_wait.v = s.state.read_data == SEND or s.state.read_data == RECEIVE or s.state.read_data == SIDE
    s.events_hit_under_refill.v = s.events_hit and s.events_fill_wait
    s.events_hit_under_writeback.v = s.events_hit and (
        (s.state.read_data >= WB_READ and s.state.read_data <= WB_WAIT) or s.write_pending.read_data)

  build_controller(s, layout)


def build_controller(s, layout):
  """Advance the controller on s using the line size and set count from layout."""
  ways, line_bits, tb = layout.ways, layout.line_bits, layout.tag_bits
  beats = 1 << layout.beat_bits
  last, last_set = beats - 1, (1 << layout.set_bits) - 1

  @s.combinational
  def engine_control():
    s.state.write_data.v = s.state.read_data
    s.scan.write_data.v = s.scan.read_data
    s.scanning.write_data.v = s.scanning.read_data
    s.scan_way.write_data.v = s.scan_way.read_data
    s.active_way.write_data.v = s.active_way.read_data
    s.beat.write_data.v = s.beat.read_data
    s.replied.write_data.v = s.replied.read_data
    s.failed.write_data.v = s.failed.read_data
    s.side_valid.write_data.v = s.side_valid.read_data
    s.side_sent.write_data.v = s.side_sent.read_data
    s.side_returned.write_data.v = s.side_returned.read_data
    s.side_failed.write_data.v = s.side_failed.read_data
    s.serving_side.write_data.v = s.serving_side.read_data
    s.write_pending.write_data.v = s.write_pending.read_data
    s.write_sent.write_data.v = s.write_sent.read_data
    s.side_slot.write_data.v = s.side_slot.read_data
    s.side_way.write_data.v = s.side_way.read_data
    s.side_req.write_data.v = s.side_req.read_data
    s.slot.write_data.v = s.slot.read_data
    s.engine.write_data.v = s.engine.read_data
    s.active.write_data.v = s.active.read_data
    s.victim_tag.write_data.v = s.victim_tag.read_data
    s.capture.write_data.v = s.capture.read_data
    s.write_line.write_data.v = s.write_line.read_data
    s.write_address.write_data.v = s.write_address.read_data
    s.engine_reply.write_data.v = s.engine_reply.read_data
    if s.reset:
      s.state.write_data.v = CLEAR
      s.scan.write_data.v = 0
      s.scanning.write_data.v = 0
      s.scan_way.write_data.v = 0
      s.active_way.write_data.v = 0
      s.beat.write_data.v = 0
      s.replied.write_data.v = 0
      s.failed.write_data.v = 0
      s.side_valid.write_data.v = 0
      s.side_sent.write_data.v = 0
      s.side_returned.write_data.v = 0
      s.side_failed.write_data.v = 0
      s.serving_side.write_data.v = 0
      s.write_pending.write_data.v = 0
      s.write_sent.write_data.v = 0
    else:
      # Track acceptance and completion separately from the main state machine. The
      # secondary line may finish first.
      if s.secondary_call:
        s.side_valid.write_data.v = 1
        s.side_sent.write_data.v = 0
        s.side_returned.write_data.v = 0
        s.side_slot.write_data.v = s.secondary_slot
        s.side_way.write_data.v = s.secondary_way
        s.side_req.write_data.v = s.secondary_req
      if s.take_read_rdy and s.take_read_call:
        s.side_sent.write_data.v = 1
      if s.finish_read_call:
        s.side_returned.write_data.v = 1
        s.side_failed.write_data.v = s.finish_read_failed
      if s.events_writeback:
        s.write_sent.write_data.v = 1
      if s.finish_write_call:
        s.write_pending.write_data.v = 0

      # Advance the fence only after checking a clean tag or observing a successful
      # writeback. Walk both ways before incrementing the set.
      if (s.state.read_data == SCAN_CHECK and not s.scan_dirty) or s.scan_clean:
        if ways == 2:
          s.scan_way.write_data.v = not s.scan_way.read_data
        if ways == 1 or s.scan_way.read_data:
          s.scan.write_data.v = s.scan.read_data + 1

      if s.state.read_data == CLEAR:
        s.scan.write_data.v = s.scan.read_data + 1
        if s.scan.read_data == last_set:
          s.state.write_data.v = IDLE
      elif s.state.read_data == IDLE:
        if s.start_call:
          s.slot.write_data.v = s.start_slot
          s.engine.write_data.v = s.start_req
          s.active.write_data.v = s.start_index
          s.active_way.write_data.v = s.start_way
          s.victim_tag.write_data.v = s.start_meta[0:tb]
          s.beat.write_data.v = 0
          s.replied.write_data.v = 0
          if not s.start_cached:
            s.state.write_data.v = UNC_SEND
          elif s.start_meta[tb:tb+2] == VALID_DIRTY:
            s.state.write_data.v = WB_READ
          else:
            s.state.write_data.v = SEND
        elif s.data_fence_request and s.empty_value and not s.write_pending.read_data:
          s.scanning.write_data.v = 1
          s.scan.write_data.v = 0
          s.scan_way.write_data.v = 0
          s.state.write_data.v = SCAN_READ

      # Pipeline the victim reads. capture identifies the returned word while beat
      # addresses the next synchronous read.
      elif s.state.read_data == WB_READ and not s.write_pending.read_data:
        s.capture.write_data.v = s.beat.read_data
        s.beat.write_data.v = s.beat.read_data + 1
        s.state.write_data.v = WB_CAPTURE
      elif s.state.read_data == WB_CAPTURE:
        for k in range(beats):
          if zext(s.capture.read_data, LOOP_BITS) == k:
            s.write_line.write_data[k*WORD_BITS:k*WORD_BITS+WORD_BITS].v = s.service_victim
        if s.capture.read_data == last:
          s.write_address.write_data.v = concat(s.victim_tag.read_data, s.active.read_data, Bits(line_bits, 0))
          s.write_pending.write_data.v = 1
          s.write_sent.write_data.v = 0
          s.beat.write_data.v = 0

          # A fence waits for confirmation. A normal miss can start its refill as
          # soon as all displaced data is safely buffered.
          s.state.write_data.v = WB_WAIT if s.scanning.read_data else SEND
        else:
          s.capture.write_data.v = s.beat.read_data
          s.beat.write_data.v = s.beat.read_data + 1
      elif s.state.read_data == WB_WAIT and s.scan_clean:
        s.state.write_data.v = SCAN_DONE if s.scan_last else SCAN_READ
      elif s.state.read_data == SEND and s.mem_send_call:
        s.state.write_data.v = RECEIVE

      # The adapter validates the line before the first beat. Once the requested
      # load word has been returned, replied prevents a duplicate completion.
      elif s.state.read_data == RECEIVE and s.mem_recv_call:
        if s.early:
          s.replied.write_data.v = 1
        if s.mem_recv_msg.stat != 0 and s.engine.read_data[WRITE_BIT]:
          s.failed.write_data.v = 1
          s.state.write_data.v = FAILED
        elif s.beat.read_data == last or s.mem_recv_msg.stat != 0:
          s.engine_reply.write_data.v = s.fill_reply.pack_msg
          s.state.write_data.v = FINISH
        else:
          s.beat.write_data.v = s.beat.read_data + 1
      elif s.state.read_data == UNC_SEND and s.mem_send_call:
        s.state.write_data.v = UNC_RECV
      elif s.state.read_data == UNC_RECV and s.mem_recv_call:
        # Keep the backing response and restore the load's second tag bit.
        s.engine_reply.write_data.v = s.mem_recv_msg
        s.engine_reply.write_data.test.v = concat(
            s.mem_recv_msg[TEST_HIGH],
            ~s.engine.read_data[WRITE_BIT] & s.engine.read_data[LOAD_TAG_BIT])
        s.state.write_data.v = FINISH
      elif s.state.read_data == SIDE and s.side_returned.read_data:
        if s.early:
          s.replied.write_data.v = 1
        if s.side_failed.read_data:
          s.engine_reply.write_data.v = s.fill_reply.pack_msg
          s.state.write_data.v = FINISH
        elif s.beat.read_data == last:
          s.state.write_data.v = FINISH
        else:
          s.beat.write_data.v = s.beat.read_data + 1

      # Promote the secondary request only after the primary relinquishes the
      # install port. SIDE uses the same beat counter and data banks.
      elif s.state.read_data == FINISH:
        if s.side_valid.read_data and not s.serving_side.read_data:
          s.slot.write_data.v = s.side_slot.read_data
          s.engine.write_data.v = s.side_req.read_data
          s.active.write_data.v = s.side_index
          s.active_way.write_data.v = s.side_way.read_data
          s.beat.write_data.v = 0
          s.replied.write_data.v = 0
          s.serving_side.write_data.v = 1
          s.state.write_data.v = SIDE
        else:
          s.side_valid.write_data.v = 0
          s.serving_side.write_data.v = 0
          s.state.write_data.v = IDLE
      elif s.state.read_data == SCAN_READ:
        s.state.write_data.v = SCAN_CHECK
      elif s.state.read_data == SCAN_CHECK:
        if s.scan_dirty:
          s.victim_tag.write_data.v = s.service_scan_tag[0:tb]
          s.active.write_data.v = s.scan.read_data
          s.active_way.write_data.v = s.scan_way.read_data
          s.beat.write_data.v = 0
          s.state.write_data.v = WB_READ
        else:
          s.state.write_data.v = SCAN_DONE if s.scan_last else SCAN_READ
      elif s.state.read_data == SCAN_DONE and not s.data_fence_request:
        s.scanning.write_data.v = 0
        s.state.write_data.v = IDLE

      # A dirty eviction failure takes priority over every normal transition. Stop
      # accepting requests until reset.
      if s.finish_write_call and s.finish_write_failed:
        s.failed.write_data.v = 1
        s.state.write_data.v = FAILED


def connect_service(s, layout):
  """Connect the maintenance port on s using the tag and index slices in layout."""
  # Keep the completion path independent of issue. An early load response
  # releases its queue slot while the remaining beats still own the set.
  tb, tag = layout.tag_bits, layout.tag
  last_set, ways = (1 << layout.set_bits) - 1, layout.ways
  s.connect(s.completed_slot, s.slot.read_data)
  s.connect(s.status_state, s.state.read_data)
  s.connect(s.status_failed, s.failed.read_data)
  s.connect(s.status_fence, s.data_fence_request)
  s.connect(s.status_locked, s.locked)
  s.connect(s.status_active, s.active.read_data)
  s.connect(s.status_side_valid, s.side_valid.read_data)
  s.connect(s.status_side_index, s.side_index)
  s.connect(s.status_victim_read, s.victim_read)
  s.connect(s.status_fill, s.fill)
  s.connect(s.service_scan, s.scan.read_data)
  s.connect(s.service_scan_way, s.scan_way.read_data)
  s.connect(s.service_clean, s.scan_clean)
  s.connect(s.service_active, s.active.read_data)
  s.connect(s.service_way, s.active_way.read_data)
  s.connect(s.service_beat, s.beat.read_data)
  s.connect(s.service_victim_read, s.victim_read)
  s.connect(s.service_victim_tag, s.victim_tag.read_data)
  s.connect(s.service_fill, s.fill)
  s.connect(s.service_data, s.fill_data)
  s.connect(s.service_install, s.install)
  s.connect(s.service_tag, s.engine.read_data[tag])
  s.connect(s.service_dirty, s.engine.read_data[WRITE_BIT])

  @s.combinational
  def maintenance():
    s.completed_valid.v = s.early or (s.state.read_data == FINISH and not s.replied.read_data)
    s.completed_msg.v = s.fill_reply.pack_msg if s.early else s.engine_reply.read_data
    s.service_clear.v = s.state.read_data == CLEAR
    s.service_scan_read.v = s.state.read_data == SCAN_READ
    s.scan_dirty.v = s.service_scan_tag[tb:tb+2] == VALID_DIRTY
    s.scan_last.v = s.scan.read_data == last_set and (ways == 1 or s.scan_way.read_data)
    s.scan_clean.v = (s.scanning.read_data and s.state.read_data == WB_WAIT and
                      s.finish_write_call and not s.finish_write_failed)
