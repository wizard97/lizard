"""Combinational RISC-V branch metadata for the predictor's callers."""

from pymtl import *
from lizard.config.general import ILEN
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec


class BranchMetadataDecoder(Model):
  """Classify fetched control flow and derive the RISC-V RAS hints.

  RISC-V link register hints identify calls and returns. A JALR that
  switches link registers can be both. The immediate flag describes the
  JALR immediate field and is used with the return hint.
  """

  def __init__(s):
    UseInterface(s, Interface([
        MethodSpec(
            'decode', args={'inst': ILEN},
            rets={'control_flow': 1, 'conditional': 1, 'jalr_imm_is_zero': 1,
                  'is_call': 1, 'is_return': 1}, call=False, rdy=False),
    ]))
    s.rd_link = Wire(1)
    s.rs1_link = Wire(1)
    s.jal = Wire(1)
    s.jalr = Wire(1)
    s.conditional = Wire(1)
    s.connect(s.decode_conditional, s.conditional)

    @s.combinational
    def decode():
      s.jal.v = s.decode_inst[0:7] == 0x6f
      s.jalr.v = s.decode_inst[0:7] == 0x67 and s.decode_inst[12:15] == 0
      s.conditional.v = s.decode_inst[0:7] == 0x63
      # Ignore register-number bit 2 to recognize both x1 and x5.
      s.rd_link.v = (s.decode_inst[7:12] & 0b11011) == 1
      s.rs1_link.v = (s.decode_inst[15:20] & 0b11011) == 1
      s.decode_is_call.v = (s.jalr or s.jal) and s.rd_link
      # x1 and x5 differ only in register-number bit 2.
      s.decode_is_return.v = s.jalr and s.rs1_link and (
          not s.rd_link or s.decode_inst[9] != s.decode_inst[17])
      s.decode_jalr_imm_is_zero.v = s.decode_inst[20:32] == 0
      s.decode_control_flow.v = s.jalr or s.jal or s.conditional
