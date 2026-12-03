# Lizard FPGA demos

| Target | Build |
|---|---|
| [Colorlight i9 v7.2 (ECP5)](ecp5/README.md) | Playable Doom with SDRAM, SPI boot, buttons, framebuffer DMA and DVI-over-HDMI |
| [Efinix Ti375C529](ti375/playable/README.md) | Playable Doom at 160 MHz with LPDDR4x, P1 HDMI, and USB controls |

Each demo generates the core from this checkout and provides
`make bitstream` and `make sim` targets. The Ti375 also has a
[core-and-cache timing harness](ti375/README.md).

## Memory organization

| Resource | Ti375 default | i9 at 32.5 MHz |
| --- | ---: | ---: |
| Core memory issue queue | 3 entries | 4 entries |
| Core ROB | 16 entries | 8 entries |
| Core outstanding load slots | 2 | 2 |
| Core store queue | 8 entries | 8 entries |
| Core committed store credits | 2 | 2 |
| Wrapper I-cache | 32 KiB, four-way, 64-byte lines | 16 KiB, four-way, 16-byte lines |
| Wrapper D-cache | 32 KiB, eight banks, 64-byte lines | 16 KiB, classic, 16-byte lines |
| D-cache request interface | Separate load and store ports | Shared port through a two-entry FIFO with empty bypass |

### Core load path

Rename reserves a ROB entry and a physical destination. The load waits
for its address operands in the memory issue queue. Dispatch reads
the physical register and the load/store unit adds the displacement.
The memory flow manager checks older stores for address overlap. Store
addresses receive issue priority, and the memory queue preserves the
ordering needed while an older store's address is unresolved.

With store queue forwarding enabled, the core can satisfy a load when
ready older stores cover all requested bytes. Each byte is selected
from its youngest older writer. The forwarded load uses the LSU's
registered result slot and takes no outstanding request tag.

A load that goes to the cache occupies one of the two tagged slots
until it receives a reply. A squashed load keeps its tag while the
reply drains. The LSU formats the value, and writeback updates the
physical register and ROB. The i9 profile wakes dependents early when
the LSU accepts a live cache reply.

### Core store path

Rename also reserves a store ID. The address operation goes through
the memory issue queue. The store data can arrive independently
through the integer queue and store-data pipe. The store queue records
the byte address, width, data, and readiness for that ID.

At the ROB head, the store can retire once its address and data are
ready and the wrapper accepts the store request. This frees the store
ID and consumes an acknowledgment credit. The credit returns on
the store reply. A dirty line may stay in the D-cache until eviction
or a fence. FENCE waits for outstanding stores and cache maintenance.
FENCE.I also invalidates the instruction cache and branch-target state.

### FPGA boundary

The LSU calls `send_load` and commit calls `send_store` internally.
The Ti375 wrapper exposes independent request ports that can accept a
load and a committed store in the same cycle. Its banked D-cache has
four load and four store request slots, one maintenance engine, and one
shared reply channel. Cache-side forwarding uses admitted stores.

The default i9 wrapper accepts one data request per cycle. The core
arbiter gives a committed store priority on that port. The FIFO lets
a request reach the cache immediately when empty and the cache is ready.
The classic D-cache has a foreground lookup and a background refill
or writeback engine. It forwards a just-written word on a matching
lookup. The game bus supplies a 16 KiB write-through second-level
cache, SDRAM, flash and memory-mapped peripherals. The Ti375 timing
harness exposes full-line backing-memory commands and its benchmark
replay models DDR4.
