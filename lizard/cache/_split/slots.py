"""Select independent requests and track each slot until retirement."""

from pymtl import Model, Bits, Wire, concat, zext
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.interface import Interface, UseInterface
from ..interface import (
    Memory, DCacheInterface, MISALIGNED, WORD_BYTES, WORD_BITS,
    LOAD_TAG_BIT)
from ..common import Access, Reply, LOOP_BITS
from .layout import (
    FREE, QUEUED, PICKED, PROBE, RETRY, BACKGROUND, DONE, CLEAR, IDLE, SLOTS, LOAD_SLOTS,
    STORE_SLOTS, STORE_INDEX_BITS, STORE_MASK)
from .methods import queue_methods, status_method, completion_method, empty_method


class RequestQueue(Model):
  """Track age, byte dependencies and retirement for loads and stores.

  layout supplies address slices and method widths. overlap enables
  byte-level checks on incoming loads and early retirement of stores
  whose acknowledgement the processor already consumed.
  """

  def __init__(s, layout, overlap):
    core = DCacheInterface(layout.address_bits, line_bits=layout.line_bits)
    methods = [core['mb_send_store'], core['mb_send_load'], empty_method()]
    UseInterface(s, Interface(methods + queue_methods(layout)))
    s.require(status_method(layout), completion_method())
    s.ld_access = Access(layout.address_bits)
    s.st_access = Access(layout.address_bits)
    s.connect(s.ld_access.decode_req, s.mb_send_load_msg)
    s.connect(s.st_access.decode_req, s.mb_send_store_msg)
    s.load_cached = Wire(1)
    s.store_cached = Wire(1)
    s.next_reply = Wire(Memory.resp)
    build_scheduler(s, layout)
    build_reads(s, layout, int(overlap))
    build_slot_updates(s, int(overlap))


def build_scheduler(s, layout):
  """Build slot selection on s using layout to check set and word conflicts."""
  sb = layout.set_bits
  index, word = layout.index, layout.word
  bank_mask = layout.banks - 1

  # Each slot owns a tag, byte mask, and a snapshot of the older slots.
  s.phase = [Register(RegisterInterface(3)) for _ in range(SLOTS)]
  s.req = [Register(RegisterInterface(Memory.req, enable=True)) for _ in range(SLOTS)]
  s.pred = [Register(RegisterInterface(SLOTS)) for _ in range(SLOTS)]
  s.mask = [Register(RegisterInterface(WORD_BYTES, enable=True)) for _ in range(SLOTS)]
  # Only slots 4..7 hold shifted store data. The low two bits of a
  # store ID select the word, independently of the four load slots.
  s.store_data = [Register(RegisterInterface(WORD_BITS, enable=True)) for _ in range(STORE_SLOTS)]
  s.index = [Wire(sb) for _ in range(SLOTS)]
  s.completion = [Register(RegisterInterface(Memory.resp, enable=True)) for _ in range(LOAD_SLOTS)]

  # pred[i][j] records that slot j was older when i entered. Masking it with pending
  # drops completed dependencies even if a reply is stalled.
  s.older = [Wire(SLOTS) for _ in range(SLOTS)]
  s.conflict = [Wire(SLOTS) for _ in range(SLOTS)]
  s.covered = [Wire(WORD_BYTES) for _ in range(SLOTS)]

  # Each half of admit is one-hot or zero.
  s.aligned = Register(RegisterInterface(SLOTS))
  s.cached = Register(RegisterInterface(SLOTS))
  s.acknowledged = Register(RegisterInterface(SLOTS))
  s.occupied = Wire(SLOTS)
  s.pending = Wire(SLOTS)
  s.uncached = Wire(SLOTS)
  s.admit = Wire(SLOTS)
  s.available = Wire(SLOTS)

  # Each operation has its own eligibility mask and independent winner. A store can
  # be acknowledged before the array write completes.
  s.can_load = Wire(SLOTS)
  s.can_store = Wire(SLOTS)
  s.can_reply = Wire(SLOTS)
  s.can_ack = Wire(SLOTS)
  s.ld_select = Wire(SLOTS)
  s.st_select = Wire(SLOTS)
  s.reply_select = Wire(SLOTS)
  s.ack_select = Wire(SLOTS)

  @s.combinational
  def occupancy():
    for i in range(SLOTS):
      s.occupied[i].v = s.phase[i].read_data != FREE
      s.pending[i].v = s.phase[i].read_data != FREE and s.phase[i].read_data != DONE
      s.index[i].v = s.req[i].read_data[index]
    s.uncached.v = s.pending & ~s.cached.read_data
    s.available.v = ~s.occupied
    accepting = not s.reset and not s.status_fence and s.status_state != CLEAR and not s.status_failed
    s.mb_send_load_rdy.v = accepting and s.available[0:LOAD_SLOTS] != 0
    s.mb_send_store_rdy.v = accepting and s.available[LOAD_SLOTS:SLOTS] != 0
    # A slot wins only if no earlier slot in the same half is free.
    # Use the accepted one-hot vector for the register enables and fast ID.
    load = s.mb_send_load_call and s.mb_send_load_rdy
    store = s.mb_send_store_call and s.mb_send_store_rdy
    s.admit[0].v = load and s.available[0]
    s.admit[4].v = store and s.available[4]
    s.admit[1].v = load and s.available[1] and not s.available[0]
    s.admit[2].v = load and s.available[2] and s.available[0:2] == 0
    s.admit[3].v = load and s.available[3] and s.available[0:3] == 0
    s.admit[5].v = store and s.available[5] and not s.available[4]
    s.admit[6].v = store and s.available[6] and s.available[4:6] == 0
    s.admit[7].v = store and s.available[7] and s.available[4:7] == 0
    s.load_cached.v = s.ld_access.decode_in_range and s.ld_access.decode_aligned
    s.store_cached.v = s.st_access.decode_in_range and s.st_access.decode_aligned

  # Only overlapping bytes of the same word conflict. A load may combine several
  # older stores when their masks cover every requested byte.
  @s.combinational
  def dependencies():
    for i in range(SLOTS):
      s.older[i].v = s.pred[i].read_data & s.pending
      s.covered[i].v = 0
      for j in range(SLOTS):
        s.conflict[i][j].v = (
            s.older[i][j] and s.cached.read_data[j] and
            (i >= LOAD_SLOTS or j >= LOAD_SLOTS) and
            s.req[i].read_data[word] == s.req[j].read_data[word] and
            (s.mask[i].read_data & s.mask[j].read_data) != 0)
        if j >= LOAD_SLOTS and s.conflict[i][j]:
          s.covered[i].v = s.covered[i] | s.mask[j].read_data

  # An uncached request waits for all predecessors and blocks younger issue. A fully
  # forwarded load needs no bank or set lock.
  @s.combinational
  def eligible():
    s.can_load.v = 0
    s.can_store.v = 0
    for i in range(SLOTS):
      if s.phase[i].read_data == QUEUED and (s.older[i] & s.uncached) == 0:
        if not s.cached.read_data[i]:
          s.can_load[i].v = i < LOAD_SLOTS and s.status_state == IDLE and s.older[i] == 0
          s.can_store[i].v = i >= LOAD_SLOTS and s.status_state == IDLE and s.older[i] == 0
        elif i < LOAD_SLOTS and (s.covered[i] & s.mask[i].read_data) == s.mask[i].read_data:
          s.can_load[i].v = 1
        elif (s.conflict[i] == 0 and not (s.status_side_valid and s.index[i] == s.status_side_index)
              and not (s.status_locked and s.index[i] == s.status_active)):
          s.can_load[i].v = i < LOAD_SLOTS and not (s.status_victim_read and
                                           (s.index[i] & bank_mask) == (s.status_active & bank_mask))
          s.can_store[i].v = i >= LOAD_SLOTS
      s.can_ack[i].v = (i >= LOAD_SLOTS and s.occupied[i] and not s.acknowledged.read_data[i] and
                        not s.responses_ack_owner[i] and (s.phase[i].read_data == DONE or s.cached.read_data[i]))
      s.can_reply[i].v = (i < LOAD_SLOTS and not s.acknowledged.read_data[i] and
                          s.phase[i].read_data == DONE and
                          not (s.responses_buffered and s.responses_reply_owner[i]))

  # Slot numbers wrap and are reused. The winner has no older eligible peer in the
  # same mask.
  @s.combinational
  def oldest():
    s.next_reply.v = 0
    for i in range(SLOTS):
      s.ld_select[i].v = s.can_load[i] and (s.can_load & s.pred[i].read_data) == 0
      s.st_select[i].v = s.can_store[i] and (s.can_store & s.pred[i].read_data) == 0
      s.reply_select[i].v = s.can_reply[i] and (s.can_reply & s.pred[i].read_data) == 0
      s.ack_select[i].v = s.can_ack[i] and (s.can_ack & s.pred[i].read_data) == 0
    for i in range(LOAD_SLOTS):
      if s.reply_select[i]:
        s.next_reply.v = s.next_reply | s.completion[i].read_data


def build_slot_updates(s, overlap):
  """Capture requests on s. overlap allows an acknowledged store to retire early."""
  # Format a buffered hit from the slot's registered tag and byte offset.
  # The selected request mux is needed only for the live bypass.
  s.hit = [Reply() for _ in range(LOAD_SLOTS)]
  s.forward_reply = [Reply() for _ in range(LOAD_SLOTS)]
  s.bad = [Reply() for _ in range(LOAD_SLOTS)]
  for i in range(LOAD_SLOTS):
    s.connect(s.bad[i].pack_req, s.req[i].read_data)
    s.connect(s.bad[i].pack_status, MISALIGNED)
    s.connect(s.bad[i].pack_word, 0)
    s.connect(s.forward_reply[i].pack_req, s.req[i].read_data)
    s.connect(s.forward_reply[i].pack_status, 0)
    s.connect(s.forward_reply[i].pack_word, s.forwarded)
    s.connect(s.hit[i].pack_req, s.req[i].read_data)
    s.connect(s.hit[i].pack_status, 0)
    s.connect(s.hit[i].pack_word, s.resolve_word)

  # Only occupied load slots can complete. Their data enables depend
  # on the existing phase, independent of a new request entering a free slot.
  @s.combinational
  def complete_loads():
    for i in range(LOAD_SLOTS):
      s.completion[i].write_call.v = 0
      s.completion[i].write_data.v = s.bad[i].pack_msg
      if s.phase[i].read_data == PICKED:
        s.completion[i].write_call.v = not s.aligned.read_data[i] or s.forward
        if s.aligned.read_data[i]:
          s.completion[i].write_data.v = s.forward_reply[i].pack_msg
      elif s.phase[i].read_data == PROBE:
        s.completion[i].write_call.v = s.resolve_load_hit
        s.completion[i].write_data.v = s.hit[i].pack_msg
      elif s.phase[i].read_data == BACKGROUND and zext(s.completed_slot, LOOP_BITS) == i:
        s.completion[i].write_call.v = s.completed_valid
        s.completion[i].write_data.v = s.completed_msg

  # The request, byte mask and shifted store data must advance together. A blocked
  # caller may change its inputs after the handshake.
  @s.combinational
  def capture_requests():
    for i in range(SLOTS):
      s.req[i].write_call.v = s.admit[i]
      s.req[i].write_data.v = s.mb_send_load_msg if i < LOAD_SLOTS else s.mb_send_store_msg
      s.mask[i].write_call.v = s.admit[i]
      s.mask[i].write_data.v = s.ld_access.decode_mask if i < LOAD_SLOTS else s.st_access.decode_mask
    for i in range(STORE_SLOTS):
      s.store_data[i].write_call.v = s.admit[i + LOAD_SLOTS]
      s.store_data[i].write_data.v = s.st_access.decode_data

  @s.combinational
  def queue():
    s.acknowledged.write_data.v = s.acknowledged.read_data
    s.cached.write_data.v = s.cached.read_data
    s.aligned.write_data.v = s.aligned.read_data
    for i in range(SLOTS):
      s.phase[i].write_data.v = s.phase[i].read_data
      s.pred[i].write_data.v = s.pred[i].read_data
      if s.reset:
        s.phase[i].write_data.v = FREE
        s.pred[i].write_data.v = 0
        s.acknowledged.write_data[i].v = 0
      elif s.admit[i]:
        s.phase[i].write_data.v = PROBE if i < LOAD_SLOTS and s.issue_fast else QUEUED

        # A same-cycle store precedes the load, so include the new store bit in the
        # load's predecessor mask.
        s.pred[i].write_data.v = (
            s.occupied | (s.admit & Bits(SLOTS, STORE_MASK)) if i < LOAD_SLOTS else s.occupied)
        s.cached.write_data[i].v = s.load_cached if i < LOAD_SLOTS else s.store_cached
        s.aligned.write_data[i].v = (
            s.ld_access.decode_aligned if i < LOAD_SLOTS else s.st_access.decode_aligned)
        s.acknowledged.write_data[i].v = 0
      else:
        # Reusing a slot gives it a new identity. Clear the old dependency so an
        # older request cannot wait on its own successor.
        s.pred[i].write_data.v = s.pred[i].read_data & ~s.admit
        if ((s.retire_ack and s.responses_ack_owner[i]) or (s.retire_reply and s.responses_reply_owner[i]) or
            (s.retire_live and zext(s.probed_ld, LOOP_BITS) == i)):
          s.acknowledged.write_data[i].v = 1

        # Normal issue goes from QUEUED to PICKED to PROBE. A blocked probe can
        # requeue, while a miss that lost arbitration waits in RETRY.
        if s.phase[i].read_data == QUEUED:
          if s.ld_select[i] or s.st_select[i]:
            s.phase[i].write_data.v = PICKED
        elif s.phase[i].read_data == PICKED:
          if not s.aligned.read_data[i]:
            s.phase[i].write_data.v = DONE
          elif i < LOAD_SLOTS and s.forward:
            s.phase[i].write_data.v = DONE
          elif ((i < LOAD_SLOTS and (s.issue_load)) or
                (i >= LOAD_SLOTS and (s.issue_store))):
            s.phase[i].write_data.v = PROBE
          else:
            s.phase[i].write_data.v = QUEUED
        elif s.phase[i].read_data == PROBE:
          if ((s.resolve_start and zext(s.resolve_slot, LOOP_BITS) == i) or
              (s.resolve_side and zext(s.probed_ld, LOOP_BITS) == i)):
            s.phase[i].write_data.v = BACKGROUND
          elif i < LOAD_SLOTS and s.resolve_load_hit:
            s.phase[i].write_data.v = DONE
          elif i >= LOAD_SLOTS and s.resolve_store_hit:
            s.phase[i].write_data.v = FREE if overlap and s.acknowledged.read_data[i] else DONE
          elif ((s.resolve_miss_l if i < LOAD_SLOTS else s.resolve_miss_s) and
                (s.status_state != IDLE or s.resolve_start)):
            s.phase[i].write_data.v = RETRY
          else:
            s.phase[i].write_data.v = QUEUED
        elif s.phase[i].read_data == RETRY:
          if s.status_state == IDLE and not s.resolve_start:
            s.phase[i].write_data.v = QUEUED
        elif s.phase[i].read_data == BACKGROUND and zext(s.completed_slot, LOOP_BITS) == i:
          if s.completed_valid:
            s.phase[i].write_data.v = DONE

        # Hold the slot until its consumer takes the result. A cached store may
        # already have received an early acknowledgement.
        elif s.phase[i].read_data == DONE:
          if ((s.retire_ack and s.responses_ack_owner[i]) or s.acknowledged.read_data[i] or
              (s.retire_reply and s.responses_reply_owner[i])):
            s.phase[i].write_data.v = FREE


def build_reads(s, layout, overlap):
  """Read the selected slots on s using the address slices in layout.

  overlap allows an incoming load to pass stores to disjoint byte lanes.
  """
  index, word = layout.index, layout.word
  beat = layout.beat
  # Capture the opaque bit at elaboration. PyMTL loses the register
  # array index if the loop reads s.req[i].read_data.opaque directly.
  opaque = Memory.req.opaque.slice.start
  s.forward = Wire(1)
  s.forwarded = Wire(WORD_BITS)
  s.youngest = [Wire(SLOTS) for _ in range(WORD_BYTES)]
  s.hazard = Wire(STORE_SLOTS)
  s.connect(s.picked_forward, s.forward)
  s.connect(s.responses_ack, s.ack_select)
  s.connect(s.responses_reply, s.reply_select)
  s.connect(s.responses_data, s.next_reply)
  s.connect(s.select_load, s.ld_select)
  s.connect(s.select_store, s.st_select)

  # For each byte, pick the last older store covering that byte.
  @s.combinational
  def forward_bytes():
    s.forwarded.v = 0
    for b in range(WORD_BYTES):
      s.youngest[b].v = 0
      for j in range(LOAD_SLOTS, SLOTS):
        s.youngest[b][j].v = s.conflict[s.picked_ld][j] and s.mask[j].read_data[b]

        # Drop j if a younger matching store k also covers this byte. Different
        # bytes can come from different stores.
        for k in range(LOAD_SLOTS, SLOTS):
          if s.conflict[s.picked_ld][k] and s.mask[k].read_data[b] and s.pred[k].read_data[j]:
            s.youngest[b][j].v = 0
        # At most one store wins each byte. OR the enabled lanes so
        # there is no second priority mux after the age comparison.
        if s.youngest[b][j]:
          s.forwarded[8*b:8*b+8].v = (s.forwarded[8*b:8*b+8] |
                                      s.store_data[j-LOAD_SLOTS].read_data[8*b:8*b+8])
    s.forward.v = (s.picked_valid and s.cached.read_data[s.picked_ld] and
                   (s.covered[s.picked_ld] & s.mask[s.picked_ld].read_data) == s.mask[s.picked_ld].read_data)

  @s.combinational
  def candidates():
    s.empty_value.v = s.occupied == 0
    s.responses_pending.v = s.can_reply != 0
    s.select_ordered.v = s.uncached == 0
    s.select_hint_space.v = s.available[0:LOAD_SLOTS] != 0 and s.pending[LOAD_SLOTS:SLOTS] == 0
    s.select_cached.v = (s.ld_select & s.cached.read_data) != 0
    s.select_tag.v = 0
    for i in range(LOAD_SLOTS):
      if s.ld_select[i]:
        s.select_tag.v = concat(s.req[i].read_data[LOAD_TAG_BIT], s.req[i].read_data[opaque])

  @s.combinational
  def read_picked():
    s.picked_li.v = s.index[s.picked_ld]
    s.picked_si.v = s.index[s.picked_st]
    s.picked_beat.v = s.req[s.picked_ld].read_data[beat]
    s.picked_conflict.v = s.conflict[s.picked_ld] != 0
    s.picked_load_cached.v = s.cached.read_data[s.picked_ld]
    s.picked_store_cached.v = s.cached.read_data[s.picked_st]
    s.picked_load_aligned.v = s.aligned.read_data[s.picked_ld]
    s.picked_store_aligned.v = s.aligned.read_data[s.picked_st]

  @s.combinational
  def read_probed():
    s.probed_load.v = s.req[s.probed_ld].read_data
    s.probed_store.v = s.req[s.probed_st].read_data
    s.probed_ld_cached.v = s.cached.read_data[s.probed_ld]
    s.probed_st_cached.v = s.cached.read_data[s.probed_st]
    s.probed_store_mask.v = s.mask[s.probed_st].read_data
    s.probed_store_data.v = s.store_data[s.probed_st[0:STORE_INDEX_BITS]].read_data
    s.probed_load_older.v = s.pred[s.probed_st].read_data[s.probed_ld]

  # Check all older stores while the speculative load accesses RAM.
  @s.combinational
  def incoming_load():
    s.incoming_candidate.v = (s.admit[0:LOAD_SLOTS] != 0 and s.load_cached and
                              (not s.mb_send_store_call or (overlap and s.store_cached)) and s.uncached == 0)
    s.incoming_index.v = s.mb_send_load_msg[index]
    s.incoming_beat.v = s.mb_send_load_msg[beat]
    s.incoming_slot.v = concat(Bits(1, 0), s.admit[2] | s.admit[3], s.admit[1] | s.admit[3])
    for j in range(LOAD_SLOTS, SLOTS):
      s.hazard[j-LOAD_SLOTS].v = (s.pending[j] and s.cached.read_data[j] and
                         s.req[j].read_data[word] == s.mb_send_load_msg[word] and
                         (not overlap or (s.mask[j].read_data & s.ld_access.decode_mask) != 0))

    s.incoming_hazard.v = (s.hazard != 0 or
                           (overlap and s.mb_send_store_call and
                            s.mb_send_store_msg[word] == s.mb_send_load_msg[word] and
                            (s.st_access.decode_mask & s.ld_access.decode_mask) != 0))
