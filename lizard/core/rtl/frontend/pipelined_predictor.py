from pymtl import *
from lizard.config.general import (
    ILEN, XLEN, LATE_DIRECTION_PREDICTOR, PERCEPTRON_INDEX_BITS,
    PERCEPTRON_WEIGHT_BITS, PERCEPTRON_HISTORIES, PERCEPTRON_THRESHOLD,
    PERCEPTRON_CLEAR_BITS, PERCEPTRON_LOOKAHEAD)
from lizard.core.rtl.frontend.branch_predictor import ReturnAddressStack
from lizard.core.rtl.frontend.hashed_perceptron import HashedPerceptronPredictor
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


class PredictorRAM(Model):
  """One synchronous read port, one write port, and explicit collision bypass."""

  def __init__(s, index_bits, data_bits):
    s.read_addr = InPort(index_bits)
    s.read_data = OutPort(data_bits)
    s.write_call = InPort(1)
    s.write_addr = InPort(index_bits)
    s.write_data = InPort(data_bits)
    s.bypass = Wire(1)
    s.bypass_data = Wire(data_bits)
    s.ram = SynchronousRAM(SynchronousRAMInterface(
        Bits(data_bits), 1 << index_bits, 1, 1))
    s.connect(s.ram.read_next_addr[0], s.read_addr)
    s.connect(s.ram.write_call[0], s.write_call)
    s.connect(s.ram.write_addr[0], s.write_addr)
    s.connect(s.ram.write_data[0], s.write_data)

    @s.tick_rtl
    def capture_collision():
      s.bypass.n = s.write_call and s.write_addr == s.read_addr
      s.bypass_data.n = s.write_data

    @s.combinational
    def reply():
      s.read_data.v = s.bypass_data if s.bypass else s.ram.read_data[0]


class LateDirectionPredictor(Model):

  def __init__(s, index_bits, history_bits, capture_bits, address_bits):
    word_bits = address_bits - 2
    key_hi = 2 + index_bits
    key_end = key_hi + index_bits
    s.read_pc = InPort(XLEN)
    s.read_accept = InPort(1)
    s.read_conditional = InPort(1)
    s.train_pc = InPort(XLEN)
    s.train = InPort(1)
    s.train_taken = InPort(1)
    s.clear = InPort(1)
    s.valid = OutPort(1)
    s.taken = OutPort(1)

    # Two copies each have a prediction or training read port and a write port.
    # The synchronous training read feeds the saturating update on the next edge.
    s.predict_ram = PredictorRAM(index_bits, 2)
    s.train_ram = PredictorRAM(index_bits, 2)
    s.connect(s.predict_ram.write_call, s.train_ram.write_call)
    s.connect(s.predict_ram.write_addr, s.train_ram.write_addr)
    s.connect(s.predict_ram.write_data, s.train_ram.write_data)
    s.history = Wire(history_bits)
    s.read_hash = Wire(index_bits)
    s.train_hash = Wire(index_bits)
    s.read_index = Wire(index_bits)
    s.train_index = Wire(index_bits)
    s.capture_index = Wire(capture_bits)
    s.restore_index = Wire(capture_bits)
    s.saved_index = [Wire(index_bits) for _ in range(1 << capture_bits)]
    s.saved_pc = [Wire(word_bits) for _ in range(1 << capture_bits)]
    s.saved_valid = [Wire(1) for _ in range(1 << capture_bits)]
    s.clearing = Wire(1)
    s.clear_index = Wire(index_bits)
    s.update_valid = Wire(1)
    s.update_index = Wire(index_bits)
    s.update_taken = Wire(1)
    s.old_counter = Wire(2)

    s.connect(s.predict_ram.read_addr, s.read_index)
    s.connect(s.train_ram.read_addr, s.train_index)
    s.connect(s.old_counter, s.train_ram.read_data)

    @s.combinational
    def address():
      s.read_hash.v = s.read_pc[2:key_hi] ^ s.read_pc[key_hi:key_end]
      s.train_hash.v = s.train_pc[2:key_hi] ^ s.train_pc[key_hi:key_end]
      s.read_index.v = s.read_hash ^ zext(s.history, index_bits)
      s.capture_index.v = s.read_hash[0:capture_bits]
      s.restore_index.v = s.train_hash[0:capture_bits]
      if (s.saved_valid[s.restore_index] and
          s.saved_pc[s.restore_index] == s.train_pc[2:address_bits]):
        s.train_index.v = s.saved_index[s.restore_index]
      else:
        s.train_index.v = s.train_hash ^ zext(s.history, index_bits)
      s.taken.v = (s.predict_ram.read_data >> 1) != 0

    @s.combinational
    def write_counter():
      s.predict_ram.write_call.v = (s.clearing or s.update_valid) and (
          not s.reset and not s.clear)
      if s.clearing:
        s.predict_ram.write_addr.v = s.clear_index
        s.predict_ram.write_data.v = 1
      else:
        s.predict_ram.write_addr.v = s.update_index
        s.predict_ram.write_data.v = s.old_counter
        if s.update_taken and s.old_counter != 3:
          s.predict_ram.write_data.v = s.old_counter + 1
        elif not s.update_taken and s.old_counter != 0:
          s.predict_ram.write_data.v = s.old_counter - 1

    @s.tick_rtl
    def track():
      if s.reset or s.clear:
        s.history.n = 0
        s.clearing.n = 1
        s.clear_index.n = 0
        s.update_valid.n = 0
        s.valid.n = 0
        for entry in range(1 << capture_bits):
          s.saved_valid[entry].n = 0
      else:
        s.valid.n = s.read_accept and s.read_conditional and not s.clearing
        s.update_valid.n = s.train and not s.clearing
        s.update_index.n = s.train_index
        s.update_taken.n = s.train_taken
        if s.clearing:
          s.clear_index.n = s.clear_index + 1
          if s.clear_index == (1 << index_bits) - 1:
            s.clearing.n = 0
        if s.read_accept and s.read_conditional:
          s.saved_valid[s.capture_index].n = 1
          s.saved_pc[s.capture_index].n = s.read_pc[2:address_bits]
          s.saved_index[s.capture_index].n = s.read_index
        if s.train:
          s.history.n = (s.history << 1) | zext(s.train_taken, history_bits)


class LateJumpTargetBuffer(Model):
  """Synchronous target table for direct and indirect jumps."""

  def __init__(s, index_bits, address_bits):
    word_bits = address_bits - 2
    key_hi = 2 + index_bits
    key_end = key_hi + index_bits
    tag_bits = address_bits - key_hi
    target_hi = word_bits + 1
    entry_bits = tag_bits + target_hi
    s.read_pc = InPort(XLEN)
    s.read_accept = InPort(1)
    s.write_pc = InPort(XLEN)
    s.write_target = InPort(XLEN)
    s.write_call = InPort(1)
    s.clear = InPort(1)
    s.valid = OutPort(1)
    s.target = OutPort(XLEN)
    s.ram = PredictorRAM(index_bits, entry_bits)
    s.clearing = Wire(1)
    s.clear_index = Wire(index_bits)
    s.request_valid = Wire(1)
    s.request_tag = Wire(tag_bits)
    s.update_index = Wire(index_bits)
    s.word = Wire(entry_bits)
    s.connect(s.word, s.ram.read_data)

    @s.combinational
    def ports():
      s.ram.read_addr.v = s.read_pc[2:key_hi] ^ s.read_pc[key_hi:key_end]
      s.update_index.v = s.write_pc[2:key_hi] ^ s.write_pc[key_hi:key_end]
      s.ram.write_call.v = (s.clearing or s.write_call) and (
          not s.reset and not s.clear)
      if s.clearing:
        s.ram.write_addr.v = s.clear_index
        s.ram.write_data.v = 0
      else:
        s.ram.write_addr.v = s.update_index
        s.ram.write_data.v = concat(s.write_pc[key_hi:address_bits],
                                   s.write_target[2:address_bits], Bits(1, 1))
      s.valid.v = (s.request_valid and s.word[0] and
                   s.word[target_hi:entry_bits] == s.request_tag)
      s.target.v = zext(s.word[1:target_hi], XLEN) << 2

    @s.tick_rtl
    def track():
      if s.reset or s.clear:
        s.clearing.n = 1
        s.clear_index.n = 0
        s.request_valid.n = 0
      else:
        s.request_valid.n = (s.read_accept and not s.clearing and
                             (s.read_pc >> address_bits) == 0 and
                             s.read_pc[0:2] == 0)
        s.request_tag.n = s.read_pc[key_hi:address_bits]
        if s.clearing:
          s.clear_index.n = s.clear_index + 1
          if s.clear_index == (1 << index_bits) - 1:
            s.clearing.n = 0


class PipelinedBranchPredictor(Model):

  def __init__(s, interface, target_bits, direction_bits, history_bits,
               ras_depth, snapshot_bits, capture_bits, late_target_bits,
               raw_index=False, address_bits=23, indirect_targets_only=False,
               ras_bram=False, fast_btb_bram=False):
    UseInterface(s, interface)
    key_hi = 2 + target_bits
    key_end = key_hi + target_bits
    tag_bits = address_bits - key_hi
    word_bits = address_bits - 2
    entries = 1 << target_bits
    s.conditional = InPort(1)
    s.read_inst = InPort(ILEN)
    s.read_accept = InPort(1)
    s.write_push = InPort(1)
    s.write_pop = InPort(1)
    s.branch_redirect = InPort(1)
    s.commit_redirect = InPort(1)
    s.late_direction_valid = OutPort(1)
    s.late_taken = OutPort(1)
    s.late_target_valid = OutPort(1)
    s.late_target = OutPort(XLEN)
    s.late_ras_used = OutPort(1)
    s.target_lookup = Wire(target_bits)
    s.target_update = Wire(target_bits)
    s.tags = [Wire(tag_bits) for _ in range(entries)]
    s.valid = [Wire(1) for _ in range(entries)]
    s.counters = [Wire(2) for _ in range(entries)]
    s.kind = [Wire(1) for _ in range(entries)]
    s.update_match = Wire(1)
    s.key_supported = Wire(1)
    s.target_supported = Wire(1)
    s.target_hit = Wire(1)
    s.target_word = Wire(word_bits)
    s.early_taken = Wire(1)
    s.read_conditional = Wire(1)

    if fast_btb_bram:
      s.fast_btb_pc = InPort(XLEN)
      s.request_index = Wire(target_bits)
      target_entry_bits = word_bits + tag_bits + 1
      s.fast_target_ram = PredictorRAM(target_bits, target_entry_bits)
      s.fast_counter_ram = PredictorRAM(target_bits, 2)

      if raw_index:
        @s.combinational
        def target_index():
          s.request_index.v = s.fast_btb_pc[2:key_hi]
          s.target_update.v = s.write_key[2:key_hi]
      else:
        @s.combinational
        def target_index():
          s.request_index.v = s.fast_btb_pc[2:key_hi] ^ s.fast_btb_pc[key_hi:key_end]
          s.target_update.v = s.write_key[2:key_hi] ^ s.write_key[key_hi:key_end]
      s.connect(s.fast_target_ram.read_addr, s.request_index)
      s.connect(s.fast_counter_ram.read_addr, s.request_index)
      s.connect(s.fast_target_ram.write_addr, s.target_update)
      s.connect(s.fast_counter_ram.write_addr, s.target_update)

      @s.combinational
      def lookup():
        word = s.fast_target_ram.read_data
        s.target_hit.v = (s.valid[s.target_lookup] and
                          word[word_bits:word_bits + tag_bits] == s.read_key[key_hi:address_bits] and
                          (s.read_key >> address_bits) == 0 and s.read_key[0:2] == 0)
        s.target_word.v = word[0:word_bits]
        s.early_taken.v = not word[target_entry_bits - 1] or s.fast_counter_ram.read_data[1]
        s.read_conditional.v = s.read_inst[0:7] == 0x63

      @s.combinational
      def train_ports():
        # The backend can inspect its own entry while the BRAM serves fetch.
        s.key_supported.v = (s.write_key >> address_bits) == 0 and s.write_key[0:2] == 0
        s.target_supported.v = (s.write_value >> address_bits) == 0 and s.write_value[0:2] == 0
        s.update_match.v = (s.valid[s.target_update] and
                            s.tags[s.target_update] == s.write_key[key_hi:address_bits])
        train = s.write_call and s.key_supported and not s.reset and not s.clear_call
        old_counter = s.counters[s.target_update]
        install = train and not s.write_remove and s.target_supported
        decrement = (train and s.write_remove and s.conditional and
                     s.update_match and old_counter != 0)
        s.fast_target_ram.write_call.v = install
        s.fast_target_ram.write_data.v = concat(s.conditional,
                                                s.write_key[key_hi:address_bits],
                                                s.write_value[2:address_bits])
        s.fast_counter_ram.write_call.v = install or decrement
        if install:
          if not s.update_match or s.kind[s.target_update] != s.conditional:
            s.fast_counter_ram.write_data.v = 2
          elif old_counter == 3:
            s.fast_counter_ram.write_data.v = 3
          else:
            s.fast_counter_ram.write_data.v = old_counter + 1
        else:
          s.fast_counter_ram.write_data.v = old_counter - 1

      @s.tick_rtl
      def train_early():
        s.target_lookup.n = s.request_index
        if s.reset or s.clear_call:
          for entry in range(entries):
            s.valid[entry].n = 0
        elif s.fast_target_ram.write_call:
          s.valid[s.target_update].n = 1
          s.tags[s.target_update].n = s.write_key[key_hi:address_bits]
          s.kind[s.target_update].n = s.conditional
        elif s.write_call and s.key_supported and not s.write_remove and s.update_match:
          s.valid[s.target_update].n = 0
        if s.fast_counter_ram.write_call:
          s.counters[s.target_update].n = s.fast_counter_ram.write_data
    else:
      s.targets = [Wire(word_bits) for _ in range(entries)]
      if raw_index:
        @s.combinational
        def target_index():
          s.target_lookup.v = s.read_key[2:key_hi]
          s.target_update.v = s.write_key[2:key_hi]
      else:
        @s.combinational
        def target_index():
          s.target_lookup.v = s.read_key[2:key_hi] ^ s.read_key[key_hi:key_end]
          s.target_update.v = s.write_key[2:key_hi] ^ s.write_key[key_hi:key_end]

      @s.combinational
      def lookup():
        s.key_supported.v = (s.write_key >> address_bits) == 0 and s.write_key[0:2] == 0
        s.target_supported.v = (s.write_value >> address_bits) == 0 and s.write_value[0:2] == 0
        s.update_match.v = (s.valid[s.target_update] and
                            s.tags[s.target_update] == s.write_key[key_hi:address_bits])
        s.target_hit.v = (s.valid[s.target_lookup] and
                          s.tags[s.target_lookup] == s.read_key[key_hi:address_bits] and
                          (s.read_key >> address_bits) == 0 and s.read_key[0:2] == 0)
        s.target_word.v = s.targets[s.target_lookup]
        s.early_taken.v = not s.kind[s.target_lookup] or (s.counters[s.target_lookup] >> 1) != 0
        s.read_conditional.v = s.read_inst[0:7] == 0x63

      @s.tick_rtl
      def train_early():
        if s.reset or s.clear_call:
          for entry in range(entries):
            s.valid[entry].n = 0
        elif s.write_call and s.key_supported:
          if not s.write_remove and s.target_supported:
            s.valid[s.target_update].n = 1
            s.tags[s.target_update].n = s.write_key[key_hi:address_bits]
            s.targets[s.target_update].n = s.write_value[2:address_bits]
            s.kind[s.target_update].n = s.conditional
            if not s.update_match or s.kind[s.target_update] != s.conditional:
              s.counters[s.target_update].n = 2
            elif s.counters[s.target_update] != 3:
              s.counters[s.target_update].n = s.counters[s.target_update] + 1
          elif not s.write_remove and s.update_match:
            s.valid[s.target_update].n = 0
          elif s.conditional and s.update_match and s.counters[s.target_update] != 0:
            s.counters[s.target_update].n = s.counters[s.target_update] - 1

    s.ras = ReturnAddressStack(ras_depth, address_bits, snapshot_bits,
                               PredictorRAM if ras_bram else None)
    for name in ('read_key', 'read_inst', 'read_accept', 'write_key',
                 'write_call', 'write_push', 'write_pop', 'branch_redirect',
                 'commit_redirect', 'clear_call'):
      s.connect(getattr(s.ras, name), getattr(s, name))

    s.late_jump_valid = Wire(1)
    s.late_jump_target = Wire(XLEN)

    @s.combinational
    def predict():
      s.read_valid.v = s.ras.valid or (s.target_hit and s.early_taken)
      if s.ras.valid:
        s.read_value.v = s.ras.target
      else:
        s.read_value.v = zext(s.target_word, XLEN) << 2

    @s.tick_rtl
    def remember_ras_choice():
      s.late_ras_used.n = s.read_accept and s.ras.valid

    s.connect(s.late_target_valid, s.late_jump_valid)
    s.connect(s.late_target, s.late_jump_target)

    if direction_bits:
      if LATE_DIRECTION_PREDICTOR == 'hashed-perceptron':
        s.direction = HashedPerceptronPredictor(
            PredictorRAM, PERCEPTRON_INDEX_BITS, PERCEPTRON_WEIGHT_BITS,
            PERCEPTRON_HISTORIES, PERCEPTRON_THRESHOLD, capture_bits,
            address_bits, PERCEPTRON_CLEAR_BITS, PERCEPTRON_LOOKAHEAD)
        if PERCEPTRON_LOOKAHEAD != 'off':
          s.connect(s.direction.lookahead_pc, s.fast_btb_pc)
        if PERCEPTRON_LOOKAHEAD == 'response':
          s.early_direction_valid = OutPort(1)
          s.early_taken_direction = OutPort(1)
          s.connect(s.early_direction_valid, s.direction.response_valid)
          s.connect(s.early_taken_direction, s.direction.taken)
      else:
        assert LATE_DIRECTION_PREDICTOR == 'gshare'
        s.direction = LateDirectionPredictor(direction_bits, history_bits,
                                             capture_bits, address_bits)
      s.connect(s.direction.read_pc, s.read_key)
      s.connect(s.direction.read_accept, s.read_accept)
      s.connect(s.direction.read_conditional, s.read_conditional)
      s.connect(s.direction.train_pc, s.write_key)
      s.connect(s.direction.clear, s.clear_call)
      s.connect(s.late_direction_valid, s.direction.valid)
      s.connect(s.late_taken, s.direction.taken)

      @s.combinational
      def train_direction():
        s.direction.train.v = s.write_call and s.conditional and s.key_supported
        s.direction.train_taken.v = not s.write_remove
    else:
      s.connect(s.late_direction_valid, 0)
      s.connect(s.late_taken, 0)

    if late_target_bits:
      s.jump_targets = LateJumpTargetBuffer(late_target_bits, address_bits)
      s.connect(s.jump_targets.read_pc, s.read_key)
      s.connect(s.jump_targets.write_pc, s.write_key)
      s.connect(s.jump_targets.write_target, s.write_value)
      s.connect(s.jump_targets.clear, s.clear_call)
      s.connect(s.late_jump_valid, s.jump_targets.valid)
      s.connect(s.late_jump_target, s.jump_targets.target)

      if indirect_targets_only:
        s.write_indirect = InPort(1)

        @s.combinational
        def indirect_targets():
          s.jump_targets.read_accept.v = (s.read_accept and s.read_inst[0:7] == 0x67 and
                                          s.read_inst[12:15] == 0)
          s.jump_targets.write_call.v = (s.write_call and s.write_indirect and
                                         not s.write_remove and s.key_supported and
                                         s.target_supported)
      else:
        s.connect(s.jump_targets.read_accept, s.read_accept)

        @s.combinational
        def train_jump_target():
          s.jump_targets.write_call.v = (s.write_call and not s.conditional and
                                         not s.write_remove and s.key_supported and
                                         s.target_supported)
    elif indirect_targets_only:
      s.write_indirect = InPort(1)
      s.connect(s.late_jump_valid, 0)
      s.connect(s.late_jump_target, 0)
    else:
      s.connect(s.late_jump_valid, 0)
      s.connect(s.late_jump_target, 0)
