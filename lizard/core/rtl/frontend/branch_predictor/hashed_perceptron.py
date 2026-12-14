"""Hashed perceptron direction prediction for the scalar frontend.

Each bank folds a different length of branch history into a PC hash.
A balanced tree sums signed weights. The sign predicts direction, and
resolution trains the weights for the history observed at prediction.
"""

from pymtl import *

from lizard.bitutil import clog2
from lizard.config.general import ILEN_BYTES, XLEN
from lizard.core.rtl.frontend.branch_predictor.direction_predictor import PipelinedDirectionInterface
from lizard.core.rtl.frontend.branch_predictor.interface import RequestFetchPredictionSpec
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


PC_ALIGNMENT_BITS = clog2(ILEN_BYTES)
BIAS_BANK = 0
BIAS_INITIAL_WEIGHT = -1
UNTRAINED_WEIGHT = 0
SCORE_TREE_ROOT = 1
HISTORY_OUTCOME_BITS = 1


class PerceptronWeightBank(Model):
  """Read one prediction weight and one training weight each cycle.

  Both requests hash their PC and selected history. Each read uses its own
  synchronous SRAM copy so training can overlap prediction. Writes update
  both copies, with same-edge forwarding handled by SynchronousRAM.
  ram_layout controls the physical storage of both copies. All
  arithmetic, including saturation, uses weight_bits.
  """

  def __init__(s, index_bits, weight_bits, history_bits, length, bank,
               ram_layout=None):
    UseInterface(s, Interface([
        MethodSpec('request_prediction', args={'pc': XLEN, 'history': history_bits},
                   rets=None, call=False, rdy=False),
        MethodSpec('request_training', args={'pc': XLEN, 'history': history_bits},
                   rets=None, call=False, rdy=False),
        MethodSpec('read_weights', args=None, rets={'prediction': weight_bits,
                                                   'training': weight_bits},
                   call=False, rdy=False),
        MethodSpec('update_weight', args={'initializing': 1, 'index': index_bits, 'taken': 1},
                   rets=None, call=True, rdy=False),
    ]))
    signed_weight_bit = weight_bits - 1
    maximum = (1 << signed_weight_bit) - 1
    minimum = 1 << signed_weight_bit
    weight_mask = (1 << weight_bits) - 1
    initial_weight = (BIAS_INITIAL_WEIGHT & weight_mask
                      if bank == BIAS_BANK else UNTRAINED_WEIGHT)
    ram = SynchronousRAMInterface(
        weight_bits, 1 << index_bits, 1, 1, write_forwarding=True,
        layout=ram_layout)
    s.predict_ram = SynchronousRAM(ram)
    s.train_ram = SynchronousRAM(ram)
    s.prediction_index = Wire(index_bits)
    s.training_index = Wire(index_bits)
    s.update_index = Register(RegisterInterface(index_bits))
    s.write_address = Wire(index_bits)
    s.write_weight = Wire(weight_bits)
    s.connect(s.predict_ram.set_read_address_addr[0], s.prediction_index)
    s.connect(s.train_ram.set_read_address_addr[0], s.training_index)
    s.connect(s.update_index.write_data, s.training_index)
    s.connect(s.read_weights_prediction, s.predict_ram.read_result_data[0])
    s.connect(s.read_weights_training, s.train_ram.read_result_data[0])
    for table in (s.predict_ram, s.train_ram):
      s.connect(table.write_call[0], s.update_weight_call)
      s.connect(table.write_addr[0], s.write_address)
      s.connect(table.write_data[0], s.write_weight)

    for column in range(index_bits):
      first = (column - bank) % index_bits
      terms = len(range(first, length, index_bits))
      low_pc_bit = PC_ALIGNMENT_BITS + column
      high_pc_bit = low_pc_bit + index_bits

      @s.combinational
      def fold_history(column=column, first=first, terms=terms,
                       low_pc_bit=low_pc_bit, high_pc_bit=high_pc_bit):
        # XOR the two PC slices with this column's rotated history bits.
        predict = Bits(1, 0)
        train = Bits(1, 0)
        predict = s.request_prediction_pc[low_pc_bit] ^ s.request_prediction_pc[high_pc_bit]
        train = s.request_training_pc[low_pc_bit] ^ s.request_training_pc[high_pc_bit]
        for i in range(terms):
          predict = predict ^ s.request_prediction_history[first + i * index_bits]
          train = train ^ s.request_training_history[first + i * index_bits]
        s.prediction_index[column].v = predict
        s.training_index[column].v = train

    @s.combinational
    def update():
      # Initialize the addressed row or step the registered training weight toward the outcome.
      old = s.read_weights_training
      s.write_address.v = s.update_index.read_data
      s.write_weight.v = old
      if s.update_weight_initializing:
        s.write_address.v = s.update_weight_index
        s.write_weight.v = initial_weight
      elif s.update_weight_taken and old != maximum:
        s.write_weight.v = old + 1
      elif not s.update_weight_taken and old != minimum:
        s.write_weight.v = old - 1


class PipelinedHashedPerceptron(Model):
  """Sum signed weights from PC and folded-history hashes.

  A request returns its direction after one synchronous RAM read. Save
  the resolved history seen by fetch so training can look up the same
  weights later. A wrong or low-confidence result updates each bank on
  the cycle after its training read. Invalidation clears the history and
  initializes one row per cycle for 2**clear_bits cycles. During warmup
  fetch can use its fast predictor.

  In lookahead mode, request_fetch_prediction supplies the PC for the
  SRAM read. The later request_prediction call accepts the response and
  registers its score sign for decode. At a stall the caller repeats
  the held PC to keep the read aligned.
  """

  def __init__(s, index_bits, weight_bits, histories, threshold, capture_bits,
               address_bits, clear_bits, lookahead=False, ram_layout=None):
    """Configure the weight banks, training history, and lookup timing.

    Args:
      index_bits: Log2 of the number of weight entries per bank.
      weight_bits: Width of each signed saturating weight, including its sign bit.
      histories: Number of resolved conditional outcomes folded into each bank's
        index, one length per bank. A length of zero uses the PC alone.
      threshold: Train on every wrong prediction and on correct predictions
        whose absolute score is at most this value.
      capture_bits: Log2 of the number of saved prediction-time histories.
        Training uses the captured history on a matching PC tag.
      address_bits: Number of low byte-address bits covered by the saved PC
        tag, including the two alignment bits that are omitted from storage.
      clear_bits: Width of the initialization counter. The sweep takes
        2**clear_bits cycles. This also sets the spacing between the two
        PC slices XORed to index the saved history table.
      lookahead: If True, start the weight read with the I-cache request and
        register the score sign when fetch accepts the response. If False,
        start the read on acceptance and return the direction the next cycle.
      ram_layout: Optional SynchronousRAMLayout shared by all weight banks.
    """
    interface = PipelinedDirectionInterface()
    if lookahead:
      interface = Interface(interface.methods.values() + [RequestFetchPredictionSpec()])
    UseInterface(s, interface)
    history_bits = max(histories)
    bank_count = len(histories)
    word_bits = address_bits - PC_ALIGNMENT_BITS
    # Leave one extra sign bit above the widest possible sum.
    score_bits = weight_bits + clog2(bank_count) + 1
    capture_low = PC_ALIGNMENT_BITS
    capture_hi = clear_bits + capture_low
    assert 0 < capture_bits <= clear_bits and index_bits <= clear_bits
    assert capture_hi + capture_bits <= XLEN and PC_ALIGNMENT_BITS + 2 * index_bits <= XLEN
    assert history_bits > 1 and weight_bits > 1 and bank_count > 1
    assert 0 <= threshold < (1 << (score_bits - 1))
    negative_threshold = (1 << score_bits) - threshold if threshold else 0
    capture_count = 1 << capture_bits
    saved_bits = word_bits + history_bits
    last_clear_index = (1 << clear_bits) - 1

    s.history = Register(RegisterInterface(history_bits, enable=True), reset_value=0)
    s.saved = AsynchronousRAM(AsynchronousRAMInterface(saved_bits, capture_count, 1, 1))
    s.saved_valid = Register(RegisterInterface(capture_count, enable=True), reset_value=0)
    s.clearing = Register(RegisterInterface(1), reset_value=1)
    s.clear_index = Register(RegisterInterface(clear_bits, enable=True), reset_value=0)
    s.prediction_valid = Register(RegisterInterface(1), reset_value=0)
    s.update_valid = Register(RegisterInterface(1), reset_value=0)
    s.update_taken = Register(RegisterInterface(1), reset_value=0)
    s.capture_index = Wire(capture_bits)
    s.restore_index = Wire(capture_bits)
    s.saved_word = Wire(saved_bits)
    s.training_history = Wire(history_bits)
    s.write_banks = Wire(1)
    s.banks = [PerceptronWeightBank(index_bits, weight_bits, history_bits, length, bank,
                                    ram_layout=ram_layout)
               for bank, length in enumerate(histories)]

    s.connect(s.predict_direction_valid, s.prediction_valid.read_data)
    s.connect(s.saved.read_addr[0], s.restore_index)
    s.connect(s.saved_word, s.saved.read_data[0])
    s.connect(s.saved.write_addr[0], s.capture_index)
    s.connect(s.update_taken.write_data, s.train_taken)

    @s.combinational
    def find_training_history():
      # A tag hit recovers the history seen by fetch. An alias uses the latest
      # resolved history so it cannot train with another branch's snapshot.
      s.capture_index.v = (s.request_prediction_pc[capture_low:capture_low + capture_bits] ^
                           s.request_prediction_pc[capture_hi:capture_hi + capture_bits])
      s.restore_index.v = (s.train_pc[capture_low:capture_low + capture_bits] ^
                           s.train_pc[capture_hi:capture_hi + capture_bits])
      s.training_history.v = s.history.read_data
      if (s.saved_valid.read_data[s.restore_index] and
          s.saved_word[history_bits:saved_bits] == s.train_pc[capture_low:address_bits]):
        s.training_history.v = s.saved_word[0:history_bits]

    @s.combinational
    def advance():
      # Track read validity, shift in each resolved outcome, and sequence the
      # initialization sweep. Invalidation clears the history and snapshot tags.
      accepting = not s.invalidate_all_call and not s.clearing.read_data
      s.prediction_valid.write_data.v = s.request_prediction_call and accepting
      s.update_valid.write_data.v = s.train_call and accepting
      s.history.write_call.v = s.invalidate_all_call or s.train_call
      s.history.write_data.v = (0 if s.invalidate_all_call else
                                (s.history.read_data << HISTORY_OUTCOME_BITS) | zext(s.train_taken, history_bits))
      s.clearing.write_data.v = (s.invalidate_all_call or
                                 (s.clearing.read_data and s.clear_index.read_data != last_clear_index))
      s.clear_index.write_call.v = s.invalidate_all_call or s.clearing.read_data
      s.clear_index.write_data.v = 0 if s.invalidate_all_call else s.clear_index.read_data + 1
      s.saved.write_call[0].v = s.request_prediction_call and not s.reset and not s.invalidate_all_call
      s.saved.write_data[0].v = concat(s.request_prediction_pc[capture_low:address_bits], s.history.read_data)
      s.saved_valid.write_call.v = s.invalidate_all_call or s.saved.write_call[0]
      s.saved_valid.write_data.v = (0 if s.invalidate_all_call else
                                    s.saved_valid.read_data | (Bits(capture_count, 1) << s.capture_index))

    if lookahead:
      s.lookahead_history = Wire(history_bits)
      s.direction = Register(RegisterInterface(1, enable=True))
      s.connect(s.direction.write_call, s.request_prediction_call)
      s.connect(s.predict_direction_taken, s.direction.read_data)

      @s.combinational
      def prepare_parallel_lookup():
        # Hash with the history that will be current after the I-cache request.
        if s.reset or s.invalidate_all_call:
          s.lookahead_history.v = 0
        elif s.train_call:
          s.lookahead_history.v = s.history.write_data
        else:
          s.lookahead_history.v = s.history.read_data

    # Heap layout: the two children of node n are 2*n and 2*n+1.
    leaf_count = 1 << clog2(bank_count)
    s.predict_weight = [Wire(weight_bits) for _ in histories]
    s.train_weight = [Wire(weight_bits) for _ in histories]
    s.predict_sum = [Wire(score_bits) for _ in range(2 * leaf_count)]
    s.train_sum = [Wire(score_bits) for _ in range(2 * leaf_count)]
    for bank, table in enumerate(s.banks):
      if lookahead:
        s.connect(table.request_prediction_pc, s.request_fetch_prediction_pc)
        s.connect(table.request_prediction_history, s.lookahead_history)
      else:
        s.connect(table.request_prediction_pc, s.request_prediction_pc)
        s.connect(table.request_prediction_history, s.history.read_data)
      s.connect(table.request_training_pc, s.train_pc)
      s.connect(table.request_training_history, s.training_history)
      s.connect(table.update_weight_call, s.write_banks)
      s.connect(table.update_weight_initializing, s.clearing.read_data)
      s.connect(table.update_weight_index, s.clear_index.read_data[0:index_bits])
      s.connect(table.update_weight_taken, s.update_taken.read_data)
      s.connect(s.predict_weight[bank], table.read_weights_prediction)
      s.connect(s.train_weight[bank], table.read_weights_training)

      @s.combinational
      def extend_weight(bank=bank, leaf=leaf_count + bank):
        # Interpret every table entry as a signed two's-complement weight.
        s.predict_sum[leaf][0:weight_bits].v = s.predict_weight[bank]
        s.train_sum[leaf][0:weight_bits].v = s.train_weight[bank]
        for column in range(weight_bits, score_bits):
          s.predict_sum[leaf][column].v = s.predict_weight[bank][weight_bits - 1]
          s.train_sum[leaf][column].v = s.train_weight[bank][weight_bits - 1]

    for leaf in [0] + list(range(leaf_count + bank_count, 2 * leaf_count)):

      @s.combinational
      def pad_sum(leaf=leaf):
        # Zero-fill unused leaves and heap index zero.
        s.predict_sum[leaf].v = 0
        s.train_sum[leaf].v = 0

    for node in range(SCORE_TREE_ROOT, leaf_count):

      @s.combinational
      def sum_weights(node=node, left=2 * node, right=2 * node + 1):
        # Reduce both scores in logarithmic depth without serializing the banks.
        s.predict_sum[node].v = s.predict_sum[left] + s.predict_sum[right]
        s.train_sum[node].v = s.train_sum[left] + s.train_sum[right]

    @s.combinational
    def predict_and_train():
      # A nonnegative score predicts taken. Train on a wrong prediction or
      # a score in the signed confidence window, including its endpoints.
      negative = Bits(1, 0)
      negative = s.train_sum[SCORE_TREE_ROOT][score_bits - 1]
      low_confidence = Bits(1, 0)
      if negative:
        low_confidence = threshold != 0 and s.train_sum[SCORE_TREE_ROOT] >= negative_threshold
      else:
        low_confidence = s.train_sum[SCORE_TREE_ROOT] <= threshold
      update = Bits(1, 0)
      update = s.update_valid.read_data and (low_confidence or
                                             (not negative) != s.update_taken.read_data)
      s.write_banks.v = (s.clearing.read_data or update) and not s.reset and not s.invalidate_all_call

    if lookahead:

      @s.combinational
      def register_prediction():
        # Decode consumes the result captured when fetch accepts the response.
        s.direction.write_data.v = not s.predict_sum[SCORE_TREE_ROOT][score_bits - 1]
    else:

      @s.combinational
      def return_prediction():
        s.predict_direction_taken.v = not s.predict_sum[SCORE_TREE_ROOT][score_bits - 1]
