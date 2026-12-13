"""Forwarding, RAM issue, hit arbitration and the core response path."""

from pymtl import Model, Bits, Wire, concat
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.interface import Interface, UseInterface
from ..interface import Memory, DCacheInterface
from ..common import Reply, VALID_DIRTY
from .layout import CLEAR, IDLE, RECEIVE, BANK_ROW_BITS, SLOTS, SLOT_BITS
from .methods import queue_methods, status_method, probe_methods, miss_methods


class ProbePipeline(Model):
  """Schedule tag and data reads and deliver hits to the core.

  layout supplies address and bank slices. overlap checks simultaneous
  loads and stores for a same-row collision. hints enables a one-cycle
  forecast of the load tag. Only a normal response can retire the load.
  """

  def __init__(s, layout, overlap, hints):
    core = DCacheInterface(layout.address_bits, line_bits=layout.line_bits, hints=hints)
    methods = [core['mb_recv_store'], core['mb_recv_load']]
    if hints:
      methods.append(core['load_hint'])
    UseInterface(s, Interface(methods))
    s.require(status_method(layout))
    s.require(*queue_methods(layout))
    s.require(*probe_methods(layout))
    s.require(*miss_methods(layout))
    build_probes(s, layout, int(overlap))
    build_responses(s, layout, hints)
    connect_stages(s, layout)


def build_probes(s, layout, overlap):
  """Set up probes on s with bank geometry from layout and overlap replay checks."""
  sb, tb = layout.set_bits, layout.tag_bits
  beat = layout.beat
  bank_bits, bank_mask = layout.bank_bits, layout.banks - 1

  # A stalled response keeps its slot ID so the queue retires exactly the request
  # the core accepted.
  s.ack_owner = Register(RegisterInterface(SLOTS))
  s.reply_owner = Register(RegisterInterface(SLOTS))
  s.buffered = Register(RegisterInterface(1))
  s.buffer_data = Register(RegisterInterface(Memory.resp))
  s.live = Wire(1)
  s.reply_take = Wire(1)
  s.ack_take = Wire(1)
  s.live_take = Wire(1)

  # lp/sp name the slots picked for issue. ld/st and li/si hold the
  # slot IDs and set indices that travel with the synchronous RAM result.
  s.ld_pick = Register(RegisterInterface(1))
  s.st_pick = Register(RegisterInterface(1))
  s.lp = Register(RegisterInterface(SLOT_BITS))
  s.sp = Register(RegisterInterface(SLOT_BITS))
  s.ld_probe = Register(RegisterInterface(1))
  s.st_probe = Register(RegisterInterface(1))
  s.replay = Register(RegisterInterface(1))
  s.ld = Register(RegisterInterface(SLOT_BITS))
  s.st = Register(RegisterInterface(SLOT_BITS))
  s.li = Register(RegisterInterface(sb))
  s.si = Register(RegisterInterface(sb))
  s.ld_bank = Register(RegisterInterface(sb))

  # RAM results belong to the previous cycle's probe. A concurrent fill can make
  # that result stale before it reaches the core.
  s.store_write = Wire(1)
  s.stale = Wire(1)
  s.miss_l = Wire(1)
  s.miss_s = Wire(1)

  # The miss engine takes one primary request. A second clean load can use the
  # independent line-read port during a refill.
  s.start_l = Wire(1)

  # A new load can use an idle probe port on its admission cycle. Conflicts
  # discovered in parallel force replay through the queue.
  s.fast = Wire(1)
  s.fast_replay = Wire(1)
  s.lp_read = Wire(1)
  s.sp_read = Wire(1)
  s.lp_bypass = Wire(1)
  s.sp_bypass = Wire(1)
  s.load_index = Wire(sb)
  s.load_row = Wire(BANK_ROW_BITS)
  s.load_read = Wire(1)

  @s.combinational
  def probes():
    s.store_write.v = (s.st_probe.read_data and s.compare_st_hit and (not s.status_fill or s.compare_dirty) and
                       not (s.status_locked and s.si.read_data == s.status_active) and
                       not (s.status_side_valid and s.si.read_data == s.status_side_index) and
                       not (s.status_fill and (s.si.read_data & bank_mask) == (s.status_active & bank_mask)))
    s.stale.v = ((s.status_locked and s.li.read_data == s.status_active) or
                 (s.status_side_valid and s.li.read_data == s.status_side_index))
    s.miss_l.v = (s.ld_probe.read_data and not s.replay.read_data and not s.compare_ld_hit and not s.stale and
                  not (s.store_write and s.si.read_data == s.li.read_data))
    s.miss_s.v = s.st_probe.read_data and not s.compare_st_hit

    # When both probes miss, use their recorded order to pick the older request. A
    # secondary miss cannot displace a dirty victim.
    s.start_l.v = s.status_state == IDLE and s.miss_l and (not s.miss_s or s.probed_load_older)
    s.start_call.v = s.start_l or (s.status_state == IDLE and s.miss_s)
    s.start_slot.v = s.ld.read_data if s.start_l else s.st.read_data
    s.start_index.v = s.li.read_data if s.start_l else s.si.read_data
    s.start_way.v = s.compare_ld_way if s.start_l else s.compare_st_way
    s.start_meta.v = s.compare_ld_meta if s.start_l else s.compare_st_meta
    s.secondary_call.v = (s.status_state == RECEIVE and not s.status_side_valid and s.miss_l and
                      s.probed_ld_cached and s.compare_ld_meta[tb:tb+2] != VALID_DIRTY)

  @s.combinational
  def schedule():

    # Check both active locks and misses starting on this edge. A store changing the
    # dirty bit also competes for the tag port.
    s.lp_read.v = (s.ld_pick.read_data and s.picked_load_cached and not s.picked_conflict and
                   not (s.status_victim_read and (s.picked_li & bank_mask) == (s.status_active & bank_mask)) and
                   not (s.status_locked and s.picked_li == s.status_active) and
                   not (s.status_side_valid and s.picked_li == s.status_side_index) and
                   not (s.start_call and s.picked_li == s.start_index) and
                   not (s.secondary_call and s.picked_li == s.li.read_data) and
                   not (s.store_write and s.picked_li == s.si.read_data and
                        (not s.compare_dirty or s.picked_beat == s.probed_store[beat])))
    s.sp_read.v = (s.st_pick.read_data and s.picked_store_cached and
                   not (s.status_locked and s.picked_si == s.status_active) and
                   not (s.status_side_valid and s.picked_si == s.status_side_index) and
                   not (s.start_call and s.picked_si == s.start_index) and
                   not (s.secondary_call and s.picked_si == s.li.read_data) and
                   not (s.store_write and not s.compare_dirty and s.picked_si == s.si.read_data))
    s.lp_bypass.v = (s.ld_pick.read_data and not s.picked_load_cached and s.picked_load_aligned and
                     s.status_state == IDLE and not s.start_call)
    s.sp_bypass.v = (s.st_pick.read_data and not s.picked_store_cached and s.picked_store_aligned and
                     s.status_state == IDLE and not s.start_call)

    # The incoming load skips the pick stage. Only use this path when no queued load
    # already owns the RAM port.
    s.fast.v = (not s.ld_pick.read_data and s.incoming_candidate and
                not (s.status_victim_read and (s.incoming_index & bank_mask) == (s.status_active & bank_mask)) and
                not (s.status_locked and s.incoming_index == s.status_active) and
                not (s.status_side_valid and s.incoming_index == s.status_side_index) and
                not (s.start_call and s.incoming_index == s.start_index) and
                not (s.secondary_call and s.incoming_index == s.li.read_data))
    # A speculative read can race a pending store or a store arriving now. Suppress
    # its hit next cycle and retry with normal dependency checks.
    s.fast_replay.v = (s.incoming_hazard or
                       (s.store_write and s.incoming_index == s.si.read_data and
                        (not s.compare_dirty or
                         (overlap and s.incoming_beat == s.probed_store[beat]))))
    s.load_read.v = s.fast or s.lp_read
    # Keep the RAM address and slot ID on the same selection. Only
    # an admitted fast load can replace the picked request.
    s.load_index.v = s.incoming_index if s.fast else s.picked_li
    s.load_row.v = (concat(s.incoming_index[bank_bits:sb], s.incoming_beat) if s.fast else
                    concat(s.picked_li[bank_bits:sb], s.picked_beat))


def build_responses(s, layout, hints):
  """Build hit bypass and buffering on s using layout. hints adds load prediction."""
  s.hit_reply = Reply()
  s.connect(s.hit_reply.pack_word, s.compare_word)
  s.connect(s.hit_reply.pack_status, 0)
  bank_mask = layout.banks - 1

  # A live hit can bypass the response register if no completed load is waiting. The
  # register takes priority after a stall.
  @s.combinational
  def replies():
    s.hit_reply.pack_req.v = s.probed_load
    s.live.v = (s.ld_probe.read_data and s.compare_ld_hit and not s.stale and
                not s.buffered.read_data and not s.responses_pending)
    s.mb_recv_load_rdy.v = s.buffered.read_data or s.live
    s.mb_recv_load_msg.v = s.buffer_data.read_data if s.buffered.read_data else s.hit_reply.pack_msg
    s.reply_take.v = s.buffered.read_data and s.mb_recv_load_call
    s.live_take.v = s.live and s.mb_recv_load_call
    s.mb_recv_store_rdy.v = s.ack_owner.read_data != 0
    s.ack_take.v = s.mb_recv_store_rdy and s.mb_recv_store_call

  @s.combinational
  def pipeline():
    s.ld_pick.write_data.v = s.ld_pick.read_data
    s.st_pick.write_data.v = s.st_pick.read_data
    s.ld_probe.write_data.v = s.ld_probe.read_data
    s.st_probe.write_data.v = s.st_probe.read_data
    s.replay.write_data.v = s.replay.read_data
    s.buffered.write_data.v = s.buffered.read_data
    s.reply_owner.write_data.v = s.reply_owner.read_data
    s.ack_owner.write_data.v = s.ack_owner.read_data
    s.lp.write_data.v = s.lp.read_data
    s.sp.write_data.v = s.sp.read_data
    s.ld.write_data.v = s.ld.read_data
    s.st.write_data.v = s.st.read_data
    s.li.write_data.v = s.li.read_data
    s.si.write_data.v = s.si.read_data
    s.ld_bank.write_data.v = s.ld_bank.read_data
    s.buffer_data.write_data.v = s.buffer_data.read_data
    if s.reset:
      s.ld_pick.write_data.v = 0
      s.st_pick.write_data.v = 0
      s.ld_probe.write_data.v = 0
      s.st_probe.write_data.v = 0
      s.replay.write_data.v = 0
      s.buffered.write_data.v = 0
      s.reply_owner.write_data.v = 0
      s.ack_owner.write_data.v = 0
    else:
      s.ld_pick.write_data.v = s.select_load != 0
      s.st_pick.write_data.v = s.select_store != 0
      s.lp.write_data.v = concat(Bits(1, 0), s.select_load[2] | s.select_load[3], s.select_load[1] | s.select_load[3])
      s.sp.write_data.v = concat(Bits(1, 1), s.select_store[6] | s.select_store[7], s.select_store[5] | s.select_store[7])
      s.ld_probe.write_data.v = s.load_read or s.lp_bypass
      s.st_probe.write_data.v = s.sp_read or s.sp_bypass
      s.replay.write_data.v = s.fast and s.fast_replay
      s.ld.write_data.v = s.incoming_slot if s.fast else s.lp.read_data
      s.st.write_data.v = s.sp.read_data
      s.li.write_data.v = s.load_index
      s.si.write_data.v = s.picked_si
      s.ld_bank.write_data.v = (s.load_index & bank_mask)
      if not s.mb_recv_store_rdy or s.ack_take:
        s.ack_owner.write_data.v = s.responses_ack

      # Save the hit before the next RAM lookup overwrites it. Keep the owner
      # alongside the data until the core consumes the reply.
      if s.live and not s.live_take:
        s.buffered.write_data.v = 1
        s.reply_owner.write_data.v = Bits(SLOTS, 1) << s.ld.read_data
        s.buffer_data.write_data.v = s.hit_reply.pack_msg
      elif not s.buffered.read_data or s.reply_take:
        s.buffered.write_data.v = s.responses_reply != 0
        s.reply_owner.write_data.v = s.responses_reply
        s.buffer_data.write_data.v = s.responses_data

  # Predict the tag one cycle ahead. The hint cannot retire a request. Only the
  # normal response handshake confirms that data was delivered.
  if hints:
    s.hint_tag = Register(RegisterInterface(2))
    s.connect(s.load_hint_tag, s.hint_tag.read_data)
    s.hint_cached = Register(RegisterInterface(1))

    @s.combinational
    def predict():
      window = (not s.reset and s.status_state != CLEAR and not s.status_failed and
                not s.status_victim_read and not s.buffered.read_data and s.select_ordered)
      s.load_hint_admit.v = window and not s.ld_pick.read_data and s.select_hint_space
      s.load_hint_valid.v = window and s.ld_pick.read_data and s.hint_cached.read_data

    s.connect(s.hint_tag.write_data, s.select_tag)
    s.connect(s.hint_cached.write_data, s.select_cached)


def connect_stages(s, layout):
  """Connect the stages of s using the address slices from layout."""
  tag, beat = layout.tag, layout.beat

  # The picked IDs address the queue before the RAM read. The probed IDs
  # travel with the RAM data and address the same slots one cycle later.
  s.connect(s.picked_ld, s.lp.read_data)
  s.connect(s.picked_st, s.sp.read_data)
  s.connect(s.picked_valid, s.ld_pick.read_data)
  s.connect(s.probed_ld, s.ld.read_data)
  s.connect(s.probed_st, s.st.read_data)
  s.connect(s.issue_fast, s.fast)
  s.connect(s.responses_ack_owner, s.ack_owner.read_data)
  s.connect(s.responses_reply_owner, s.reply_owner.read_data)
  s.connect(s.responses_buffered, s.buffered.read_data)
  s.connect(s.retire_ack, s.ack_take)
  s.connect(s.retire_reply, s.reply_take)
  s.connect(s.retire_live, s.live_take)

  # Array reads sample the new address as the previous result is compared.
  s.connect(s.lookup_load_call, s.load_read)
  s.connect(s.lookup_load_index, s.load_index)
  s.connect(s.lookup_load_row, s.load_row)
  s.connect(s.lookup_store_call, s.sp_read)
  s.connect(s.lookup_store_index, s.picked_si)
  s.connect(s.compare_load_tag, s.probed_load[tag])
  s.connect(s.compare_store_tag, s.probed_store[tag])
  s.connect(s.compare_bank, s.ld_bank.read_data)
  s.connect(s.compare_store_valid, s.probed_st_cached)
  s.connect(s.update_call, s.store_write)
  s.connect(s.update_index, s.si.read_data)
  s.connect(s.update_tag, s.probed_store[tag])
  s.connect(s.update_beat, s.probed_store[beat])
  s.connect(s.update_data, s.probed_store_data)
  s.connect(s.update_mask, s.probed_store_mask)

  # Hit data and miss ownership return to the queue on the same edge.
  s.connect(s.resolve_word, s.compare_word)
  s.connect(s.resolve_store_hit, s.store_write)
  s.connect(s.resolve_miss_l, s.miss_l)
  s.connect(s.resolve_miss_s, s.miss_s)
  s.connect(s.secondary_slot, s.ld.read_data)
  s.connect(s.secondary_req, s.probed_load)
  s.connect(s.secondary_way, s.compare_ld_way)

  # Forward each decision explicitly. Connecting two caller outputs
  # structurally leaves the direction ambiguous in the RTL translator.
  @s.combinational
  def resolve_probe():
    s.resolve_start.v = s.start_call
    s.resolve_slot.v = s.start_slot
    s.resolve_side.v = s.secondary_call
    s.issue_load.v = s.lp_read or s.lp_bypass
    s.issue_store.v = s.sp_read or s.sp_bypass
    s.compare_load_valid.v = not s.replay.read_data and s.probed_ld_cached
    s.resolve_load_hit.v = s.compare_ld_hit and not s.stale
    s.record_hit_call.v = (s.ld_probe.read_data and s.resolve_load_hit) or s.store_write or s.picked_forward
    s.start_req.v = s.probed_load if s.start_l else s.probed_store
    s.start_cached.v = s.probed_ld_cached if s.start_l else s.probed_st_cached
