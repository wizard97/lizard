"""Fast tagged BTB with a two-bit direction counter per entry."""

from pymtl import *
from lizard.config.general import XLEN
from lizard.core.rtl.frontend.branch_predictor.interface import InvalidateAllSpec, RequestFetchPredictionSpec
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


class BimodelBtb(Model):
  """Predict a matching unconditional target or a conditional target whose counter is taken."""

  def __init__(s, index_bits, address_bits, raw_index, pipelined=False, ram_layout=None):
    """Configure the table size, supported PC range, and lookup timing.

    Args:
      index_bits: Log2 of the number of BTB entries.
      address_bits: Number of low byte-address bits used for PCs and targets.
        Both must be four-byte aligned and below 2**address_bits.
      raw_index: Use the low word-PC bits directly. If False, XOR them with
        the next equally wide group of word-PC bits.
      ram_layout: Optional physical layout for the synchronous fetch tables.
      pipelined: If False, select the entry combinationally from
        predict_target(pc). If True, request_fetch_prediction(pc) supplies
        the address to separate synchronous target and counter RAMs alongside
        the I-cache request. The next cycle, predict_target(pc) checks the
        entry against the fetched PC. Training reads the tag, branch kind,
        and counter from asynchronous storage. A counter-only update leaves
        the target RAM untouched. A read and write to the same RAM entry on
        one edge return the new value.
    """
    UseInterface(s, Interface([
        MethodSpec('predict_target', args={'pc': XLEN},
                   rets={'target': XLEN, 'valid': 1}, call=False, rdy=False),
        MethodSpec('record_outcome',
                   args={'pc': XLEN, 'target': XLEN, 'taken': 1, 'conditional': 1},
                   rets=None, call=True, rdy=False),
        InvalidateAllSpec(),
    ] + ([RequestFetchPredictionSpec()] if pipelined else [])))
    key_hi = 2 + index_bits
    key_end = key_hi + index_bits
    entries = 1 << index_bits
    word_bits = address_bits - 2
    tag_bits = address_bits - key_hi
    tag_hi = word_bits + tag_bits
    counter_bits = 2
    counter_lo = tag_hi + 1
    entry_bits = counter_lo + counter_bits
    tag_kind_bits = counter_lo - word_bits
    metadata_bits = tag_kind_bits + counter_bits
    taken_bit = entry_bits - 1
    s.valid = Register(RegisterInterface(entries, enable=True), reset_value=0)
    s.read_index = Wire(index_bits)
    s.write_index = Wire(index_bits)
    s.read_entry = Wire(entry_bits)
    s.write_metadata = Wire(metadata_bits)
    s.install_entry = Wire(counter_lo)
    s.counter = Wire(counter_bits)
    s.next_counter = Wire(counter_bits)
    s.update_match = Wire(1)
    s.pc_supported = Wire(1)
    s.target_supported = Wire(1)
    s.install = Wire(1)
    s.invalidate_entry = Wire(1)
    s.decrement = Wire(1)
    s.write_mask = Wire(entries)
    s.write_enabled = Wire(1)
    if pipelined:
      # The asynchronous training port needs metadata only. Separate fetch
      # RAMs let a not-taken outcome update its counter without reading back
      # or rewriting the target.
      s.training_tags = AsynchronousRAM(
          AsynchronousRAMInterface(tag_kind_bits, entries, 1, 1))
      s.training_counters = AsynchronousRAM(
          AsynchronousRAMInterface(counter_bits, entries, 1, 1))
      s.fetch_targets = SynchronousRAM(
          SynchronousRAMInterface(counter_lo, entries, 1, 1, write_forwarding=True,
                                  layout=ram_layout))
      s.fetch_counters = SynchronousRAM(
          SynchronousRAMInterface(counter_bits, entries, 1, 1, write_forwarding=True,
                                  layout=ram_layout))
      s.fetch_index = Register(RegisterInterface(index_bits))
      s.request_index = Wire(index_bits)
      s.connect(s.fetch_index.write_data, s.request_index)
      s.connect(s.read_index, s.fetch_index.read_data)

      s.connect(s.training_tags.read_addr[0], s.write_index)
      s.connect(s.training_counters.read_addr[0], s.write_index)
      s.connect(s.training_tags.write_addr[0], s.write_index)
      s.connect(s.training_counters.write_addr[0], s.write_index)
      s.connect(s.training_tags.write_call[0], s.install)
      s.connect(s.training_tags.write_data[0], s.install_entry[word_bits:counter_lo])
      s.connect(s.training_counters.write_call[0], s.write_enabled)
      s.connect(s.training_counters.write_data[0], s.next_counter)
      s.connect(s.fetch_targets.set_read_address_addr[0], s.request_index)
      s.connect(s.fetch_counters.set_read_address_addr[0], s.request_index)
      s.connect(s.fetch_targets.write_addr[0], s.write_index)
      s.connect(s.fetch_counters.write_addr[0], s.write_index)
      s.connect(s.fetch_targets.write_call[0], s.install)
      s.connect(s.fetch_targets.write_data[0], s.install_entry)
      s.connect(s.fetch_counters.write_call[0], s.write_enabled)
      s.connect(s.fetch_counters.write_data[0], s.next_counter)

      @s.combinational
      def combine_fetch_entry():
        s.read_entry.v = concat(s.fetch_counters.read_result_data[0],
                                s.fetch_targets.read_result_data[0])

      @s.combinational
      def read_training_metadata():
        s.write_metadata.v = concat(s.training_counters.read_data[0],
                                    s.training_tags.read_data[0])

      if raw_index:
        s.connect(s.request_index, s.request_fetch_prediction_pc[2:key_hi])
        s.connect(s.write_index, s.record_outcome_pc[2:key_hi])
      else:

        @s.combinational
        def index():
          s.request_index.v = (s.request_fetch_prediction_pc[2:key_hi] ^
                               s.request_fetch_prediction_pc[key_hi:key_end])
          s.write_index.v = s.record_outcome_pc[2:key_hi] ^ s.record_outcome_pc[key_hi:key_end]
    else:
      s.target_table = AsynchronousRAM(
          AsynchronousRAMInterface(entry_bits, entries, 2, 1))
      s.write_entry = Wire(entry_bits)
      s.connect(s.target_table.read_addr[0], s.read_index)
      s.connect(s.target_table.read_addr[1], s.write_index)
      s.connect(s.target_table.write_addr[0], s.write_index)
      s.connect(s.target_table.write_call[0], s.write_enabled)
      s.connect(s.read_entry, s.target_table.read_data[0])
      s.connect(s.write_entry, s.target_table.read_data[1])
      s.connect(s.write_metadata, s.write_entry[word_bits:entry_bits])

      @s.combinational
      def update_combinational_entry():
        if s.install:
          s.target_table.write_data[0].v = concat(s.next_counter, s.install_entry)
        else:
          s.target_table.write_data[0].v = concat(s.next_counter, s.write_entry[0:counter_lo])

      if raw_index:
        s.connect(s.read_index, s.predict_target_pc[2:key_hi])
        s.connect(s.write_index, s.record_outcome_pc[2:key_hi])
      else:

        @s.combinational
        def index():
          s.read_index.v = s.predict_target_pc[2:key_hi] ^ s.predict_target_pc[key_hi:key_end]
          s.write_index.v = s.record_outcome_pc[2:key_hi] ^ s.record_outcome_pc[key_hi:key_end]

    @s.combinational
    def lookup():
      s.predict_target_target.v = zext(s.read_entry[0:word_bits], XLEN) << 2
      s.predict_target_valid.v = (
          s.valid.read_data[s.read_index] and
          s.read_entry[word_bits:tag_hi] == s.predict_target_pc[key_hi:address_bits] and
          (s.predict_target_pc >> address_bits) == 0 and s.predict_target_pc[0:2] == 0 and
          (not s.read_entry[tag_hi] or s.read_entry[taken_bit]))
      s.update_match.v = (s.valid.read_data[s.write_index] and
                          s.write_metadata[0:tag_bits] == s.record_outcome_pc[key_hi:address_bits])

    @s.combinational
    def train():
      s.counter.v = s.write_metadata[tag_kind_bits:metadata_bits]
      s.pc_supported.v = (s.record_outcome_pc >> address_bits) == 0 and s.record_outcome_pc[0:2] == 0
      s.target_supported.v = (s.record_outcome_target >> address_bits) == 0 and s.record_outcome_target[0:2] == 0
      update = s.record_outcome_call and s.pc_supported and not s.invalidate_all_call and not s.reset
      s.install.v = update and s.record_outcome_taken and s.target_supported
      s.invalidate_entry.v = update and s.record_outcome_taken and not s.target_supported and s.update_match
      s.decrement.v = (update and not s.record_outcome_taken and s.record_outcome_conditional and
                       s.update_match and s.counter != 0)
      s.next_counter.v = s.counter
      if s.install:
        if not s.update_match or s.write_metadata[tag_bits] != s.record_outcome_conditional:
          s.next_counter.v = 2
        elif s.counter != 3:
          s.next_counter.v = s.counter + 1
      elif s.decrement:
        s.next_counter.v = s.counter - 1
      s.write_enabled.v = s.install or s.decrement
      s.install_entry.v = concat(s.record_outcome_conditional,
                                 s.record_outcome_pc[key_hi:address_bits],
                                 s.record_outcome_target[2:address_bits])

    @s.combinational
    def update_valid():
      s.write_mask.v = Bits(entries, 1) << s.write_index
      s.valid.write_call.v = s.invalidate_all_call or s.install or s.invalidate_entry
      if s.invalidate_all_call:
        s.valid.write_data.v = 0
      elif s.install:
        s.valid.write_data.v = s.valid.read_data | s.write_mask
      else:
        s.valid.write_data.v = s.valid.read_data & ~s.write_mask
