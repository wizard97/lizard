from pymtl import *
from lizard.bitutil import clog2, bit_enum
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.interface import Interface, UseInterface

CMPFunc = bit_enum(
    'ALUFunc',
    None,
    'CMP_EQ',
    'CMP_NE',
    'CMP_LT',
    'CMP_GE',
)


class ComparatorInterface(Interface):

  def __init__(s, xlen):
    s.Xlen = xlen
    super(ComparatorInterface, s).__init__([
        MethodSpec(
            'exec',
            args={
                'func': CMPFunc.bits,
                'src0': Bits(xlen),
                'src1': Bits(xlen),
                'unsigned': Bits(1),
            },
            rets={
                'res': Bits(1),
            },
            call=True,
            rdy=True,
        ),
    ])


class Comparator(Model):
  """Compare two operands in one cycle.

  With chunk_bits set, compare slices in parallel and reduce their
  (equal, less-than) pairs in a balanced binary tree. At each node the
  more significant half decides less-than unless that half is equal.
  The root summarizes the whole word. A 64-bit comparison with 8-bit
  chunks has eight leaf comparisons and three merge levels.

  For signed ordering, flip both sign bits before comparing the
  resulting bit patterns as unsigned. Equality uses the original bits.
  A chunk_bits value of zero uses a full-width comparison.
  """

  def __init__(s, alu_interface, chunk_bits=0):
    UseInterface(s, alu_interface)
    xlen = s.interface.Xlen

    # PYMTL BROKEN:
    XLEN_M1 = xlen - 1

    # Input
    s.s0_ = Wire(xlen)
    s.s1_ = Wire(xlen)
    s.func_ = Wire(CMPFunc.bits)

    # Flags
    s.eq_ = Wire(1)
    s.lt_ = Wire(1)

    # Output
    s.res_ = Wire(1)

    # Since single cycle, always ready
    s.connect(s.exec_rdy, 1)
    s.connect(s.exec_res, s.res_)
    s.connect(s.func_, s.exec_func)

    # Split each operand for PyMTL translation of the concatenation.
    s.s0_lower_ = Wire(XLEN_M1)
    s.s0_up_ = Wire(1)
    s.s1_lower_ = Wire(XLEN_M1)
    s.s1_up_ = Wire(1)

    if chunk_bits:
      chunks = (xlen + chunk_bits - 1) // chunk_bits
      leaf_count = 1
      while leaf_count < chunks:
        leaf_count *= 2
      leaves = leaf_count - 1
      s.equal = [Wire(1) for _ in range(2 * leaf_count - 1)]
      s.less = [Wire(1) for _ in range(2 * leaf_count - 1)]
      for chunk in range(chunks):
        start = chunk * chunk_bits
        end = min(start + chunk_bits, xlen)
        node = leaves + chunk

        @s.combinational
        def compare_chunk(start=start, end=end, node=node):
          # The leaf is equal when the original operand slices match.
          s.equal[node].v = s.exec_src0[start:end] == s.exec_src1[start:end]
          # Compare the order-adjusted slices as unsigned values.
          s.less[node].v = s.s0_[start:end] < s.s1_[start:end]

      # Identify subtrees with no operand bits. A group with only a
      # low child inherits that child's flags.
      padding = set(range(leaves + chunks, 2 * leaf_count - 1))
      for node in range(leaves - 1, -1, -1):
        if 2 * node + 1 in padding:
          padding.add(node)

      # Combine adjacent (equal, less) summaries at each tree level.
      for node in range(leaves):
        if node in padding:
          continue
        low = 2 * node + 1
        high = low + 1

        if high in padding:
          @s.combinational
          def pass_low_chunk(node=node, low=low):
            # Only the low group contributes bits that must match.
            s.equal[node].v = s.equal[low]
            # Only the low group can decide less-than.
            s.less[node].v = s.less[low]
        else:
          @s.combinational
          def merge_chunks(node=node, low=low, high=high):
            # Both halves must match for the combined group to be equal.
            s.equal[node].v = s.equal[high] and s.equal[low]
            # The low half can decide less-than only when the high half matches.
            s.less[node].v = s.less[high] or (s.equal[high] and s.less[low])

      @s.combinational
      def set_flags():
        # The root equality covers all chunks.
        s.eq_.v = s.equal[0]
        # The root less-than reflects the highest differing chunk.
        s.lt_.v = s.less[0]
    else:
      @s.combinational
      def set_flags():
        # Whole-word equality is unchanged by flipping both sign bits.
        s.eq_.v = s.s0_ == s.s1_
        # Compare the full operands in the selected ordering.
        s.lt_.v = s.s0_ < s.s1_

    @s.combinational
    def set_signed():
      # Flipping the sign bits puts negative operands before nonnegative ones.
      s.s0_up_.v = s.exec_src0[
          XLEN_M1] if s.exec_unsigned else not s.exec_src0[XLEN_M1]
      s.s1_up_.v = s.exec_src1[
          XLEN_M1] if s.exec_unsigned else not s.exec_src1[XLEN_M1]
      s.s0_lower_.v = s.exec_src0[0:XLEN_M1]
      s.s1_lower_.v = s.exec_src1[0:XLEN_M1]
      # Rejoin the order-adjusted top bit and the unchanged low bits.
      s.s0_.v = concat(s.s0_up_, s.s0_lower_)
      s.s1_.v = concat(s.s1_up_, s.s1_lower_)

    @s.combinational
    def eval_comb():
      s.res_.v = 0
      if s.func_ == CMPFunc.CMP_EQ:
        # Equal tests the whole-word equality flag.
        s.res_.v = s.eq_
      elif s.func_ == CMPFunc.CMP_NE:
        # Any differing chunk makes the operands unequal.
        s.res_.v = not s.eq_
      elif s.func_ == CMPFunc.CMP_LT:
        # Less-than tests the whole-word ordering flag.
        s.res_.v = s.lt_
      elif s.func_ == CMPFunc.CMP_GE:
        # In a total order, greater-or-equal is the complement of less-than.
        s.res_.v = not s.lt_
