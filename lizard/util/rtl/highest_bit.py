from pymtl import *
from lizard.bitutil import clog2, clog2nz
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec


class HighestBit(Model):
  """Return the zero-based index of the most significant set bit, or 0 for zero."""

  def __init__(s, data_len):
    assert data_len > 0
    index_bits = clog2nz(data_len)
    UseInterface(s, Interface([
        MethodSpec('highest_bit', args={'word': Bits(data_len)},
                   rets={'index': Bits(index_bits)}, call=False, rdy=False),
    ]))
    if data_len == 1:
      s.connect(s.highest_bit_index, 0)
      return

    levels = clog2(data_len)
    padded_bits = 1 << levels
    if data_len == padded_bits:
      word = s.highest_bit_word
    else:
      s.padded_word = Wire(padded_bits)

      @s.combinational
      def pad():
        s.padded_word.v = zext(s.highest_bit_word, padded_bits)

      word = s.padded_word

    # Each step chooses a nonzero upper half, or descends into the lower half.
    # PyMTL translates each wire array at a uniform width.
    s.group = [Wire(padded_bits) for _ in range(levels)]
    s.upper = [Wire(1) for _ in range(levels)]
    s.source = [Wire(padded_bits) for _ in range(levels)]
    for i in range(levels):
      half = padded_bits >> (i + 1)
      s.connect(s.highest_bit_index[levels - 1 - i], s.upper[i])
      if i > 0:
        s.connect_wire(s.source[i], s.group[i - 1])
      elif data_len == padded_bits:
        s.connect(s.source[i], word)
      else:
        s.connect_wire(s.source[i], word)

      @s.combinational
      def narrow(i=i, lo=half, hi=2 * half, pad=padded_bits - half):
        s.upper[i].v = s.source[i][lo:hi] != 0
        if s.upper[i]:
          s.group[i].v = concat(Bits(pad, 0), s.source[i][lo:hi])
        else:
          s.group[i].v = concat(Bits(pad, 0), s.source[i][0:lo])
