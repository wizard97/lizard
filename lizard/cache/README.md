# Lizard caches

Instantiate the PyMTL models with a capacity of `16 << index_bits` bytes
and a line size of `1 << line_bits` bytes. The low `address_bits` select
the cacheable range. Board sizes, bus adapters and Verilog comparisons
live in [fpga_demo](../../fpga_demo/README.md#cached-demo-wrappers).

| Model | Methods provided to the core | Policy |
| --- | --- | --- |
| `ICache` | `mb_send_0`, `mb_recv_0`, `invalidate_instructions` | One way with a valid vector or four ways with tree PLRU and invalidation epochs |
| `DirectMappedDCache` | `mb_send_1`, `mb_recv_1`, `data_fence` | Direct mapped, write-back, foreground hits around one locked miss |
| `SplitPortDCache` | `mb_send_load`, `mb_recv_load`, `mb_send_store`, `mb_recv_store`, `data_fence` | One or two ways, four load slots, four store slots, banked data, secondary read and queued writeback |

## Connecting a cache

Use `connect_m` on each method. For example, to connect the split data
interface inside a parent model with an existing `s.core` instance, use

```python
from lizard.cache import SplitPortDCache

s.data = SplitPortDCache(index_bits=9, line_bits=5, ways=2)
for name in ('mb_send_load', 'mb_recv_load', 'mb_send_store',
             'mb_recv_store', 'data_fence'):
  s.connect_m(getattr(s.core, name), getattr(s.data, name))
```

The core, cache methods, request registers and response buffers share
`Memory.req` and `Memory.resp` from [interface.py](interface.py). These
are the two PyMTL bit structs defined by `MemMsg(1, 2, 64, 8)`. Use field
names such as `req.addr` and `resp.stat` instead of bus offsets. For a
subfield, compute a slice once during elaboration. For example, `Access`
uses `byte_offset = field_slice(Memory.req.addr, 0, OFFSET_BITS)` and
reads `s.decode_req[byte_offset]`. This generates a single part-select.
Slicing `s.decode_req.addr` inside a combinational block can generate
two chained selects, which Yosys can interpret relative to the entire
message. The split cache shares its address slices in
[Layout](_split/layout.py).

A load carries its second tag bit in `req.data[0]` and gets it back in
`resp.test[0]`. A response can retire on the same edge as a new request.
The `events` method exposes cache counters' input pulses.

All models require `mem_send` and `mem_recv`. The single-port models
transfer individual 64-bit beats. For a queued refill, the memory adapter
validates the line before returning its first beat and streams the remaining
beats in order. It accepts other whole-line operations through `take_read`
and `take_write`, then calls `finish_read` or `finish_write` with the fault
status. Its `read_buffer` must hold the returned line until the next read.
Both ports may admit a request on the same edge. The `overlap` option
allows a fast probe alongside a cached store, checks hazards by byte mask
and permits earlier reuse of acknowledged store slots. The `hints` option
adds `load_hint`.

`CacheArray` adapts the 1R1W `SynchronousRAM` methods to scalar lookups.
Disabled reads hold their result. Byte writes preserve unselected lanes.
The four-way replacement tree uses `AsynchronousRAM`. Controllers and
queue slots use `Register`. Enable `inspect` only in simulation because
it adds an asynchronous read port.

## Following a request through SplitPortDCache

[SplitPortDCache](split_dcache.py) connects four PyMTL submodels with
`connect_m`. The CPU and memory adapters still see the same public methods.
[methods.py](_split/methods.py) defines the internal methods and
[layout.py](_split/layout.py) supplies address slices and state encodings.

1. [RequestQueue](_split/slots.py) accepts loads into slots 0 through 3 and
   stores into slots 4 through 7. A store admitted on the same edge as a
   load is older. Only the store slots capture shifted data. For each byte
   the queue selects the youngest older writer and ORs the enabled lanes.
   It forwards the result when all requested bytes are covered. Each load
   slot formats its own buffered hit or forwarded word using the size,
   byte offset and transaction tag captured at admission.
2. [ProbePipeline](_split/pipeline.py) reads the selected slot IDs through
   `picked`, then reads the IDs associated with RAM data through `probed`.
   A new load can take an idle port immediately. The same fast-load signal
   selects the set, bank row and slot ID. A conflicting store causes the
   pipeline to discard that speculative read and retry.
3. [CacheArrays](_split/arrays.py) owns both tag copies and the banked SRAM.
   `lookup_load` and `lookup_store` sample addresses on the same edge.
   `compare` returns the hit data and victim metadata for the previous probe.
4. [MissEngine](_split/miss.py) accepts a primary miss through `start` and
   can accept a second clean read through `secondary`. Its `service` method
   on the arrays shares the maintenance port between refills, evictions
   and fence scans. A requested beat can reach the queue through `completed`
   while the rest of the line is still being installed.
5. The pipeline delivers a hit directly when the core can take it. On a
   stall it holds the word and slot ID. The internal `resolve` method
   sends the raw 64-bit hit word to the queue. The queue tracks completion
   and retirement separately so a store can be acknowledged before its write.

The [direct-mapped cache](direct_mapped_dcache.py) uses a single request
method. Its foreground lookup can serve hits while the background miss
locks one set. Both data caches use the same [access and reply helpers](common.py).

## Testing

Run `python2 lizard/cache/tests/native_test.py` from the repository root
with Cornell PyMTL and the repository on `PYTHONPATH`. This checks the
core method connections, fetches, partial stores, tagged hits, stalls,
and dirty writebacks without a board checkout.

Run `python2 lizard/cache/tests/split_test.py` to simulate each submodel
independently. The tests cover simultaneous load/store forwarding, partial
writes from all four store slots, buffered hits with four distinct load
tags, speculative replay, installation into both tag copies and early
completion.
