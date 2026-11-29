from pymtl import *
from lizard.bitutil import clog2
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.register import Register, RegisterInterface


class DivideInterface(Interface):

  def __init__(s, data_len):
    s.DataLen = data_len
    super(DivideInterface, s).__init__([
        MethodSpec(
            'preempt',
            args=None,
            rets=None,
            call=True,
            rdy=False,
        ),
        MethodSpec(
            'result',
            args=None,
            rets={
                'quotient': Bits(s.DataLen),
                'rem': Bits(s.DataLen),
            },
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'div',
            args={
                'dividend': Bits(s.DataLen),
                'divisor': Bits(s.DataLen),
                'signed': Bits(1),
            },
            rets=None,
            call=True,
            rdy=True,
        ),
    ])


class NonRestoringDividerStepInterface(Interface):

  def __init__(s, data_len):
    s.DataLen = data_len
    super(NonRestoringDividerStepInterface, s).__init__([
        MethodSpec(
            'div',
            args={
                'acc': Bits(s.DataLen + 1),
                'divisor': Bits(s.DataLen),
                'dividend': Bits(s.DataLen),
            },
            rets={
                'acc_next': Bits(s.DataLen +
                                 1),  # Eventually becomes the remainder
                'dividend_next': Bits(s.DataLen
                                     ),  # Eventually becomes the quotient
            },
            call=False,
            rdy=False,
        ),
    ])


class NonRestoringDividerStep(Model):

  def __init__(s, interface, nsteps=1):
    UseInterface(s, interface)
    s.acc_shift = Wire(s.interface.DataLen + 1)
    dlen = s.interface.DataLen

    # PTMTL_BROKEN
    s.acc_next_end_ = Wire(1)
    s.div_dividend_end_ = Wire(1)

    @s.combinational
    def eval(end=dlen - 1, aend=dlen, acc_len=dlen + 1):
      s.div_acc_next.v = s.div_acc
      s.div_dividend_next.v = s.div_dividend
      for i in range(nsteps):
        s.div_dividend_end_.v = s.div_dividend_next[end]
        s.acc_shift.v = (s.div_acc_next.v << 1) | zext(s.div_dividend_end_,
                                                       acc_len)
        if s.div_acc_next.v[aend]:  # Negative, so add
          s.div_acc_next.v = s.acc_shift.v + s.div_divisor
        else:  # Otherwise subtract
          s.div_acc_next.v = s.acc_shift.v - s.div_divisor
        s.acc_next_end_.v = not s.div_acc_next[aend]
        s.div_dividend_next.v = s.div_dividend_next << 1 | zext(
            s.acc_next_end_, aend)


class NonRestoringDivider(Model):

  def __init__(s, interface, ncycles):
    UseInterface(s, interface)
    assert s.interface.DataLen % ncycles == 0
    nsteps = s.interface.DataLen // ncycles
    END = s.interface.DataLen - 1
    AEND = s.interface.DataLen
    iface = NonRestoringDividerStepInterface(s.interface.DataLen)
    s.unit = NonRestoringDividerStep(iface, nsteps)

    s.acc = Register(RegisterInterface(s.interface.DataLen + 1, enable=True))
    s.divisor = Register(RegisterInterface(s.interface.DataLen, enable=True))
    s.dividend = Register(RegisterInterface(s.interface.DataLen, enable=True))
    # Set if we need to take twos compliment at end
    s.negate = Register(RegisterInterface(1, enable=True))
    s.negate_rem = Register(RegisterInterface(1, enable=True))
    s.connect(s.negate.write_call, s.div_call)
    s.connect(s.negate_rem.write_call, s.div_call)
    s.connect(s.divisor.write_call, s.div_call)

    # Connect up the unit
    s.connect(s.unit.div_acc, s.acc.read_data)
    s.connect(s.unit.div_divisor, s.divisor.read_data)
    s.connect(s.unit.div_dividend, s.dividend.read_data)

    s.counter = Register(RegisterInterface(clog2(ncycles + 1), enable=True))
    s.busy = Register(RegisterInterface(1, enable=True), reset_value=0)

    @s.combinational
    def handle_calls():
      # Arguments
      s.div_rdy.v = not s.busy.read_data or s.result_call
      # Results
      s.result_rdy.v = s.busy.read_data and s.counter.read_data == 0
      s.result_quotient.v = s.dividend.read_data
      s.result_rem.v = s.acc.read_data[:s.interface.DataLen]
      # Figure out if we need to negative
      s.negate.write_data.v = s.div_signed and (s.div_divisor[END]
                                                ^ s.div_dividend[END])
      s.negate_rem.write_data.v = s.div_signed and s.div_dividend[END]

    @s.combinational
    def handle_counter():
      s.counter.write_call.v = s.counter.read_data != 0 or s.div_call
      s.counter.write_data.v = 0
      if s.div_call:
        s.counter.write_data.v = ncycles
      else:
        s.counter.write_data.v = s.counter.read_data - 1

    @s.combinational
    def set_div_regs():
      s.acc.write_call.v = s.div_call or s.counter.read_data > 0
      s.dividend.write_call.v = s.div_call or s.counter.read_data > 0

      # Load the values
      s.acc.write_data.v = 0
      s.divisor.write_data.v = 0
      s.divisor.write_data.v = ~s.div_divisor + 1 if (
          s.div_signed and s.div_divisor[END]) else s.div_divisor
      s.dividend.write_data.v = ~s.div_dividend + 1 if (
          s.div_signed and s.div_dividend[END]) else s.div_dividend

      if not s.div_call:
        s.dividend.write_data.v = s.unit.div_dividend_next
        s.acc.write_data.v = s.unit.div_acc_next
        # Special case last cycle
        if s.counter.read_data == 1:
          if s.unit.div_acc_next[AEND]:
            s.acc.write_data.v += s.divisor.read_data
          if s.negate_rem.read_data:  # Last cycle, compliment
            s.acc.write_data.v = ~s.acc.write_data + 1
          # Only if not divided by zero
          if s.negate.read_data and s.divisor.read_data != 0:
            s.dividend.write_data.v = ~s.dividend.write_data + 1

    @s.combinational
    def handle_busy():
      s.busy.write_call.v = s.div_call or s.result_call or s.preempt_call
      s.busy.write_data.v = s.div_call


class HighestBit64(Model):

  def __init__(s):
    s.word = InPort(64)
    s.index = OutPort(6)
    widths = [32, 16, 8, 4, 2, 1]
    s.group = [Wire(width) for width in widths]
    s.upper = [Wire(1) for _ in widths]
    s.source = [Wire(2 * width) for width in widths]

    for i, width in enumerate(widths):
      previous = s.word if i == 0 else s.group[i - 1]
      s.connect(s.index[5 - i], s.upper[i])
      if i == 0:
        s.connect(s.source[i], previous)
      else:
        s.connect_wire(s.source[i], previous)

      @s.combinational
      def narrow(i=i, lo=width, hi=2 * width):
        s.upper[i].v = s.source[i][lo:hi] != 0
        if s.upper[i]:
          s.group[i].v = s.source[i][lo:hi]
        else:
          s.group[i].v = s.source[i][0:lo]


class Radix16Divider(Model):

  def __init__(s, interface):
    UseInterface(s, interface)
    assert s.interface.DataLen == 64
    IDLE, ABSOLUTE, CLASSIFY, ALIGN, DIGIT, SIGN, READY = range(7)
    s.state = Wire(3)
    s.dividend = Wire(64)
    s.divisor = Wire(64)
    s.remainder = Wire(64)
    s.negative_a = Wire(1)
    s.negative_b = Wire(1)
    s.power_of_two = Wire(1)
    s.remaining = Wire(5)
    s.shift = Wire(7)
    s.shift_low = Wire(6)
    s.left_shift = Wire(6)
    s.shifted = Wire(64)
    s.divisor_mask = Wire(64)
    s.diff_bits = Wire(6)
    s.digit_count = Wire(5)
    s.digit_group = Wire(4)
    s.base = Wire(69)
    s.trial = Wire(69)
    s.multiples = [Wire(69) for _ in range(16)]
    s.fits = [Wire(1) for _ in range(17)]
    s.digit = [Wire(4) for _ in range(16)]
    s.partial = [Wire(64) for _ in range(16)]
    s.next_digit = Wire(4)
    s.next_remainder = Wire(64)
    s.equal = Wire(1)

    s.high_a = HighestBit64()
    s.high_b = HighestBit64()
    s.connect(s.high_a.word, s.dividend)
    s.connect(s.high_b.word, s.divisor)
    s.connect(s.result_quotient, s.dividend)
    s.connect(s.result_rem, s.remainder)

    @s.combinational
    def setup():
      s.div_rdy.v = s.state == IDLE or (s.result_rdy and s.result_call)
      s.result_rdy.v = s.state == READY
      s.diff_bits.v = s.high_a.index - s.high_b.index
      s.digit_group.v = s.diff_bits[2:6]
      s.digit_count.v = zext(s.digit_group, 5) + 1
      s.divisor_mask.v = s.divisor - 1
      s.shift_low.v = s.shift[0:6]
      s.left_shift.v = ~s.shift_low + 1
      s.shifted.v = 0 if s.shift[6] else s.dividend >> s.shift_low
      s.base.v = zext(s.divisor, 69)
      s.trial.v = concat(Bits(1, 0), s.remainder, s.dividend[60:64])
      s.equal.v = s.dividend == s.divisor
      s.fits[0].v = 1
      s.fits[16].v = 0
      s.multiples[0].v = 0
      s.multiples[1].v = s.base

    s.differences = [Wire(69) for _ in range(16)]

    for i in range(16):
      if i > 0 and i % 2 == 0:

        @s.combinational
        def even_multiple(i=i, half=i // 2):
          s.multiples[i].v = s.multiples[half] << 1

      @s.combinational
      def difference(i=i):
        s.differences[i].v = s.trial - s.multiples[i]

      if i > 0:

        @s.combinational
        def fits(i=i):
          s.fits[i].v = not s.differences[i][68]

      @s.combinational
      def select(i=i, j=i + 1):
        s.digit[i].v = 0
        s.partial[i].v = 0
        if s.fits[i] and not s.fits[j]:
          s.digit[i].v = i
          s.partial[i].v = s.differences[i][0:64]

    @s.combinational
    def combine():
      s.next_digit.v = 0
      s.next_remainder.v = 0
      for i in range(16):
        s.next_digit.v = s.next_digit | s.digit[i]
        s.next_remainder.v = s.next_remainder | s.partial[i]

    @s.tick_rtl
    def iterate():
      if s.reset:
        s.state.n = IDLE
      elif s.div_call:
        s.dividend.n = s.div_dividend
        s.divisor.n = s.div_divisor
        s.negative_a.n = s.div_signed and s.div_dividend[63]
        s.negative_b.n = s.div_signed and s.div_divisor[63]
        s.state.n = ABSOLUTE
        if s.div_divisor == 0:
          s.dividend.n = ~Bits(64, 0)
          s.remainder.n = s.div_dividend
          s.state.n = READY
      elif s.preempt_call:
        s.state.n = IDLE
      elif s.state == ABSOLUTE:
        if s.negative_a:
          s.dividend.n = ~s.dividend + 1
        if s.negative_b:
          s.divisor.n = ~s.divisor + 1
        s.state.n = CLASSIFY
      elif s.state == CLASSIFY:
        if s.dividend <= s.divisor:
          s.remainder.n = 0 if s.equal else s.dividend
          s.dividend.n = zext(s.equal, 64)
          s.state.n = SIGN
        else:
          s.multiples[3].n = (s.base << 1) + s.base
          s.multiples[5].n = (s.base << 2) + s.base
          s.multiples[7].n = (s.base << 3) - s.base
          s.multiples[9].n = (s.base << 3) + s.base
          s.multiples[11].n = (s.base << 3) + (s.base << 1) + s.base
          s.multiples[13].n = (s.base << 3) + (s.base << 2) + s.base
          s.multiples[15].n = (s.base << 4) - s.base
          s.remaining.n = s.digit_count
          if (s.divisor & s.divisor_mask) == 0:
            s.shift.n = zext(s.high_b.index, 7)
            s.power_of_two.n = 1
          else:
            s.shift.n = zext(s.digit_count, 7) << 2
            s.power_of_two.n = 0
          s.state.n = ALIGN
      elif s.state == ALIGN:
        if s.power_of_two:
          s.remainder.n = s.dividend & s.divisor_mask
          s.dividend.n = s.shifted
          s.state.n = SIGN
        else:
          s.remainder.n = s.shifted
          s.dividend.n = s.dividend << s.left_shift
          s.state.n = DIGIT
      elif s.state == DIGIT:
        s.dividend.n = concat(s.dividend[0:60], s.next_digit)
        s.remainder.n = s.next_remainder
        s.remaining.n = s.remaining - 1
        if s.remaining == 1:
          s.state.n = SIGN
      elif s.state == SIGN:
        if s.negative_a ^ s.negative_b:
          s.dividend.n = ~s.dividend + 1
        if s.negative_a:
          s.remainder.n = ~s.remainder + 1
        s.state.n = READY
      elif s.state == READY and s.result_call:
        s.state.n = IDLE
