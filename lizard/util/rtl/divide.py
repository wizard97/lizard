from pymtl import *
from lizard.bitutil import clog2, clog2nz
from lizard.util.rtl.highest_bit import HighestBit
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


class Radix16Divider(Model):
  """Iterative integer long division, four quotient bits per digit.

  DataLen must be a multiple of four and at least eight bits so each
  digit shift has a nonempty dividend slice.

  Convert signed operands to magnitudes and use their highest set bits to
  skip leading zero quotient digits. For each remaining base-16 digit, bring
  down four dividend bits, try divisor multiples 0 through 15 in parallel,
  then keep the largest multiple that fits and its residual. See Peter
  Fenwick, "High-radix Division with Approximate Quotient-digit Estimation",
  section 2, for the general subtractive recurrence.
  https://www.jucs.org/jucs_1_1/high_radix_division_with/Fenwick_P.html

  From the acceptance edge to result-ready, divide by zero takes zero
  additional cycles and returns an all-ones quotient and the input dividend.
  A dividend magnitude less than or equal to the divisor magnitude takes
  three cycles. Other power-of-two divisors take four. The general path
  takes four cycles for magnitude conversion, classification, alignment
  and sign correction, plus one cycle per digit. The bound is
  4 + DataLen / 4 cycles (20 for RV64).
  Signed results truncate toward zero, with the remainder following the
  dividend's sign. Overflow of the signed minimum divided by -1 wraps to
  the signed minimum as required by RISC-V.

  One operation can be in flight. Preempt discards it. A completed result
  stays ready until consumed, and the next operation can be accepted on that
  same edge.
  """

  def __init__(s, interface):
    UseInterface(s, interface)
    data_len = s.interface.DataLen
    digit_bits = 4
    assert data_len >= 2 * digit_bits and data_len % digit_bits == 0, (
        'Radix16Divider requires at least 8 bits and a multiple of 4')
    radix = 1 << digit_bits
    top_digit = data_len - digit_bits
    top_bit = data_len - 1
    index_bits = clog2nz(data_len)
    digit_group_bits = index_bits - 2
    digit_count_bits = clog2nz(data_len // digit_bits + 1)
    shift_bits = index_bits + 1
    trial_bits = data_len + digit_bits + 1
    trial_sign = trial_bits - 1
    # Compute data_len - shift modulo the width of the shift operand.
    left_shift_bias = 1 + data_len % (1 << index_bits)
    IDLE, ABSOLUTE, CLASSIFY, ALIGN, DIGIT, SIGN, READY = range(7)
    s.state = Register(RegisterInterface(3), reset_value=IDLE)
    s.dividend = Register(RegisterInterface(data_len, enable=True))
    s.divisor = Register(RegisterInterface(data_len, enable=True))
    s.remainder = Register(RegisterInterface(data_len, enable=True))
    s.negative_a = Register(RegisterInterface(1, enable=True))
    s.negative_b = Register(RegisterInterface(1, enable=True))
    s.power_of_two = Register(RegisterInterface(1, enable=True))
    s.remaining = Register(RegisterInterface(digit_count_bits, enable=True))
    s.shift = Register(RegisterInterface(shift_bits, enable=True))
    s.shift_low = Wire(index_bits)
    s.left_shift = Wire(index_bits)
    s.shifted = Wire(data_len)
    s.divisor_mask = Wire(data_len)
    s.diff_bits = Wire(index_bits)
    s.digit_count = Wire(digit_count_bits)
    s.digit_group = Wire(digit_group_bits)
    s.base = Wire(trial_bits)
    s.trial = Wire(trial_bits)
    s.multiples = [Wire(trial_bits) for _ in range(radix)]
    s.odd_multiples = [Register(RegisterInterface(trial_bits, enable=True))
                       for _ in range(7)]
    s.prepare_multiples = Wire(1)
    s.fits = [Wire(1) for _ in range(radix + 1)]
    s.digit = [Wire(digit_bits) for _ in range(radix)]
    s.partial = [Wire(data_len) for _ in range(radix)]
    s.next_digit = Wire(digit_bits)
    s.next_remainder = Wire(data_len)
    s.equal = Wire(1)

    s.high_a = HighestBit(data_len)
    s.high_b = HighestBit(data_len)
    s.connect(s.high_a.highest_bit_word, s.dividend.read_data)
    s.connect(s.high_b.highest_bit_word, s.divisor.read_data)
    s.connect(s.result_quotient, s.dividend.read_data)
    s.connect(s.result_rem, s.remainder.read_data)
    for i in range(7):
      s.connect(s.odd_multiples[i].write_call, s.prepare_multiples)

      # PyMTL needs one driver style for all entries of a wire array.
      @s.combinational
      def read_odd_multiple(i=i, digit=3 + 2 * i):
        s.multiples[digit].v = s.odd_multiples[i].read_data

    @s.combinational
    def setup():
      s.result_rdy.v = s.state.read_data == READY
      s.div_rdy.v = s.state.read_data == IDLE or (s.result_rdy and s.result_call)
      s.diff_bits.v = s.high_a.highest_bit_index - s.high_b.highest_bit_index
      s.digit_group.v = s.diff_bits[2:index_bits]
      s.digit_count.v = zext(s.digit_group, digit_count_bits) + 1
      s.divisor_mask.v = s.divisor.read_data - 1
      s.shift_low.v = s.shift.read_data[0:index_bits]
      s.left_shift.v = ~s.shift_low + left_shift_bias
      s.shifted.v = 0 if s.shift.read_data[index_bits] else s.dividend.read_data >> s.shift_low
      s.base.v = zext(s.divisor.read_data, trial_bits)
      s.trial.v = concat(Bits(1, 0), s.remainder.read_data, s.dividend.read_data[top_digit:data_len])
      s.equal.v = s.dividend.read_data == s.divisor.read_data
      s.fits[0].v = 1
      s.fits[radix].v = 0
      s.multiples[0].v = 0
      s.multiples[1].v = s.base

    s.differences = [Wire(trial_bits) for _ in range(radix)]

    for i in range(radix):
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
          s.fits[i].v = not s.differences[i][trial_sign]

      @s.combinational
      def select(i=i, j=i + 1):
        s.digit[i].v = 0
        s.partial[i].v = 0
        if s.fits[i] and not s.fits[j]:
          s.digit[i].v = i
          s.partial[i].v = s.differences[i][0:data_len]

    @s.combinational
    def combine():
      s.next_digit.v = 0
      s.next_remainder.v = 0
      for i in range(radix):
        s.next_digit.v = s.next_digit | s.digit[i]
        s.next_remainder.v = s.next_remainder | s.partial[i]

    @s.combinational
    def divisor_multiples():
      s.odd_multiples[0].write_data.v = (s.base << 1) + s.base
      s.odd_multiples[1].write_data.v = (s.base << 2) + s.base
      s.odd_multiples[2].write_data.v = (s.base << 3) - s.base
      s.odd_multiples[3].write_data.v = (s.base << 3) + s.base
      s.odd_multiples[4].write_data.v = (s.base << 3) + (s.base << 1) + s.base
      s.odd_multiples[5].write_data.v = (s.base << 3) + (s.base << 2) + s.base
      s.odd_multiples[6].write_data.v = (s.base << 4) - s.base

    @s.combinational
    def iterate():
      s.state.write_data.v = s.state.read_data
      s.dividend.write_call.v = 0
      s.divisor.write_call.v = 0
      s.remainder.write_call.v = 0
      s.remaining.write_call.v = 0
      s.shift.write_call.v = 0
      s.power_of_two.write_call.v = 0
      s.negative_a.write_call.v = not s.reset and s.div_call
      s.negative_b.write_call.v = not s.reset and s.div_call
      s.negative_a.write_data.v = s.div_signed and s.div_dividend[top_bit]
      s.negative_b.write_data.v = s.div_signed and s.div_divisor[top_bit]
      s.dividend.write_data.v = 0
      s.divisor.write_data.v = s.div_divisor
      s.remainder.write_data.v = 0
      s.remaining.write_data.v = s.remaining.read_data - 1
      s.shift.write_data.v = zext(s.digit_count, shift_bits) << 2
      s.power_of_two.write_data.v = (s.divisor.read_data & s.divisor_mask) == 0
      s.prepare_multiples.v = 0

      if not s.reset:
        if s.div_call:
          s.dividend.write_call.v = 1
          s.divisor.write_call.v = 1
          s.dividend.write_data.v = s.div_dividend
          s.state.write_data.v = ABSOLUTE
          if s.div_divisor == 0:
            s.dividend.write_data.v = ~Bits(data_len, 0)
            s.remainder.write_call.v = 1
            s.remainder.write_data.v = s.div_dividend
            s.state.write_data.v = READY
        elif s.preempt_call:
          s.state.write_data.v = IDLE
        elif s.state.read_data == ABSOLUTE:
          s.dividend.write_call.v = s.negative_a.read_data
          s.dividend.write_data.v = ~s.dividend.read_data + 1
          s.divisor.write_call.v = s.negative_b.read_data
          s.divisor.write_data.v = ~s.divisor.read_data + 1
          s.state.write_data.v = CLASSIFY
        elif s.state.read_data == CLASSIFY:
          if s.dividend.read_data <= s.divisor.read_data:
            s.remainder.write_call.v = 1
            s.remainder.write_data.v = 0 if s.equal else s.dividend.read_data
            s.dividend.write_call.v = 1
            s.dividend.write_data.v = zext(s.equal, data_len)
            s.state.write_data.v = SIGN
          else:
            s.prepare_multiples.v = 1
            s.remaining.write_call.v = 1
            s.remaining.write_data.v = s.digit_count
            s.shift.write_call.v = 1
            s.power_of_two.write_call.v = 1
            if s.power_of_two.write_data:
              s.shift.write_data.v = zext(s.high_b.highest_bit_index, shift_bits)
            s.state.write_data.v = ALIGN
        elif s.state.read_data == ALIGN:
          s.remainder.write_call.v = 1
          s.dividend.write_call.v = 1
          if s.power_of_two.read_data:
            s.remainder.write_data.v = s.dividend.read_data & s.divisor_mask
            s.dividend.write_data.v = s.shifted
            s.state.write_data.v = SIGN
          else:
            s.remainder.write_data.v = s.shifted
            s.dividend.write_data.v = s.dividend.read_data << s.left_shift
            s.state.write_data.v = DIGIT
        elif s.state.read_data == DIGIT:
          s.dividend.write_call.v = 1
          s.dividend.write_data.v = concat(s.dividend.read_data[0:top_digit], s.next_digit)
          s.remainder.write_call.v = 1
          s.remainder.write_data.v = s.next_remainder
          s.remaining.write_call.v = 1
          if s.remaining.read_data == 1:
            s.state.write_data.v = SIGN
        elif s.state.read_data == SIGN:
          s.dividend.write_call.v = s.negative_a.read_data ^ s.negative_b.read_data
          s.dividend.write_data.v = ~s.dividend.read_data + 1
          s.remainder.write_call.v = s.negative_a.read_data
          s.remainder.write_data.v = ~s.remainder.read_data + 1
          s.state.write_data.v = READY
        elif s.state.read_data == READY and s.result_call:
          s.state.write_data.v = IDLE
