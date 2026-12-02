from pymtl import *
from lizard.bitutil import clog2nz
from lizard.config.general import ILEN, ILEN_BYTES, XLEN
from lizard.util.rtl.interface import UseInterface


class ReturnHint(Model):

  def __init__(s):
    s.inst = InPort(ILEN)
    s.push = OutPort(1)
    s.pop = OutPort(1)
    s.is_return = OutPort(1)
    s.is_branch = OutPort(1)
    s.rd_link = Wire(1)
    s.rs1_link = Wire(1)
    s.jalr = Wire(1)

    @s.combinational
    def decode():
      s.jalr.v = s.inst[0:7] == 0x67 and s.inst[12:15] == 0
      s.rd_link.v = s.inst[7:12] == 1 or s.inst[7:12] == 5
      s.rs1_link.v = s.inst[15:20] == 1 or s.inst[15:20] == 5
      s.push.v = (s.jalr or s.inst[0:7] == 0x6f) and s.rd_link
      s.pop.v = s.jalr and s.rs1_link and (
          not s.rd_link or s.inst[7:12] != s.inst[15:20])
      s.is_return.v = s.pop and s.inst[20:32] == 0
      s.is_branch.v = s.jalr or s.inst[0:7] == 0x6f or s.inst[0:7] == 0x63


class ReturnStackUpdate(Model):

  def __init__(s, depth, address_bits):
    word_bits = address_bits - 2
    stack_bits = depth * word_bits
    count_bits = clog2nz(depth + 1)
    tail_bits = stack_bits - word_bits
    s.stack = InPort(stack_bits)
    s.count = InPort(count_bits)
    s.address = InPort(XLEN)
    s.push = InPort(1)
    s.pop = InPort(1)
    s.next_stack = OutPort(stack_bits)
    s.next_count = OutPort(count_bits)
    s.link = Wire(XLEN)

    @s.combinational
    def update():
      s.link.v = s.address + ILEN_BYTES
      s.next_stack.v = s.stack
      s.next_count.v = s.count
      if s.push:
        if s.pop and s.count:
          s.next_stack.v = concat(s.stack[word_bits:stack_bits],
                                  s.link[2:address_bits])
        else:
          s.next_stack.v = concat(s.stack[0:tail_bits],
                                  s.link[2:address_bits])
          if s.count < depth:
            s.next_count.v = s.count + 1
      elif s.pop and s.count:
        s.next_stack.v = s.stack >> word_bits
        s.next_count.v = s.count - 1


class ReturnAddressStack(Model):

  def __init__(s, depth, address_bits, snapshot_bits, snapshot_ram=None):
    word_bits = address_bits - 2
    stack_bits = depth * word_bits
    count_bits = clog2nz(depth + 1)
    snapshot_hi = 2 + snapshot_bits
    snapshot_end = snapshot_hi + snapshot_bits
    snapshots = 1 << snapshot_bits
    shadow_bits = stack_bits + count_bits

    s.read_key = InPort(XLEN)
    s.read_inst = InPort(ILEN)
    s.read_accept = InPort(1)
    s.write_key = InPort(XLEN)
    s.write_call = InPort(1)
    s.write_push = InPort(1)
    s.write_pop = InPort(1)
    s.branch_redirect = InPort(1)
    s.commit_redirect = InPort(1)
    s.clear_call = InPort(1)
    s.valid = OutPort(1)
    s.target = OutPort(XLEN)

    s.hint = ReturnHint()
    s.connect(s.hint.inst, s.read_inst)
    s.spec = ReturnStackUpdate(depth, address_bits)
    s.resolved = ReturnStackUpdate(depth, address_bits)
    s.connect(s.spec.address, s.read_key)
    s.connect(s.spec.push, s.hint.push)
    s.connect(s.spec.pop, s.hint.pop)
    s.connect(s.resolved.address, s.write_key)
    s.stack = Wire(stack_bits)
    s.count = Wire(count_bits)
    s.resolved_stack = Wire(stack_bits)
    s.resolved_count = Wire(count_bits)
    s.active_stack = Wire(stack_bits)
    s.active_count = Wire(count_bits)
    s.connect(s.spec.stack, s.active_stack)
    s.connect(s.spec.count, s.active_count)
    s.connect(s.resolved.stack, s.resolved_stack)
    s.connect(s.resolved.count, s.resolved_count)
    s.capture = Wire(snapshot_bits)
    s.restore = Wire(snapshot_bits)
    s.recovery_hit = Wire(1)
    s.top = Wire(word_bits)
    s.snapshot_valid = [Wire(1) for _ in range(snapshots)]
    s.snapshot_write = Wire(1)
    s.invalidating = Wire(1)

    @s.combinational
    def lookup():
      s.capture.v = s.read_key[2:snapshot_hi] ^ s.read_key[
          snapshot_hi:snapshot_end]
      s.restore.v = s.write_key[2:snapshot_hi] ^ s.write_key[
          snapshot_hi:snapshot_end]
      s.resolved.push.v = s.write_call and s.write_push
      s.resolved.pop.v = s.write_call and s.write_pop
      s.valid.v = s.hint.is_return and s.active_count != 0
      s.top.v = s.active_stack[0:word_bits]
      s.target.v = zext(s.top, XLEN) << 2
      s.invalidating.v = (s.reset or s.clear_call or s.branch_redirect or
                          s.commit_redirect)
      s.snapshot_write.v = (not s.invalidating and s.read_accept and
                            s.hint.is_branch)

    @s.tick_rtl
    def checkpoint_validity():
      if s.invalidating:
        for i in range(snapshots):
          s.snapshot_valid[i].n = 0
      elif s.snapshot_write:
        s.snapshot_valid[s.capture].n = 1

    if snapshot_ram is None:
      s.snapshot = [Wire(shadow_bits) for _ in range(snapshots)]
      s.snapshot_pc = [Wire(word_bits) for _ in range(snapshots)]
      @s.combinational
      def lookup_snapshot():
        s.active_stack.v = s.stack
        s.active_count.v = s.count
        s.recovery_hit.v = s.snapshot_valid[s.restore] and (
            s.snapshot_pc[s.restore] == s.write_key[2:address_bits])

      @s.tick_rtl
      def write_snapshot():
        if s.snapshot_write:
          s.snapshot_pc[s.capture].n = s.read_key[2:address_bits]
          s.snapshot[s.capture].n = concat(s.spec.next_count, s.spec.next_stack)

      @s.tick_rtl
      def track():
        if s.reset or s.clear_call:
          s.stack.n = 0
          s.count.n = 0
          s.resolved_stack.n = 0
          s.resolved_count.n = 0
        else:
          s.resolved_stack.n = s.resolved.next_stack
          s.resolved_count.n = s.resolved.next_count
          if s.branch_redirect or s.commit_redirect:
            if s.branch_redirect and not s.commit_redirect and s.recovery_hit:
              s.stack.n = s.snapshot[s.restore][0:stack_bits]
              s.count.n = s.snapshot[s.restore][stack_bits:shadow_bits]
            else:
              s.stack.n = s.resolved.next_stack
              s.count.n = s.resolved.next_count
          elif s.read_accept:
            s.stack.n = s.spec.next_stack
            s.count.n = s.spec.next_count
    else:
      entry_bits = shadow_bits + word_bits
      s.checkpoint_ram = snapshot_ram(snapshot_bits, entry_bits)
      s.connect(s.checkpoint_ram.read_addr, s.restore)
      s.connect(s.checkpoint_ram.write_addr, s.capture)
      s.connect(s.checkpoint_ram.write_call, s.snapshot_write)
      s.restore_pending = Wire(1)
      s.restore_valid = Wire(1)
      s.restore_pc = Wire(word_bits)

      @s.combinational
      def snapshot_data():
        s.checkpoint_ram.write_data.v = concat(s.read_key[2:address_bits],
                                               s.spec.next_count,
                                               s.spec.next_stack)
        s.recovery_hit.v = (s.restore_pending and s.restore_valid and
                           s.checkpoint_ram.read_data[shadow_bits:entry_bits] ==
                           s.restore_pc)
        # Restore lands with the first possible I-cache reply after redirect.
        # Bypass the RAM result to prediction and the stack update that cycle.
        s.active_stack.v = s.stack
        s.active_count.v = s.count
        if s.recovery_hit:
          s.active_stack.v = s.checkpoint_ram.read_data[0:stack_bits]
          s.active_count.v = s.checkpoint_ram.read_data[stack_bits:shadow_bits]

      @s.tick_rtl
      def track():
        if s.reset or s.clear_call:
          s.stack.n = 0
          s.count.n = 0
          s.resolved_stack.n = 0
          s.resolved_count.n = 0
          s.restore_pending.n = 0
          s.restore_valid.n = 0
        else:
          s.resolved_stack.n = s.resolved.next_stack
          s.resolved_count.n = s.resolved.next_count
          s.restore_pending.n = s.branch_redirect and not s.commit_redirect
          if s.branch_redirect:
            s.restore_valid.n = s.snapshot_valid[s.restore]
            s.restore_pc.n = s.write_key[2:address_bits]

          if s.branch_redirect or s.commit_redirect:
            s.stack.n = s.resolved.next_stack
            s.count.n = s.resolved.next_count
          elif s.read_accept:
            s.stack.n = s.spec.next_stack
            s.count.n = s.spec.next_count
          elif s.restore_pending:
            s.stack.n = s.active_stack
            s.count.n = s.active_count


class BranchPredictor(Model):

  def __init__(s, interface, target_bits, direction_bits, history_bits,
               ras_depth, snapshot_bits, capture_bits=0, address_bits=23):
    UseInterface(s, interface)
    target_hi = 2 + target_bits
    target_end = target_hi + target_bits
    entries = 1 << target_bits
    s.conditional = InPort(1)
    s.read_inst = InPort(ILEN)
    s.read_accept = InPort(1)
    s.write_push = InPort(1)
    s.write_pop = InPort(1)
    s.branch_redirect = InPort(1)
    s.commit_redirect = InPort(1)
    s.target_lookup = Wire(target_bits)
    s.target_update = Wire(target_bits)
    s.key_supported = Wire(1)
    s.target_supported = Wire(1)
    s.install = Wire(1)
    s.invalidate = Wire(1)
    s.target_hit = Wire(1)
    s.predict_taken = Wire(1)
    s.target_word = Wire(address_bits - 2)
    s.tags = [Wire(address_bits - target_bits - 2) for _ in range(entries)]
    s.targets = [Wire(address_bits - 2) for _ in range(entries)]
    s.valid = [Wire(1) for _ in range(entries)]

    @s.combinational
    def lookup_target():
      s.target_lookup.v = s.read_key[2:target_hi] ^ s.read_key[
          target_hi:target_end]
      s.target_update.v = s.write_key[2:target_hi] ^ s.write_key[
          target_hi:target_end]
      s.target_word.v = s.targets[s.target_lookup]
      s.key_supported.v = ((s.write_key >> address_bits) == 0 and
                           s.write_key[0:2] == 0)
      s.target_supported.v = ((s.write_value >> address_bits) == 0 and
                              s.write_value[0:2] == 0)
      s.install.v = (s.write_call and s.key_supported and s.target_supported and
                     not s.write_remove and not s.reset and not s.clear_call)
      s.target_hit.v = (s.valid[s.target_lookup] and
                        s.tags[s.target_lookup] ==
                        s.read_key[target_hi:address_bits] and
                        (s.read_key >> address_bits) == 0 and s.read_key[0:2] == 0)

    @s.tick_rtl
    def targets():
      if s.reset or s.clear_call:
        for i in range(entries):
          s.valid[i].n = 0
      elif s.install or s.invalidate:
        s.valid[s.target_update].n = s.install
      if s.install:
        s.tags[s.target_update].n = s.write_key[target_hi:address_bits]
        s.targets[s.target_update].n = s.write_value[2:address_bits]

    if direction_bits:
      direction_hi = 2 + direction_bits
      direction_end = direction_hi + direction_bits
      directions = 1 << direction_bits
      s.direction_pc = Wire(direction_bits)
      s.train_pc = Wire(direction_bits)
      s.direction_lookup = Wire(direction_bits)
      s.train_index = Wire(direction_bits)
      s.clear_index = Wire(direction_bits)
      s.clearing = Wire(1)
      s.train = Wire(1)
      s.prior = Wire(2)
      s.counters = [Wire(2) for _ in range(directions)]
      s.is_conditional = [Wire(1) for _ in range(entries)]

      @s.combinational
      def direction_key():
        s.direction_pc.v = s.read_key[2:direction_hi] ^ s.read_key[
            direction_hi:direction_end]
        s.train_pc.v = s.write_key[2:direction_hi] ^ s.write_key[
            direction_hi:direction_end]
        s.train.v = s.write_call and s.conditional and s.key_supported
        s.prior.v = s.counters[s.train_index]
        s.predict_taken.v = not s.is_conditional[s.target_lookup] or (
            not s.clearing and (s.counters[s.direction_lookup] >> 1) != 0)
        s.invalidate.v = (s.write_call and s.key_supported and
                          not s.write_remove and not s.target_supported and
                          s.tags[s.target_update] ==
                          s.write_key[target_hi:address_bits])

      @s.tick_rtl
      def counters():
        if s.install:
          s.is_conditional[s.target_update].n = s.conditional
        if s.reset or s.clear_call:
          s.clear_index.n = 0
          s.clearing.n = 1
        elif s.clearing:
          s.counters[s.clear_index].n = 1
          s.clear_index.n = s.clear_index + 1
          if s.clear_index == directions - 1:
            s.clearing.n = 0
        elif s.train:
          if s.write_remove and s.prior != 0:
            s.counters[s.train_index].n = s.prior - 1
          elif not s.write_remove and s.prior != 3:
            s.counters[s.train_index].n = s.prior + 1

      if history_bits:
        capture_width = capture_bits or direction_bits
        captures = 1 << capture_width
        s.capture_read = Wire(capture_width)
        s.capture_write = Wire(capture_width)
        s.history = Wire(history_bits)
        s.taken = Wire(1)
        s.captured_index = [Wire(direction_bits) for _ in range(captures)]
        s.captured_pc = [Wire(address_bits - 2) for _ in range(captures)]
        s.captured_valid = [Wire(1) for _ in range(captures)]

        @s.combinational
        def gshare():
          s.direction_lookup.v = s.direction_pc ^ zext(s.history, direction_bits)
          s.taken.v = not s.write_remove
          s.capture_read.v = s.direction_pc[0:capture_width]
          s.capture_write.v = s.train_pc[0:capture_width]
          if (s.captured_valid[s.capture_write] and
              s.captured_pc[s.capture_write] == s.write_key[2:address_bits]):
            s.train_index.v = s.captured_index[s.capture_write]
          else:
            s.train_index.v = s.train_pc ^ zext(s.history, direction_bits)

        @s.tick_rtl
        def history():
          if s.reset or s.clear_call:
            s.history.n = 0
            for i in range(captures):
              s.captured_valid[i].n = 0
          else:
            if s.read_accept and s.read_inst[0:7] == 0x63:
              s.captured_index[s.capture_read].n = s.direction_lookup
              s.captured_pc[s.capture_read].n = s.read_key[2:address_bits]
              s.captured_valid[s.capture_read].n = 1
            if s.train:
              s.history.n = (s.history << 1) | zext(s.taken, history_bits)
      else:
        s.connect(s.direction_lookup, s.direction_pc)
        s.connect(s.train_index, s.train_pc)
    else:
      s.connect(s.predict_taken, 1)

      @s.combinational
      def remove_target():
        s.invalidate.v = (s.write_call and s.key_supported and
                          (s.write_remove or not s.target_supported) and
                          s.tags[s.target_update] ==
                          s.write_key[target_hi:address_bits])

    if ras_depth:
      s.ras = ReturnAddressStack(ras_depth, address_bits, snapshot_bits)
      for name in ('read_key', 'read_inst', 'read_accept', 'write_key',
                   'write_call', 'write_push', 'write_pop', 'branch_redirect',
                   'commit_redirect', 'clear_call'):
        s.connect(getattr(s.ras, name), getattr(s, name))

      @s.combinational
      def predict():
        s.read_valid.v = s.ras.valid or (s.target_hit and s.predict_taken)
        if s.ras.valid:
          s.read_value.v = s.ras.target
        else:
          s.read_value.v = zext(s.target_word, XLEN) << 2
    else:

      @s.combinational
      def predict():
        s.read_valid.v = s.target_hit and s.predict_taken
        s.read_value.v = zext(s.target_word, XLEN) << 2
