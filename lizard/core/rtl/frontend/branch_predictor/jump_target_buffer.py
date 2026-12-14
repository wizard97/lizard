"""Synchronous tagged storage for late jump target prediction."""

from pymtl import *
from lizard.config.general import XLEN
from lizard.core.rtl.frontend.branch_predictor.interface import InvalidateAllSpec
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface


class PipelinedTargetBuffer(Model):
  """Read a jump target on the cycle after its lookup is accepted."""

  def __init__(s, index_bits, address_bits, ram_layout=None):
    """Store the tag and target using the optional physical ram_layout."""
    key_hi = 2 + index_bits
    key_end = key_hi + index_bits
    tag_bits = address_bits - key_hi
    target_hi = address_bits - 1
    entry_bits = tag_bits + target_hi
    last_entry = (1 << index_bits) - 1
    UseInterface(s, Interface([
        MethodSpec('request_target', args={'pc': XLEN}, rets=None,
                   call=True, rdy=False),
        MethodSpec('predict_target', args=None, rets={'valid': 1, 'target': XLEN},
                   call=False, rdy=False),
        MethodSpec('record_target', args={'pc': XLEN, 'target': XLEN}, rets=None,
                   call=True, rdy=False),
        InvalidateAllSpec(),
    ]))
    s.ram = SynchronousRAM(
        SynchronousRAMInterface(entry_bits, 1 << index_bits, 1, 1,
                                write_forwarding=True, layout=ram_layout))
    s.clearing = Register(RegisterInterface(1), reset_value=1)
    s.clear_index = Register(RegisterInterface(index_bits, enable=True), reset_value=0)
    s.request_valid = Register(RegisterInterface(1), reset_value=0)
    s.request_tag = Register(RegisterInterface(tag_bits))
    s.word = Wire(entry_bits)
    s.connect(s.word, s.ram.read_result_data[0])
    s.connect(s.request_tag.write_data, s.request_target_pc[key_hi:address_bits])

    @s.combinational
    def ports():
      s.ram.set_read_address_addr[0].v = s.request_target_pc[2:key_hi] ^ s.request_target_pc[key_hi:key_end]
      s.ram.write_call[0].v = (s.clearing.read_data or s.record_target_call) and (
          not s.reset and not s.invalidate_all_call)
      if s.clearing.read_data:
        s.ram.write_addr[0].v = s.clear_index.read_data
        s.ram.write_data[0].v = 0
      else:
        s.ram.write_addr[0].v = s.record_target_pc[2:key_hi] ^ s.record_target_pc[key_hi:key_end]
        s.ram.write_data[0].v = concat(s.record_target_pc[key_hi:address_bits],
                                       s.record_target_target[2:address_bits], Bits(1, 1))
      s.predict_target_valid.v = (s.request_valid.read_data and s.word[0] and
                                  s.word[target_hi:entry_bits] == s.request_tag.read_data)
      s.predict_target_target.v = zext(s.word[1:target_hi], XLEN) << 2

    @s.combinational
    def track_request():
      s.request_valid.write_data.v = (
          s.request_target_call and not s.clearing.read_data and not s.invalidate_all_call and
          (s.request_target_pc >> address_bits) == 0 and s.request_target_pc[0:2] == 0)
      s.clearing.write_data.v = (s.invalidate_all_call or
                                 (s.clearing.read_data and s.clear_index.read_data != last_entry))
      s.clear_index.write_call.v = s.invalidate_all_call or s.clearing.read_data
      s.clear_index.write_data.v = 0 if s.invalidate_all_call else s.clear_index.read_data + 1
