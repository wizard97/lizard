"""Return prediction, speculative stack updates, and redirect recovery."""

from pymtl import *
from lizard.bitutil import clog2nz
from lizard.config.general import ILEN_BYTES, XLEN
from lizard.core.rtl.frontend.branch_predictor.interface import (
    HandleRedirectSpec, InvalidateAllSpec)
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


class ReturnStackUpdate(Model):
  """Compute the next packed stack and count for a call or return."""

  def __init__(s, depth, address_bits):
    word_bits = address_bits - 2
    stack_bits = depth * word_bits
    count_bits = clog2nz(depth + 1)
    tail_bits = stack_bits - word_bits
    UseInterface(s, Interface([
        MethodSpec(
            'compute_next_state',
            args={'stack': stack_bits, 'count': count_bits, 'pc': XLEN,
                  'push': Bits(1), 'pop': Bits(1)},
            rets={'next_stack': stack_bits, 'next_count': count_bits},
            call=False, rdy=False),
    ]))
    s.link = Wire(XLEN)

    @s.combinational
    def compute_next_state():
      s.link.v = s.compute_next_state_pc + ILEN_BYTES
      s.compute_next_state_next_stack.v = s.compute_next_state_stack
      s.compute_next_state_next_count.v = s.compute_next_state_count
      if s.compute_next_state_push:
        if s.compute_next_state_pop and s.compute_next_state_count != 0:
          s.compute_next_state_next_stack.v = concat(
              s.compute_next_state_stack[word_bits:stack_bits], s.link[2:address_bits])
        else:
          s.compute_next_state_next_stack.v = concat(
              s.compute_next_state_stack[0:tail_bits], s.link[2:address_bits])
          if s.compute_next_state_count < depth:
            s.compute_next_state_next_count.v = s.compute_next_state_count + 1
      elif s.compute_next_state_pop and s.compute_next_state_count != 0:
        s.compute_next_state_next_stack.v = s.compute_next_state_stack >> word_bits
        s.compute_next_state_next_count.v = s.compute_next_state_count - 1


class ReturnAddressStack(Model):
  """Predict returns from a speculative stack updated on accepted fetches.

  Use the saved address directly for a return with a zero JALR immediate
  and a nonempty stack. Keep a second stack updated by resolved jumps. Save the speculative
  stack after applying a fetched branch or jump's hint, indexed by a
  folded PC and checked with a PC tag. On a misprediction, restore the
  matching snapshot when present. Commit redirects and snapshot misses
  use the resolved stack, including any jump resolved on the same cycle.
  Redirects invalidate the snapshot table. With synchronous snapshots,
  the RAM reply feeds the first prediction after a branch redirect and
  then updates the speculative stack registers.
  """

  def __init__(s, depth, address_bits, snapshot_bits, synchronous_snapshots=False,
               ram_layout=None):
    """Apply ram_layout only when snapshots use synchronous storage."""
    word_bits = address_bits - 2
    stack_bits = depth * word_bits
    count_bits = clog2nz(depth + 1)
    snapshot_hi = 2 + snapshot_bits
    snapshot_end = snapshot_hi + snapshot_bits
    snapshots = 1 << snapshot_bits
    shadow_bits = stack_bits + count_bits
    entry_bits = shadow_bits + word_bits

    UseInterface(s, Interface([
        MethodSpec(
            'predict_return',
            args={'is_return': 1, 'jalr_imm_is_zero': 1},
            rets={'target': XLEN, 'valid': 1}, call=False, rdy=False),
        MethodSpec(
            'observe_fetched_branch',
            args={'pc': XLEN, 'control_flow': 1, 'is_call': 1, 'is_return': 1},
            rets=None, call=True, rdy=False),
        HandleRedirectSpec(),
        MethodSpec(
            'observe_resolved_branch',
            args={'pc': XLEN, 'is_call': 1, 'is_return': 1},
            rets=None, call=True, rdy=False),
        InvalidateAllSpec(),
    ]))

    s.spec = ReturnStackUpdate(depth, address_bits)
    s.resolved = ReturnStackUpdate(depth, address_bits)
    s.connect(s.spec.compute_next_state_pc, s.observe_fetched_branch_pc)
    s.connect(s.spec.compute_next_state_push, s.observe_fetched_branch_is_call)
    s.connect(s.spec.compute_next_state_pop, s.observe_fetched_branch_is_return)
    s.connect(s.resolved.compute_next_state_pc, s.observe_resolved_branch_pc)

    s.stack = Register(RegisterInterface(stack_bits, enable=True), reset_value=0)
    s.count = Register(RegisterInterface(count_bits, enable=True), reset_value=0)
    s.resolved_stack = Register(RegisterInterface(stack_bits), reset_value=0)
    s.resolved_count = Register(RegisterInterface(count_bits), reset_value=0)
    s.connect(s.resolved.compute_next_state_stack, s.resolved_stack.read_data)
    s.connect(s.resolved.compute_next_state_count, s.resolved_count.read_data)
    s.advance_stack = Wire(1)
    s.connect(s.stack.write_call, s.advance_stack)
    s.connect(s.count.write_call, s.advance_stack)

    s.capture = Wire(snapshot_bits)
    s.restore = Wire(snapshot_bits)
    s.recovery_hit = Wire(1)
    s.top = Wire(word_bits)
    s.saved = Wire(entry_bits)
    s.capture_mask = Wire(snapshots)
    s.clear_snapshots = Wire(1)
    s.record_snapshot = Wire(1)
    s.snapshot_valid = Register(
        RegisterInterface(snapshots, enable=True), reset_value=0)
    s.restore_due = Wire(1)
    if synchronous_snapshots:
      s.snapshot = SynchronousRAM(
          SynchronousRAMInterface(entry_bits, snapshots, 1, 1, write_forwarding=True,
                                  layout=ram_layout))
      s.connect(s.snapshot.set_read_address_addr[0], s.restore)
      s.connect(s.saved, s.snapshot.read_result_data[0])
      s.restore_pending = Register(RegisterInterface(1), reset_value=0)
      s.restore_valid = Register(RegisterInterface(1))
      s.restore_pc = Register(RegisterInterface(word_bits))
      s.connect(s.restore_due, s.restore_pending.read_data)
      s.connect(s.restore_pc.write_data, s.observe_resolved_branch_pc[2:address_bits])
      s.connect(s.recovery_hit, 0)

      @s.combinational
      def restore_synchronous_snapshot():
        s.restore_pending.write_data.v = (
            s.handle_redirect_branch_redirect and not s.handle_redirect_commit_redirect and
            not s.invalidate_all_call)
        s.restore_valid.write_data.v = s.snapshot_valid.read_data[s.restore]
        matching = (s.restore_due and s.restore_valid.read_data and
                    s.saved[shadow_bits:entry_bits] == s.restore_pc.read_data)
        # The RAM result can be used on the first fetch after redirect.
        s.spec.compute_next_state_stack.v = s.saved[0:stack_bits] if matching else s.stack.read_data
        s.spec.compute_next_state_count.v = s.saved[stack_bits:shadow_bits] if matching else s.count.read_data
    else:
      s.snapshot = AsynchronousRAM(
          AsynchronousRAMInterface(entry_bits, snapshots, 1, 1))
      s.connect(s.snapshot.read_addr[0], s.restore)
      s.connect(s.saved, s.snapshot.read_data[0])
      s.connect(s.spec.compute_next_state_stack, s.stack.read_data)
      s.connect(s.spec.compute_next_state_count, s.count.read_data)
      s.connect(s.restore_due, 0)

      @s.combinational
      def restore_asynchronous_snapshot():
        s.recovery_hit.v = s.snapshot_valid.read_data[s.restore] and (
            s.saved[shadow_bits:entry_bits] == s.observe_resolved_branch_pc[2:address_bits])
    s.connect(s.snapshot.write_addr[0], s.capture)
    s.connect(s.snapshot.write_call[0], s.record_snapshot)

    @s.combinational
    def lookup():
      s.capture.v = s.observe_fetched_branch_pc[2:snapshot_hi] ^ s.observe_fetched_branch_pc[
          snapshot_hi:snapshot_end]
      s.restore.v = s.observe_resolved_branch_pc[2:snapshot_hi] ^ s.observe_resolved_branch_pc[
          snapshot_hi:snapshot_end]
      s.resolved.compute_next_state_push.v = (
          s.observe_resolved_branch_call and s.observe_resolved_branch_is_call)
      s.resolved.compute_next_state_pop.v = (
          s.observe_resolved_branch_call and s.observe_resolved_branch_is_return)
      s.predict_return_valid.v = (s.predict_return_is_return and
                                  s.predict_return_jalr_imm_is_zero and
                                  s.spec.compute_next_state_count != 0)
      s.top.v = s.spec.compute_next_state_stack[0:word_bits]
      s.predict_return_target.v = zext(s.top, XLEN) << 2

    @s.combinational
    def track():
      s.resolved_stack.write_data.v = s.resolved.compute_next_state_next_stack
      s.resolved_count.write_data.v = s.resolved.compute_next_state_next_count
      branch_redirect = s.handle_redirect_branch_redirect
      commit_redirect = s.handle_redirect_commit_redirect
      s.advance_stack.v = (s.invalidate_all_call or branch_redirect or
                           commit_redirect or s.observe_fetched_branch_call or s.restore_due)
      s.stack.write_data.v = s.spec.compute_next_state_next_stack
      s.count.write_data.v = s.spec.compute_next_state_next_count
      if s.restore_due and not s.observe_fetched_branch_call:
        s.stack.write_data.v = s.spec.compute_next_state_stack
        s.count.write_data.v = s.spec.compute_next_state_count
      if s.invalidate_all_call:
        s.stack.write_data.v = 0
        s.count.write_data.v = 0
        s.resolved_stack.write_data.v = 0
        s.resolved_count.write_data.v = 0
      elif branch_redirect or commit_redirect:
        if branch_redirect and not commit_redirect and s.recovery_hit:
          s.stack.write_data.v = s.saved[0:stack_bits]
          s.count.write_data.v = s.saved[stack_bits:shadow_bits]
        else:
          s.stack.write_data.v = s.resolved.compute_next_state_next_stack
          s.count.write_data.v = s.resolved.compute_next_state_next_count

    @s.combinational
    def checkpoints():
      s.clear_snapshots.v = (s.invalidate_all_call or
                             s.handle_redirect_branch_redirect or
                             s.handle_redirect_commit_redirect)
      s.record_snapshot.v = (s.observe_fetched_branch_call and
                             s.observe_fetched_branch_control_flow and
                             not s.reset and not s.clear_snapshots)
      s.capture_mask.v = Bits(snapshots, 1) << s.capture
      s.snapshot_valid.write_call.v = s.clear_snapshots or s.record_snapshot
      s.snapshot_valid.write_data.v = 0 if s.clear_snapshots else (
          s.snapshot_valid.read_data | s.capture_mask)
      s.snapshot.write_data[0].v = concat(s.observe_fetched_branch_pc[2:address_bits],
                                          s.spec.compute_next_state_next_count,
                                          s.spec.compute_next_state_next_stack)
