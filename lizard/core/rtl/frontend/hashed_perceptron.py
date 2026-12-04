from pymtl import *

from lizard.bitutil import clog2
from lizard.config.general import XLEN


class PerceptronWeightBank(Model):
  def __init__(s, Ram, index_bits, weight_bits, history_bits, length, bank):
    max_weight = (1 << (weight_bits - 1)) - 1
    min_weight = 1 << (weight_bits - 1)
    initial_weight = (1 << weight_bits) - 1 if bank == 0 else 0
    s.read_pc = InPort(XLEN)
    s.train_pc = InPort(XLEN)
    s.read_history = InPort(history_bits)
    s.train_history = InPort(history_bits)
    s.initializing = InPort(1)
    s.initial_index = InPort(index_bits)
    s.write = InPort(1)
    s.update_taken = InPort(1)
    s.prediction = OutPort(weight_bits)
    s.training = OutPort(weight_bits)

    s.predict_ram = Ram(index_bits, weight_bits)
    s.train_ram = Ram(index_bits, weight_bits)
    s.write_address = Wire(index_bits)
    s.write_data = Wire(weight_bits)
    for table in (s.predict_ram, s.train_ram):
      s.connect(table.write_call, s.write)
      s.connect(table.write_addr, s.write_address)
      s.connect(table.write_data, s.write_data)
    s.connect(s.prediction, s.predict_ram.read_data)
    s.connect(s.training, s.train_ram.read_data)

    s.read_index = Wire(index_bits)
    s.train_index = Wire(index_bits)
    s.update_index = Wire(index_bits)
    s.connect(s.predict_ram.read_addr, s.read_index)
    s.connect(s.train_ram.read_addr, s.train_index)
    for column in range(index_bits):
      first = (column - bank) % index_bits
      terms = len(range(first, length, index_bits))

      @s.combinational
      def fold_column(column=column, first=first, terms=terms):
        read_bit = Bits(1, 0)
        train_bit = Bits(1, 0)
        read_bit = s.read_pc[2 + column] ^ s.read_pc[2 + index_bits + column]
        train_bit = s.train_pc[2 + column] ^ s.train_pc[2 + index_bits + column]
        for i in range(terms):
          read_bit = read_bit ^ s.read_history[first + i * index_bits]
          train_bit = train_bit ^ s.train_history[first + i * index_bits]
        s.read_index[column].v = read_bit
        s.train_index[column].v = train_bit

    @s.tick_rtl
    def remember_training_index():
      s.update_index.n = s.train_index

    @s.combinational
    def write_weight():
      old = Bits(weight_bits, 0)
      old = s.train_ram.read_data
      if s.initializing:
        s.write_address.v = s.initial_index
        s.write_data.v = initial_weight
      else:
        s.write_address.v = s.update_index
        s.write_data.v = old
        if s.update_taken and old != max_weight:
          s.write_data.v = old + 1
        elif not s.update_taken and old != min_weight:
          s.write_data.v = old - 1


class HashedPerceptronPredictor(Model):
  """One synchronous prediction read and one training read per history bank."""

  def __init__(s, Ram, index_bits, weight_bits, histories, threshold,
               capture_bits, address_bits, clear_bits, lookahead='off'):
    history_bits = max(histories)
    bank_count = len(histories)
    word_bits = address_bits - 2
    score_bits = weight_bits + clog2(bank_count) + 1
    capture_hi = clear_bits + 2
    assert 0 < capture_bits <= clear_bits and index_bits <= clear_bits
    assert history_bits > 1 and 1 < weight_bits and bank_count > 1
    assert 0 <= threshold < (1 << (score_bits - 1))
    negative_threshold = (1 << score_bits) - threshold if threshold else 0
    capture_count = 1 << capture_bits

    s.read_pc = InPort(XLEN)
    s.read_accept = InPort(1)
    s.read_conditional = InPort(1)
    s.train_pc = InPort(XLEN)
    s.train = InPort(1)
    s.train_taken = InPort(1)
    s.clear = InPort(1)
    s.valid = OutPort(1)
    s.taken = OutPort(1)

    s.history = Wire(history_bits)
    if lookahead != 'off':
      s.lookahead_pc = InPort(XLEN)
      s.lookahead_history = Wire(history_bits)

      @s.combinational
      def advance_history():
        # Use the history that will be current after the request edge.
        if s.reset or s.clear:
          s.lookahead_history.v = 0
        elif s.train:
          s.lookahead_history.v = (s.history << 1) | zext(s.train_taken, history_bits)
        else:
          s.lookahead_history.v = s.history
    s.train_history = Wire(history_bits)
    s.capture_index = Wire(capture_bits)
    s.restore_index = Wire(capture_bits)
    s.saved_valid = [Wire(1) for _ in range(capture_count)]
    s.saved_pc = [Wire(word_bits) for _ in range(capture_count)]
    s.saved_history = [Wire(history_bits) for _ in range(capture_count)]
    s.clearing = Wire(1)
    s.clear_cycle = Wire(clear_bits)
    s.update_valid = Wire(1)
    s.update_taken = Wire(1)
    s.update_weights = Wire(1)

    s.write_bank = Wire(1)
    s.banks = [PerceptronWeightBank(Ram, index_bits, weight_bits, history_bits,
                                   length, bank) for bank, length in enumerate(histories)]
    s.predict_weight = [Wire(weight_bits) for _ in histories]
    s.train_weight = [Wire(weight_bits) for _ in histories]
    leaf_count = 1 << clog2(bank_count)
    s.predict_sum = [Wire(score_bits) for _ in range(2 * leaf_count)]
    s.train_sum = [Wire(score_bits) for _ in range(2 * leaf_count)]

    @s.combinational
    def history_lookup():
      s.capture_index.v = (s.read_pc[2:2 + capture_bits] ^
                           s.read_pc[capture_hi:capture_hi + capture_bits])
      s.restore_index.v = (s.train_pc[2:2 + capture_bits] ^
                           s.train_pc[capture_hi:capture_hi + capture_bits])
      if (s.saved_valid[s.restore_index] and
          s.saved_pc[s.restore_index] == s.train_pc[2:address_bits]):
        s.train_history.v = s.saved_history[s.restore_index]
      else:
        s.train_history.v = s.history

    for bank, table in enumerate(s.banks):
      s.connect(table.train_pc, s.train_pc)
      if lookahead != 'off':
        s.connect(table.read_pc, s.lookahead_pc)
        s.connect(table.read_history, s.lookahead_history)
      else:
        s.connect(table.read_pc, s.read_pc)
        s.connect(table.read_history, s.history)
      s.connect(table.train_history, s.train_history)
      s.connect(table.initializing, s.clearing)
      s.connect(table.initial_index, s.clear_cycle[0:index_bits])
      s.connect(table.write, s.write_bank)
      s.connect(table.update_taken, s.update_taken)
      s.connect(s.predict_weight[bank], table.prediction)
      s.connect(s.train_weight[bank], table.training)

      @s.combinational
      def extend_weight(bank=bank, leaf=leaf_count + bank):
        s.predict_sum[leaf][0:weight_bits].v = s.predict_weight[bank]
        s.train_sum[leaf][0:weight_bits].v = s.train_weight[bank]
        for column in range(weight_bits, score_bits):
          s.predict_sum[leaf][column].v = s.predict_weight[bank][weight_bits - 1]
          s.train_sum[leaf][column].v = s.train_weight[bank][weight_bits - 1]

    for leaf in [0] + list(range(leaf_count + bank_count, 2 * leaf_count)):
      @s.combinational
      def pad_sum(leaf=leaf):
        s.predict_sum[leaf].v = 0
        s.train_sum[leaf].v = 0

    for node in range(1, leaf_count):

      @s.combinational
      def add_weights(node=node, left=2 * node, right=2 * node + 1):
        s.predict_sum[node].v = s.predict_sum[left] + s.predict_sum[right]
        s.train_sum[node].v = s.train_sum[left] + s.train_sum[right]

    if lookahead == 'decode':
      @s.tick_rtl
      def latch_direction():
        if s.read_accept and s.read_conditional:
          s.taken.n = not s.predict_sum[1][score_bits - 1]
    else:
      @s.combinational
      def output_prediction():
        s.taken.v = not s.predict_sum[1][score_bits - 1]
    if lookahead == 'response':
      s.response_valid = OutPort(1)

      @s.combinational
      def response_state():
        s.response_valid.v = not s.clearing and not s.reset and not s.clear

    @s.combinational
    def grade_training():
      negative = Bits(1, 0)
      negative = s.train_sum[1][score_bits - 1]
      low_confidence = Bits(1, 0)
      if negative:
        low_confidence = threshold != 0 and s.train_sum[1] >= negative_threshold
      else:
        low_confidence = s.train_sum[1] <= threshold
      s.update_weights.v = s.update_valid and (
          low_confidence or (not negative) != s.update_taken)

    @s.combinational
    def write_bank():
      s.write_bank.v = (s.clearing or s.update_weights) and not s.reset and not s.clear

    s.decode_correction = Wire(1)
    s.connect(s.decode_correction, int(lookahead != 'response'))

    @s.tick_rtl
    def track_history():
      if s.reset or s.clear:
        s.history.n = 0
        s.clearing.n = 1
        s.clear_cycle.n = 0
        s.update_valid.n = 0
        s.valid.n = 0
        for entry in range(capture_count):
          s.saved_valid[entry].n = 0
      else:
        s.valid.n = s.decode_correction and s.read_accept and s.read_conditional and not s.clearing
        s.update_valid.n = s.train and not s.clearing
        if s.clearing:
          s.clear_cycle.n = s.clear_cycle + 1
          if s.clear_cycle == (1 << clear_bits) - 1:
            s.clearing.n = 0
        if s.read_accept and s.read_conditional:
          s.saved_valid[s.capture_index].n = 1
          s.saved_pc[s.capture_index].n = s.read_pc[2:address_bits]
          s.saved_history[s.capture_index].n = s.history
        if s.train:
          s.history.n = (s.history << 1) | zext(s.train_taken, history_bits)
          s.update_taken.n = s.train_taken
