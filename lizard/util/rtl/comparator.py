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

    # All workarorunds due to slicing in concat() issues:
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
          s.equal[node].v = s.exec_src0[start:end] == s.exec_src1[start:end]
          s.less[node].v = s.s0_[start:end] < s.s1_[start:end]

      # Missing high groups are neutral in the comparison reduction.
      for chunk in range(chunks, leaf_count):
        s.connect(s.equal[leaves + chunk], 1)
        s.connect(s.less[leaves + chunk], 0)

      # Combine adjacent (equal, less) summaries. The high group decides
      # unless it is equal. The same rule applies at every level.
      for node in range(leaves):
        low = 2 * node + 1
        high = low + 1

        @s.combinational
        def merge_chunks(node=node, low=low, high=high):
          s.equal[node].v = s.equal[high] and s.equal[low]
          s.less[node].v = s.less[high] or (s.equal[high] and s.less[low])

      @s.combinational
      def set_flags():
        s.eq_.v = s.equal[0]
        s.lt_.v = s.less[0]
    else:
      @s.combinational
      def set_flags():
        s.eq_.v = s.s0_ == s.s1_
        s.lt_.v = s.s0_ < s.s1_

    @s.combinational
    def set_signed():
      # We flip the upper most bit if signed
      s.s0_up_.v = s.exec_src0[
          XLEN_M1] if s.exec_unsigned else not s.exec_src0[XLEN_M1]
      s.s1_up_.v = s.exec_src1[
          XLEN_M1] if s.exec_unsigned else not s.exec_src1[XLEN_M1]
      s.s0_lower_.v = s.exec_src0[0:XLEN_M1]
      s.s1_lower_.v = s.exec_src1[0:XLEN_M1]
      # Now we can concat and compare
      s.s0_.v = concat(s.s0_up_, s.s0_lower_)
      s.s1_.v = concat(s.s1_up_, s.s1_lower_)

    @s.combinational
    def eval_comb():
      s.res_.v = 0
      if s.func_ == CMPFunc.CMP_EQ:
        s.res_.v = s.eq_
      elif s.func_ == CMPFunc.CMP_NE:
        s.res_.v = not s.eq_
      elif s.func_ == CMPFunc.CMP_LT:
        s.res_.v = s.lt_
      elif s.func_ == CMPFunc.CMP_GE:
        s.res_.v = not s.lt_
