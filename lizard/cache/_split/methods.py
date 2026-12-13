"""Contracts between queue, probe pipeline, arrays and miss engine."""

from lizard.util.rtl.method import MethodSpec

from ..interface import Memory, WORD_BYTES, WORD_BITS
from .layout import BANK_ROW_BITS, SLOTS, SLOT_BITS


def queue_methods(layout):
  """Read only the two issue stages, then report their outcomes to the slots.

  layout sets the widths of set indices and beat offsets.
  The queue samples issue, resolve and retire on every edge. Their flags
  are independent because a hit, store acknowledgement and new load can
  occur together. No additional ready signal gates those updates.
  """
  sb, bb = layout.set_bits, layout.beat_bits
  return [
      MethodSpec('select', rets=dict(load=SLOTS, store=SLOTS, tag=2, cached=1,
                                     hint_space=1, ordered=1), call=False, rdy=False),
      MethodSpec('incoming', rets=dict(candidate=1, index=sb, beat=bb, slot=SLOT_BITS,
                                       hazard=1), call=False, rdy=False),
      MethodSpec('picked', args=dict(ld=SLOT_BITS, st=SLOT_BITS, valid=1),
                 rets=dict(li=sb, si=sb, beat=bb, conflict=1, forward=1,
                           load_cached=1, store_cached=1, load_aligned=1, store_aligned=1),
                 call=False, rdy=False),
      MethodSpec('probed', args=dict(ld=SLOT_BITS, st=SLOT_BITS),
                 rets=dict(load=Memory.req, store=Memory.req, ld_cached=1, st_cached=1,
                           store_mask=WORD_BYTES, store_data=WORD_BITS, load_older=1),
                 call=False, rdy=False),
      MethodSpec('responses', args=dict(ack_owner=SLOTS, reply_owner=SLOTS, buffered=1),
                 rets=dict(ack=SLOTS, reply=SLOTS, data=Memory.resp, pending=1),
                 call=False, rdy=False),
      MethodSpec('retire', args=dict(ack=1, reply=1, live=1), call=False, rdy=False),
      MethodSpec('issue', args=dict(fast=1, load=1, store=1), call=False, rdy=False),
      MethodSpec('resolve', args=dict(load_hit=1, word=WORD_BITS, store_hit=1,
                                      miss_l=1, miss_s=1, start=1, slot=SLOT_BITS, side=1),
                 call=False, rdy=False),
  ]


def probe_methods(layout):
  """Size lookup, compare and write methods for the banks in layout."""
  sb, tb, bb = layout.set_bits, layout.tag_bits, layout.beat_bits
  return [
      MethodSpec('lookup_load', args=dict(index=sb, row=BANK_ROW_BITS), rdy=False),
      MethodSpec('lookup_store', args=dict(index=sb), rdy=False),
      MethodSpec('compare', args=dict(load_tag=tb, store_tag=tb, bank=sb,
                                      load_valid=1, store_valid=1),
                 rets=dict(ld_hit=1, st_hit=1, dirty=1, word=WORD_BITS,
                           ld_way=1, st_way=1, ld_meta=tb+2, st_meta=tb+2),
                 call=False, rdy=False),
      MethodSpec('update', args=dict(index=sb, tag=tb, beat=bb,
                                     data=WORD_BITS, mask=WORD_BYTES), rdy=False),
  ]


def miss_methods(layout):
  """Define primary and secondary miss requests using the tag widths in layout."""
  sb, tb = layout.set_bits, layout.tag_bits
  return [
      MethodSpec('start', args=dict(slot=SLOT_BITS, req=Memory.req, index=sb, way=1,
                                    meta=tb+2, cached=1), rdy=False),
      MethodSpec('secondary', args=dict(slot=SLOT_BITS, req=Memory.req, way=1), rdy=False),
      MethodSpec('record_hit', rdy=False),
  ]


def status_method(layout):
  """Broadcast the locks and active set indices sized by layout."""
  sb = layout.set_bits
  return MethodSpec('status', rets=dict(state=4, failed=1, fence=1, locked=1,
                                        active=sb, side_valid=1, side_index=sb,
                                        victim_read=1, fill=1), call=False, rdy=False)


def empty_method():
  """Report when every queue slot is free so a fence can start its scan."""
  return MethodSpec('empty', rets={'value': 1}, call=False, rdy=False)


def completion_method():
  """Return the owning slot and response of an early or completed refill."""
  return MethodSpec('completed', rets=dict(slot=SLOT_BITS, msg=Memory.resp, valid=1),
                    call=False, rdy=False)


def service_method(layout):
  """Size the shared fence, eviction and refill port from layout."""
  sb, tb = layout.set_bits, layout.tag_bits
  return MethodSpec('service',
                    args=dict(clear=1, scan_read=1, scan=sb, scan_way=1, clean=1,
                              active=sb, way=1, beat=layout.beat_bits, victim_read=1,
                              victim_tag=tb, fill=1, data=WORD_BITS, install=1, tag=tb, dirty=1),
                    rets=dict(victim=WORD_BITS, scan_tag=tb+2), call=False, rdy=False)
