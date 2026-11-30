# Buffered load forwarding

Buffered load forwarding lets a dependent instruction use a load result on
the cycle that the LSU first presents its registered completion. The baseline
wakes that dependent through shared writeback and selects it once the
notification has reached the issue entry's registered ready bit.

The comparison below changes only the `ProcConfig` field
`buffered_load_forwarding`. It defaults to `False`. The RTL generator also
accepts `--buffered-load-forwarding`. The Ti375 timing target enables it,
and the i9 timing target uses the core default.
[Core parameter](../lizard/config/general.py#L51) ·
[RTL generator](../fpga_demo/common/gen_rtl.py)

## Timing for a dependent pair

Take a load that writes physical register `p17` and an add already resident
in the integer issue queue that reads `p17`. The add's other operand is
ready. The example assumes the add wins issue selection, dispatch has room
when needed, and shared writeback accepts the load at its first opportunity.
Cycle N is the cycle that the LSU **accepts** the memory reply. Each row ends
at the next rising edge.

`peek()`, `get_updated()`, and `read(tag)` expose combinational
outputs. `take()` signals acceptance and lets the producer
release its entry at the edge. The steps in a cycle describe
signal dependencies.

| Cycle | Baseline | Buffered load forwarding |
| --- | --- | --- |
| N | The LSU accepts the tagged reply, formats the value, and captures its `ExecuteMsg` in the LSU result register at the edge. | The LSU uses the same reply and result register. |
| N+1 | The LSU presents the result to writeback. `Dataflow.write(p17, value)` writes the physical register and sends the normal wakeup. The add's issue entry captures readiness at the edge. | The LSU presents the result to both writeback and the forwarding path. The forwarded tag makes the add eligible for selection immediately. Dispatch reads the forwarded value and captures the add and its operands at the edge. |
| N+2 | The queue selects the add using the stored ready bit. Dispatch reads `p17` from the physical register file and captures the add and its operands at the edge. | The execution pipe can take the add from the dispatch register. |
| N+3 | The execution pipe can take the add from the dispatch register. | The add has already reached execute in N+2. |

In this case, reply acceptance to dependent dispatch falls from two cycles
to one. Reply acceptance to dependent execute falls from three cycles to two.
The LSU reply capture and the dispatch output register remain on either side
of the forwarding path.

## Cycle N — LSU reply and result capture

1. The data memory port exposes a response through `mb_recv_1()`. Inside
   `MemoryFlowManager`, `MemoryArbiter` exposes a read reply as
   `recv_load()` with `rdy`, `tag`, and `data`. The LSU asserts the
   method's `call` to consume the reply, which propagates back to the
   memory port. A live load needs room in the LSU result register. The
   LSU can also drain a squashed reply and release its outstanding tag.
   [Core memory-port wiring](../lizard/core/rtl/proc.py#L145) ·
   [Memory arbiter](../lizard/core/rtl/memory_arbiter.py#L118) ·
   [LSU reply acceptance](../lizard/core/rtl/backend/mem_pipe.py#L321)
2. The `recv_load` tag identifies the **outstanding load slot**. The slot
   holds the original `DispatchMsg`, which supplies the destination
   physical register `p17`, the load width and signedness, and the
   instruction header. `MemResponseStage.format(in_, data)` produces an
   `ExecuteMsg` containing `rd=p17` and the sign- or zero-extended result.
   [Response formatter](../lizard/core/rtl/backend/mem_pipe.py#L160)
3. At the edge, the LSU captures the completion in `s.result` and records
   its validity and branch mask in `s.result_valid` and `s.result_mask`.
   From N+1, `LsuMemPipe.peek()` exposes the registered completion.
   [Result registers](../lizard/core/rtl/backend/mem_pipe.py#L292) ·
   [Result capture](../lizard/core/rtl/backend/mem_pipe.py#L400)

## Cycle N+1 — Wakeup, operand read, and dispatch

1. With the option enabled, `Proc` inserts `Forwarder(forward_live=False)`
   between the LSU completion interface and the writeback arbiter.
   `Forwarder.in_peek()` reads `LsuMemPipe.peek()`. When the peek is
   ready, the completion status is valid, and the destination is valid,
   the forwarder calls `Dataflow.forward(tag=p17, value=...)` on the
   dedicated load lane. This is combinational. The forwarder reads the
   LSU result register, which supplies the storage for the forwarding path.
   [Core wiring](../lizard/core/rtl/proc.py#L357) ·
   [Forwarder](../lizard/core/rtl/forwarder.py#L79)
2. `Dataflow` publishes the destination tag and its valid bit on the last
   lane of `get_updated()`. Both `Issue` units connect that lane to their
   `CompactingIssueQueue.notify(tag)` input. The queue compares the tag
   against both source tags in each occupied entry. For selection, each
   operand is ready if its stored ready bit is set or the current load
   tag matches. Normal selection and ordering rules still choose the
   candidate returned by `Issue.peek()`.
   [Dataflow notification](../lizard/core/rtl/dataflow.py#L425) ·
   [Issue notification wiring](../lizard/core/rtl/backend/issue.py#L147) ·
   [Queue readiness logic](../lizard/util/rtl/issue_queue.py#L156)
3. `DispatchStage` reads the physical source tags from the selected
   `IssueMsg` and drives `Dataflow.read(tag)` for each operand. The
   load bypass mux supplies the actual value for the matching tag in the
   same cycle. If dispatch accepts the add, it asserts `Issue.take()`.
   At the edge, the issue entry is removed and
   `dispatch.pipeline_stage.vvm.out_reg` captures the `DispatchMsg`
   with operand values. The execution pipe can consume that message in
   N+2. If issue-time ALU wakeup is enabled too, ALU dispatch also
   requires a result reservation through the existing admission check.
   [Operand mux](../lizard/core/rtl/dataflow.py#L557) ·
   [Issue peek and take](../lizard/core/rtl/backend/issue.py#L207) ·
   [Dispatch](../lizard/core/rtl/backend/dispatch.py#L41) ·
   [Dispatch output register](../lizard/util/rtl/pipeline_stage.py#L184)

## Writeback, backpressure, and squash

- **Writeback records persistent readiness.** When writeback accepts the
  result, the arbiter asserts its memory `take()`. In the buffered
  configuration, that call passes through `Forwarder.take()` to
  `LsuMemPipe.take()`. `Writeback` calls `Dataflow.write(tag, value)`,
  which updates the physical register and its ready-table entry at the
  edge. The ordinary writeback notification also updates any waiting
  issue entry's stored ready bit. ROB completion and in-order retirement
  proceed through the normal writeback and commit path.
  [Writeback arbitration](../lizard/core/rtl/pipeline_arbiter.py#L53) ·
  [Physical register write](../lizard/core/rtl/backend/writeback.py#L35) ·
  [Ready table and write notification](../lizard/core/rtl/dataflow.py#L377)
- **A pending writeback can keep forwarding.** If the arbiter leaves the
  result in the LSU register, `peek()` continues to expose it while
  live. The LSU can therefore wake dependents on more than one
  cycle. If the load waits until cycle W for writeback, the
  baseline can first select its dependent in W+1. With forwarding
  enabled, the dependent can dispatch as early as N+1.
  A full LSU result register holds off the next live reply until
  writeback takes the current result or the current result is killed.
  [LSU result flow control](../lizard/core/rtl/backend/mem_pipe.py#L321)
- **A transient wakeup only affects selection.** The load lane is
  excluded from the loops that latch ready bits in both resident and
  incoming entries. If dispatch stalls, the dependent stays queued.
  It can see the forwarded tag again while the LSU holds the result,
  or use the persistent wakeup once the result writes back. A newly
  enqueued dependent can match the bypass after entering the queue,
  and a writeback on its enqueue cycle is captured by the normal
  enqueue wakeup logic.
  [Registered and transient queue wakeups](../lizard/util/rtl/issue_queue.py#L69) ·
  [Enqueue readiness](../lizard/util/rtl/issue_queue.py#L111)
- **A squash removes the forwarding source.** The LSU qualifies
  `peek.rdy` with the result's branch mask and the current kill
  notification. Killing that result suppresses both forwarding and
  its writeback offer. The ordinary branch recovery also discards
  younger wrong-path dependents.
  [Result liveness check](../lizard/core/rtl/backend/mem_pipe.py#L321)

The changed timing path starts at the LSU result register and runs through
the forwarder, the issue tag match and grant, the dispatch operand mux, and
the dispatch output register. The baseline puts a register edge between
the load's wakeup and dependent selection. The directed test exercises a
matching and nonmatching tag, checks that transient readiness disappears
when the notification is withdrawn, and checks that a matching entry can
be taken in the bypass cycle.
[Directed issue-queue test](../tests/core/buffered_load_forwarding_test.py#L8)
