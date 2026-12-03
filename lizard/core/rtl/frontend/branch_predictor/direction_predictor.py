"""Gshare with registered counter lookup and a separate training read."""

from pymtl import *
from lizard.config.general import XLEN
from lizard.core.rtl.frontend.branch_predictor.interface import InvalidateAllSpec
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


def PipelinedDirectionInterface():
  """Launch a conditional lookup, return its registered direction, and train.

  The fetch caller supplies the PC to request_prediction. One cycle later
  predict_direction returns valid and taken. The branch stage supplies a
  resolved PC and outcome through train. Invalidate_all restarts warmup.
  """
  return Interface([
      MethodSpec('request_prediction', args={'pc': XLEN}, rets=None,
                 call=True, rdy=False),
      MethodSpec('predict_direction', args=None, rets={'valid': 1, 'taken': 1},
                 call=False, rdy=False),
      MethodSpec('train', args={'pc': XLEN, 'taken': 1}, rets=None,
                 call=True, rdy=False),
      InvalidateAllSpec(),
  ])


class PipelinedGShare(Model):
  """Predict from a two-bit counter read using PC XOR global history.

  Remember the prediction-time counter index for training when the PC
  tag matches. Otherwise use the resolved history to select a counter.
  Each RAM copy has one read port and receives the same counter writes.
  """

  def __init__(s, index_bits, history_bits, capture_bits, address_bits):
    key_hi = 2 + index_bits
    key_end = key_hi + index_bits
    word_bits = address_bits - 2
    saved_bits = word_bits + index_bits
    saved_entries = 1 << capture_bits
    last_entry = (1 << index_bits) - 1
    UseInterface(s, PipelinedDirectionInterface())

    counter_ram = SynchronousRAMInterface(2, 1 << index_bits, 1, 1, write_forwarding=True)
    s.predict_ram = SynchronousRAM(counter_ram)
    s.train_ram = SynchronousRAM(counter_ram)
    s.counter_write_call = Wire(1)
    s.counter_write_addr = Wire(index_bits)
    s.counter_write_data = Wire(2)
    for ram in (s.predict_ram, s.train_ram):
      s.connect(ram.write_call[0], s.counter_write_call)
      s.connect(ram.write_addr[0], s.counter_write_addr)
      s.connect(ram.write_data[0], s.counter_write_data)
    s.history_value = Wire(index_bits)
    if history_bits:
      s.history = Register(RegisterInterface(history_bits, enable=True), reset_value=0)

      @s.combinational
      def update_history():
        # Shift a new outcome into resolved history or clear it on invalidation.
        s.history_value.v = zext(s.history.read_data, index_bits)
        s.history.write_call.v = s.invalidate_all_call or s.train_call
        s.history.write_data.v = (0 if s.invalidate_all_call else
                                   (s.history.read_data << 1) | zext(s.train_taken, history_bits))
    else:
      s.connect(s.history_value, 0)

    s.read_hash = Wire(index_bits)
    s.train_hash = Wire(index_bits)
    s.read_index = Wire(index_bits)
    s.train_index = Wire(index_bits)
    s.capture_index = Wire(capture_bits)
    s.restore_index = Wire(capture_bits)
    s.saved = AsynchronousRAM(
        AsynchronousRAMInterface(word_bits + index_bits, saved_entries, 1, 1))
    s.saved_valid = Register(RegisterInterface(saved_entries, enable=True), reset_value=0)
    s.saved_word = Wire(word_bits + index_bits)
    s.capture_mask = Wire(saved_entries)
    s.clearing = Register(RegisterInterface(1), reset_value=1)
    s.clear_index = Register(RegisterInterface(index_bits, enable=True), reset_value=0)
    s.prediction_valid = Register(RegisterInterface(1), reset_value=0)
    s.update_valid = Register(RegisterInterface(1), reset_value=0)
    s.update_index = Register(RegisterInterface(index_bits))
    s.update_taken = Register(RegisterInterface(1))
    s.old_counter = Wire(2)
    s.predict_counter = Wire(2)

    s.connect(s.predict_ram.set_read_address_addr[0], s.read_index)
    s.connect(s.train_ram.set_read_address_addr[0], s.train_index)
    s.connect(s.old_counter, s.train_ram.read_result_data[0])
    s.connect(s.predict_counter, s.predict_ram.read_result_data[0])
    s.connect(s.predict_direction_valid, s.prediction_valid.read_data)
    s.connect(s.saved.read_addr[0], s.restore_index)
    s.connect(s.saved_word, s.saved.read_data[0])
    s.connect(s.saved.write_addr[0], s.capture_index)
    s.connect(s.update_index.write_data, s.train_index)
    s.connect(s.update_taken.write_data, s.train_taken)

    @s.combinational
    def address():
      # Hash PC and history, and reuse a saved counter index only on a matching tag.
      s.read_hash.v = s.request_prediction_pc[2:key_hi] ^ s.request_prediction_pc[key_hi:key_end]
      s.train_hash.v = s.train_pc[2:key_hi] ^ s.train_pc[key_hi:key_end]
      s.read_index.v = s.read_hash ^ s.history_value
      s.capture_index.v = s.read_hash[0:capture_bits]
      s.restore_index.v = s.train_hash[0:capture_bits]
      if (s.saved_valid.read_data[s.restore_index] and
          s.saved_word[index_bits:saved_bits] == s.train_pc[2:address_bits]):
        s.train_index.v = s.saved_word[0:index_bits]
      else:
        s.train_index.v = s.train_hash ^ s.history_value
      s.predict_direction_taken.v = s.predict_counter[1]

    @s.combinational
    def update():
      # Track registered lookup validity, capture history indices, and advance warmup.
      accepting = not s.invalidate_all_call and not s.clearing.read_data
      s.prediction_valid.write_data.v = s.request_prediction_call and accepting
      s.update_valid.write_data.v = s.train_call and accepting
      s.clearing.write_data.v = (s.invalidate_all_call or
                                 (s.clearing.read_data and s.clear_index.read_data != last_entry))
      s.clear_index.write_call.v = s.invalidate_all_call or s.clearing.read_data
      s.clear_index.write_data.v = 0 if s.invalidate_all_call else s.clear_index.read_data + 1
      s.capture_mask.v = Bits(saved_entries, 1) << s.capture_index
      s.saved.write_call[0].v = s.request_prediction_call and not s.reset and not s.invalidate_all_call
      s.saved.write_data[0].v = concat(s.request_prediction_pc[2:address_bits], s.read_index)
      s.saved_valid.write_call.v = s.invalidate_all_call or s.saved.write_call[0]
      s.saved_valid.write_data.v = 0 if s.invalidate_all_call else (
          s.saved_valid.read_data | s.capture_mask)

    @s.combinational
    def write_counter():
      # Initialize the addressed counter or train it toward the resolved outcome.
      s.counter_write_call.v = (s.clearing.read_data or s.update_valid.read_data) and (
          not s.reset and not s.invalidate_all_call)
      if s.clearing.read_data:
        s.counter_write_addr.v = s.clear_index.read_data
        s.counter_write_data.v = 1
      else:
        s.counter_write_addr.v = s.update_index.read_data
        s.counter_write_data.v = s.old_counter
        if s.update_taken.read_data and s.old_counter != 3:
          s.counter_write_data.v = s.old_counter + 1
        elif not s.update_taken.read_data and s.old_counter != 0:
          s.counter_write_data.v = s.old_counter - 1
