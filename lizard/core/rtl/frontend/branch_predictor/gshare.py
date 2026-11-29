"""Conditional direction prediction and training."""

from pymtl import *
from lizard.config.general import XLEN
from lizard.core.rtl.frontend.branch_predictor.interface import InvalidateAllSpec
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface


class GShare(Model):
  """Index two-bit counters with the folded PC XOR resolved branch history.

  The request PC feeds the same-cycle prediction. The call bit records
  its counter index when fetch accepts a conditional branch. Train
  that counter on resolution if the PC tag still matches, or recompute the
  index with current history after an alias. Clear counters to weakly
  not-taken one entry per cycle and predict not-taken during that sweep.
  With zero history bits the PC alone indexes the counters.
  """

  def __init__(s, index_bits, history_bits, capture_bits, address_bits):
    UseInterface(s, Interface([
        MethodSpec('request_prediction', args={'pc': XLEN}, rets=None,
                   call=True, rdy=False),
        MethodSpec('retrieve_prediction', args=None, rets={'taken': Bits(1)},
                   call=False, rdy=False),
        MethodSpec('train', args={'pc': XLEN, 'taken': Bits(1)},
                   rets=None, call=True, rdy=False),
        InvalidateAllSpec(),
    ]))
    index_hi = 2 + index_bits
    index_end = index_hi + index_bits
    entries = 1 << index_bits
    last_entry = Bits(index_bits, entries - 1)
    s.read_pc = Wire(index_bits)
    s.folded_train_pc = Wire(index_bits)
    s.read_index = Wire(index_bits)
    s.train_index = Wire(index_bits)
    s.counter = Wire(2)
    s.prior = Wire(2)
    s.counters = AsynchronousRAM(
        AsynchronousRAMInterface(2, entries, 2, 1))
    s.clear_index = Register(
        RegisterInterface(index_bits, enable=True), reset_value=0)
    s.clearing = Register(RegisterInterface(1, enable=True), reset_value=1)

    s.connect(s.counters.read_addr[0], s.read_index)
    s.connect(s.counters.read_addr[1], s.train_index)
    s.connect(s.counter, s.counters.read_data[0])
    s.connect(s.prior, s.counters.read_data[1])

    @s.combinational
    def fold_pcs():
      s.read_pc.v = s.request_prediction_pc[2:index_hi] ^ s.request_prediction_pc[index_hi:index_end]
      s.folded_train_pc.v = s.train_pc[2:index_hi] ^ s.train_pc[index_hi:index_end]
      s.retrieve_prediction_taken.v = not s.clearing.read_data and s.counter[1]

    @s.combinational
    def update():
      s.clear_index.write_call.v = s.invalidate_all_call or s.clearing.read_data
      s.clear_index.write_data.v = (0 if s.invalidate_all_call else
                                    s.clear_index.read_data + 1)
      s.clearing.write_call.v = s.invalidate_all_call or s.clearing.read_data
      s.clearing.write_data.v = (s.invalidate_all_call or
                                 s.clear_index.read_data != last_entry)
      s.counters.write_addr[0].v = s.train_index
      s.counters.write_data[0].v = s.prior
      s.counters.write_call[0].v = 0

      if not s.reset and not s.invalidate_all_call:
        if s.clearing.read_data:
          s.counters.write_addr[0].v = s.clear_index.read_data
          s.counters.write_data[0].v = 1
          s.counters.write_call[0].v = 1
        elif s.train_call:
          if s.train_taken and s.prior != 3:
            s.counters.write_data[0].v = s.prior + 1
            s.counters.write_call[0].v = 1
          elif not s.train_taken and s.prior != 0:
            s.counters.write_data[0].v = s.prior - 1
            s.counters.write_call[0].v = 1

    if history_bits:
      capture_width = capture_bits or index_bits
      captures = 1 << capture_width
      capture_entry_bits = address_bits - 2 + index_bits
      s.history = Register(
          RegisterInterface(history_bits, enable=True), reset_value=0)
      s.capture_table = AsynchronousRAM(
          AsynchronousRAMInterface(capture_entry_bits, captures, 1, 1))
      s.capture_valid = Register(
          RegisterInterface(captures, enable=True), reset_value=0)
      s.capture_read = Wire(capture_width)
      s.capture_write = Wire(capture_width)
      s.captured = Wire(capture_entry_bits)
      s.capture_mask = Wire(captures)

      s.connect(s.capture_table.read_addr[0], s.capture_read)
      s.connect(s.capture_table.write_addr[0], s.capture_write)
      s.connect(s.captured, s.capture_table.read_data[0])

      @s.combinational
      def select_index():
        s.read_index.v = s.read_pc ^ zext(s.history.read_data, index_bits)
        s.capture_read.v = s.folded_train_pc[0:capture_width]
        s.capture_write.v = s.read_pc[0:capture_width]
        s.train_index.v = s.folded_train_pc ^ zext(s.history.read_data, index_bits)
        if (s.capture_valid.read_data[s.capture_read] and
            s.captured[index_bits:capture_entry_bits] ==
            s.train_pc[2:address_bits]):
          s.train_index.v = s.captured[0:index_bits]

      @s.combinational
      def record():
        s.history.write_call.v = s.invalidate_all_call or s.train_call
        s.history.write_data.v = 0 if s.invalidate_all_call else (
            (s.history.read_data << 1) | zext(s.train_taken, history_bits))
        s.capture_mask.v = Bits(captures, 1) << s.capture_write
        s.capture_valid.write_call.v = s.invalidate_all_call or s.request_prediction_call
        s.capture_valid.write_data.v = 0 if s.invalidate_all_call else (
            s.capture_valid.read_data | s.capture_mask)
        s.capture_table.write_call[0].v = (
            s.request_prediction_call and not s.reset and not s.invalidate_all_call)
        s.capture_table.write_data[0].v = concat(s.request_prediction_pc[2:address_bits],
                                                 s.read_index)
    else:
      s.connect_wire(s.read_index, s.read_pc)
      s.connect_wire(s.train_index, s.folded_train_pc)
