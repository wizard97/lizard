"""Direct-mapped branch target storage for the fetch predictor."""

from pymtl import *
from lizard.config.general import XLEN
from lizard.core.rtl.frontend.branch_predictor.interface import InvalidateAllSpec
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface


class BranchTargetBuffer(Model):
  """Look up a tagged target using two XOR-folded groups of PC bits.

  Learn representable taken targets. When a direction table is enabled,
  keep a conditional branch's target on a not-taken outcome so the direction
  counter can select it on a later fetch. Invalidate a matching entry when
  the resolved taken target cannot be stored.
  """

  def __init__(s, index_bits, address_bits, track_direction):
    UseInterface(s, Interface([
        MethodSpec('predict_target', args={'pc': XLEN},
                   rets={'target': XLEN, 'valid': Bits(1),
                         'conditional': Bits(1)}, call=False, rdy=False),
        MethodSpec('record_outcome',
                   args={'pc': XLEN, 'target': XLEN, 'taken': Bits(1),
                         'conditional': Bits(1)}, rets=None, call=True,
                   rdy=False),
        InvalidateAllSpec(),
    ]))
    index_hi = 2 + index_bits
    index_end = index_hi + index_bits
    entries = 1 << index_bits
    target_bits = address_bits - 2
    tag_bits = address_bits - index_hi
    payload_bits = target_bits + tag_bits
    entry_bits = payload_bits + int(track_direction)

    s.target_table = AsynchronousRAM(
        AsynchronousRAMInterface(entry_bits, entries, 2, 1))
    s.valid = Register(RegisterInterface(entries, enable=True), reset_value=0)
    s.read_index = Wire(index_bits)
    s.write_index = Wire(index_bits)
    s.target_word = Wire(target_bits)
    s.read_entry = Wire(entry_bits)
    s.write_entry = Wire(entry_bits)
    s.update_mask = Wire(entries)
    s.install = Wire(1)
    s.invalidate_entry = Wire(1)
    s.pc_supported = Wire(1)
    s.target_supported = Wire(1)

    s.connect(s.target_table.read_addr[0], s.read_index)
    s.connect(s.target_table.read_addr[1], s.write_index)
    s.connect(s.read_entry, s.target_table.read_data[0])
    s.connect(s.write_entry, s.target_table.read_data[1])
    s.connect(s.target_table.write_addr[0], s.write_index)
    s.connect(s.target_table.write_call[0], s.install)

    @s.combinational
    def access():
      s.read_index.v = (s.predict_target_pc[2:index_hi] ^
                        s.predict_target_pc[index_hi:index_end])
      s.write_index.v = (s.record_outcome_pc[2:index_hi] ^
                         s.record_outcome_pc[index_hi:index_end])
      s.target_word.v = s.read_entry[0:target_bits]
      s.predict_target_target.v = zext(s.target_word, XLEN) << 2
      s.predict_target_valid.v = (
          s.valid.read_data[s.read_index] and
          s.read_entry[target_bits:payload_bits] ==
          s.predict_target_pc[index_hi:address_bits] and
          (s.predict_target_pc >> address_bits) == 0 and s.predict_target_pc[0:2] == 0)
      s.pc_supported.v = ((s.record_outcome_pc >> address_bits) == 0 and
                           s.record_outcome_pc[0:2] == 0)
      s.target_supported.v = ((s.record_outcome_target >> address_bits) == 0 and
                              s.record_outcome_target[0:2] == 0)
      s.install.v = (s.record_outcome_call and s.pc_supported and s.target_supported and
                     s.record_outcome_taken and not s.reset and not s.invalidate_all_call)

    if track_direction:
      s.connect(s.predict_target_conditional, s.read_entry[payload_bits])

      @s.combinational
      def store_conditional():
        s.target_table.write_data[0].v = concat(s.record_outcome_conditional,
                                         s.record_outcome_pc[index_hi:address_bits],
                                         s.record_outcome_target[2:address_bits])
        s.invalidate_entry.v = (s.record_outcome_call and s.pc_supported and
                          s.record_outcome_taken and not s.target_supported and
                          s.write_entry[target_bits:payload_bits] ==
                          s.record_outcome_pc[index_hi:address_bits])
    else:
      s.connect(s.predict_target_conditional, 0)

      @s.combinational
      def store_target():
        s.target_table.write_data[0].v = concat(s.record_outcome_pc[index_hi:address_bits],
                                         s.record_outcome_target[2:address_bits])
        s.invalidate_entry.v = (s.record_outcome_call and s.pc_supported and
                          (not s.record_outcome_taken or not s.target_supported) and
                          s.write_entry[target_bits:payload_bits] ==
                          s.record_outcome_pc[index_hi:address_bits])

    @s.combinational
    def update_valid():
      s.update_mask.v = Bits(entries, 1) << s.write_index
      s.valid.write_call.v = s.invalidate_all_call or s.install or s.invalidate_entry
      if s.invalidate_all_call:
        s.valid.write_data.v = 0
      elif s.install:
        s.valid.write_data.v = s.valid.read_data | s.update_mask
      else:
        s.valid.write_data.v = s.valid.read_data & ~s.update_mask
