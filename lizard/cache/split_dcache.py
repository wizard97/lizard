# -*- coding: utf-8 -*-
"""Wire the four method-based components of the split-port data cache.

                  Processor
                │           ▲
           Requests      Responses
                ▼           │
        ┌──────────────┐    │
        │ RequestQueue │◄───┼──────────────┐
        └──────┬───────┘    │              │
               ▼            │              │
        ┌───────────────────┴─┐     ┌──────┴───────┐
        │    ProbePipeline    │────►│  MissEngine  │
        └──────────┬──────────┘     └──────┬───────┘
                   │                       │
                   ▼                       ▼
             ┌────────────────────────────────┐
             │          CacheArrays           │
             └────────────────────────────────┘
"""

from pymtl import Model
from lizard.util.rtl.interface import UseInterface
from .interface import DCacheInterface
from ._split.layout import Layout
from ._split.slots import RequestQueue
from ._split.pipeline import ProbePipeline
from ._split.arrays import CacheArrays
from ._split.miss import MissEngine


class SplitPortDCache(Model):
  """Buffer four loads and four committed stores on independent ports.

  index_bits sets total capacity to 16 << index_bits bytes.
  line_bits selects 16, 32 or 64 bytes per line (4, 5 or 6 offset bits).
  address_bits selects the low cacheable bits. Higher addresses bypass.
  ways selects one or two lines per set.
  overlap lets an arriving load probe alongside a cacheable store,
  checks byte conflicts and releases acknowledged stores earlier.
  hints exposes a predicted load tag and admission status to the core.
  inspect adds a simulation-only byte lookup.
  mask_only_writes uses the byte mask as the sole data bank write enable.

  The adapter must validate each line before returning its first beat.
  A load may consume its beat while the remaining words are installed.
  """

  def __init__(s, index_bits=11, line_bits=6, address_bits=23, ways=2,
               overlap=True, hints=True, inspect=False, mask_only_writes=False):
    assert ways in (1, 2) and 4 <= line_bits <= 6
    s.index_bits = index_bits
    layout = Layout(index_bits, line_bits, ways, address_bits)
    UseInterface(s, DCacheInterface(address_bits, inspect, line_bits, hints))

    s.queue = RequestQueue(layout, overlap)
    s.pipe = ProbePipeline(layout, overlap, hints)
    s.arrays = CacheArrays(layout, inspect, mask_only_writes)
    s.miss = MissEngine(layout)

    # Keep the CPU and memory contracts on the parent. Each method has a
    # single owner, even when a response and a new request share an edge.
    s.connect_m(s.mb_send_load, s.queue.mb_send_load)
    s.connect_m(s.mb_send_store, s.queue.mb_send_store)
    s.connect_m(s.mb_recv_load, s.pipe.mb_recv_load)
    s.connect_m(s.mb_recv_store, s.pipe.mb_recv_store)
    if hints:
      s.connect_m(s.load_hint, s.pipe.load_hint)
    if inspect:
      s.connect_m(s.inspect, s.arrays.inspect)
    for name in ('data_fence', 'events', 'take_read', 'take_write',
                 'finish_read', 'finish_write'):
      s.connect_m(getattr(s, name), getattr(s.miss, name))
    s.wrap(s.miss, ignore=['service', 'empty'])

    for name in ('select', 'incoming', 'picked', 'probed', 'responses',
                 'retire', 'issue', 'resolve'):
      s.connect_m(getattr(s.pipe, name), getattr(s.queue, name))
    for name in ('lookup_load', 'lookup_store', 'compare', 'update'):
      s.connect_m(getattr(s.pipe, name), getattr(s.arrays, name))
    for name in ('start', 'secondary', 'record_hit'):
      s.connect_m(getattr(s.pipe, name), getattr(s.miss, name))
    s.connect_m(s.pipe.status, s.miss.status)
    s.connect_m(s.queue.status, s.miss.status)
    s.connect_m(s.queue.completed, s.miss.completed)
    s.connect_m(s.miss.empty, s.queue.empty)
    s.connect_m(s.miss.service, s.arrays.service)
