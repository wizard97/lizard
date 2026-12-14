"""Synchronous RAM with optional forwarding, read enables and byte masks."""

import attr
from pymtl import *
from lizard.bitutil import clog2nz
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.types import canonicalize_type


@attr.s(frozen=True)
class SynchronousRAMLayout(object):
  """Physical choices for independent synchronous read and write ports.

  lane_bits rounds the stored word up to whole lanes. Words no wider
  than narrow_bits retain their natural width. gate_forward_data enables
  the forwarding register only on writes. None of these choices affect
  method widths, latency, or same-address behavior.
  """

  lane_bits = attr.ib(default=1)
  narrow_bits = attr.ib(default=0)
  gate_forward_data = attr.ib(default=False)

  def __attrs_post_init__(s):
    if s.lane_bits < 1 or s.narrow_bits < 0:
      raise ValueError('Expected a positive lane width and nonnegative narrow width')

  def storage_bits(s, width):
    """Return the physical width for a logical word of width bits."""
    if width <= s.narrow_bits:
      return width
    return ((width + s.lane_bits - 1) // s.lane_bits) * s.lane_bits


class SynchronousRAMInterface(Interface):
  """Define the read and write methods for a synchronous RAM.

  dtype gives the word type or bit width. nwords gives the depth.
  num_read_ports and num_write_ports set independent port counts.
  write_forwarding returns the new word on a read/write collision.
  read_enable gates address sampling. byte_enable adds one mask bit
  per byte. Both require one read and one write port without forwarding.
  inspect adds a simulation-only asynchronous read to a 1R1W memory.
  layout is an optional SynchronousRAMLayout for ungated 1R1W memories
  with whole-word writes. The default keeps the logical word width.
  """

  def __init__(s,
               dtype,
               nwords,
               num_read_ports,
               num_write_ports,
               write_forwarding=False,
               read_enable=False,
               byte_enable=False,
               inspect=False,
               layout=None):
    s.Addr = Bits(clog2nz(nwords))
    s.Data = canonicalize_type(dtype)
    if layout is not None and (
        num_read_ports != 1 or num_write_ports != 1 or read_enable or byte_enable):
      raise ValueError('RAM layout requires ungated 1R1W whole-word access')
    layout = layout or SynchronousRAMLayout()
    s.StorageBits = layout.storage_bits(s.Data.nbits)
    s.GateForwardData = write_forwarding and layout.gate_forward_data
    s.WriteForwarding = write_forwarding
    s.NumWords = nwords
    s.ReadEnable = read_enable
    s.ByteEnable = byte_enable
    if read_enable or byte_enable or inspect:
      assert num_read_ports == num_write_ports == 1
    if read_enable or byte_enable:
      assert not write_forwarding
    write_args = {'addr': s.Addr, 'data': s.Data}
    if byte_enable:
      assert s.Data.nbits % 8 == 0
      write_args['mask'] = s.Data.nbits // 8
    debug = []
    if inspect:
      debug.append(MethodSpec('inspect', args={'index': s.Addr}, rets={'word': s.Data},
                              call=False, rdy=False))

    ordering_chains = [
        s.bypass_chain('write', 'read_result', write_forwarding),
    ]

    super(SynchronousRAMInterface, s).__init__(
        [
            MethodSpec(
                'set_read_address',
                args={
                    'addr': s.Addr,
                },
                call=read_enable,
                rdy=False,
                count=num_read_ports),
            MethodSpec(
                'read_result',
                rets={
                    'data': s.Data,
                },
                call=False,
                rdy=False,
                count=num_read_ports),
            MethodSpec(
                'write',
                args=write_args,
                rets=None,
                call=True,
                rdy=False,
                count=num_write_ports),
        ] + debug,
        ordering_chains=ordering_chains,
    )

  def __str__(s):
    # PyMTL specializes model names using the string form of an interface.
    methods = super(SynchronousRAMInterface, s).__str__()
    if s.StorageBits != s.Data.nbits:
      methods += ' storage_bits={}'.format(s.StorageBits)
    if s.GateForwardData:
      methods += ' gate_forward_data'
    return methods


# https://people.ece.cornell.edu/land/courses/ece5760/DE1_SOC/HDL_style_qts_qii51007.pdf
# Thanks Bruce Land, See 12-12
class SynchronousRAM(Model):
  """Sample read addresses on the clock edge and optionally forward writes.

  interface is a SynchronousRAMInterface describing the word type,
  port counts and optional features. With write forwarding enabled, a read
  returns the new value on a same-edge write to the same address.

  The 1R1W variant also supports gated reads and byte writes. A disabled
  read holds the last output, and a collision returns the old word. These
  modes are mutually exclusive with forwarding. The optional asynchronous
  inspect method is for simulation only.
  """

  def __init__(s, interface):
    UseInterface(s, interface)
    nwords = s.interface.NumWords
    num_read_ports = len(s.read_result_data)
    num_write_ports = len(s.write_data)
    width = interface.Data.nbits
    storage = Bits(interface.StorageBits) if interface.StorageBits != width else interface.Data
    s.regs = [Wire(storage) for _ in range(nwords)]
    if 'inspect' in interface.methods and interface.StorageBits != width:
      @s.combinational
      def inspect_word():
        s.inspect_word.v = s.regs[s.inspect_index][0:width]
    elif 'inspect' in interface.methods:
      @s.combinational
      def inspect_word():
        s.inspect_word.v = s.regs[s.inspect_index]

    if num_read_ports == 1 and num_write_ports == 1:
      s._single_read_write_ports()
    else:
      s._multiple_ports(num_read_ports, num_write_ports)

  def _single_read_write_ports(s):
    # Suppress PyMTL's per-word debug reads so synthesis sees one read port.
    s.vmark_as_bram = True
    s.ram_word = Wire(s.interface.Data)

    if s.interface.ByteEnable or s.interface.ReadEnable:
      s._enabled_ports()
    elif s.interface.StorageBits > s.interface.Data.nbits:
      s._padded_ports()
    else:
      @s.tick_rtl
      def access_array():
        if s.write_call[0]:
          s.regs[s.write_addr[0]].n = s.write_data[0]
        s.ram_word.n = s.regs[s.set_read_address_addr[0]]

    if s.interface.WriteForwarding:
      s.forward_hit = Register(RegisterInterface(1), reset_value=0)
      # A forwarded value can only be observed following a write. Some
      # targets benefit from sharing the RAM's write enable with this register.
      s.forward_data = Register(RegisterInterface(
          s.interface.Data, enable=s.interface.GateForwardData))
      if s.interface.GateForwardData:
        s.connect(s.forward_data.write_call, s.write_call[0])
      s.forwarded_word = Wire(s.interface.Data)
      s.connect(s.forward_data.write_data, s.write_data[0])
      s.connect(s.read_result_data[0], s.forwarded_word)

      @s.combinational
      def forward_write():
        s.forward_hit.write_data.v = (s.write_call[0] and
                                     s.write_addr[0] == s.set_read_address_addr[0])
        s.forwarded_word.v = (s.forward_data.read_data if s.forward_hit.read_data
                              else s.ram_word)
    else:
      s.connect(s.read_result_data[0], s.ram_word)

  def _padded_ports(s):
    # Keep the synchronous read full width. Trim the unused bits after its
    # register so the mapper can see the desired physical RAM geometry.
    width = s.interface.Data.nbits
    padding = s.interface.StorageBits - width
    s.raw_word = Wire(s.interface.StorageBits)

    @s.combinational
    def result():
      s.ram_word.v = s.raw_word[0:width]

    @s.tick_rtl
    def access_padded():
      if s.write_call[0]:
        s.regs[s.write_addr[0]].n = concat(Bits(padding, 0), s.write_data[0])
      s.raw_word.n = s.regs[s.set_read_address_addr[0]]

  def _enabled_ports(s):
    if s.interface.ByteEnable:
      lanes = s.interface.Data.nbits // 8

      @s.tick_rtl
      def write_bytes():
        if s.write_call[0]:
          for b in range(lanes):
            if s.write_mask[0][b]:
              s.regs[s.write_addr[0]][8*b:8*b+8].n = s.write_data[0][8*b:8*b+8]
    else:
      @s.tick_rtl
      def write_word():
        if s.write_call[0]:
          s.regs[s.write_addr[0]].n = s.write_data[0]

    if s.interface.ReadEnable:
      @s.tick_rtl
      def read_enabled():
        if s.set_read_address_call[0]:
          s.ram_word.n = s.regs[s.set_read_address_addr[0]]
    else:
      @s.tick_rtl
      def read_word():
        s.ram_word.n = s.regs[s.set_read_address_addr[0]]

  def _multiple_ports(s, num_read_ports, num_write_ports):
    s.ram_read_data = [Wire(s.interface.Data) for _ in range(num_read_ports)]

    @s.tick_rtl
    def access_array():
      for i in range(num_write_ports):
        if s.write_call[i]:
          s.regs[s.write_addr[i]].n = s.write_data[i]

      for i in range(num_read_ports):
        s.ram_read_data[i].n = s.regs[s.set_read_address_addr[i]]

    if s.interface.WriteForwarding and num_write_ports:
      s.forward_hit = [Register(RegisterInterface(1), reset_value=0)
                       for _ in range(num_read_ports)]
      s.forward_data = [Register(RegisterInterface(s.interface.Data))
                        for _ in range(num_read_ports)]

      @s.combinational
      def forward_writes():
        for i in range(num_read_ports):
          s.forward_hit[i].write_data.v = 0
          s.forward_data[i].write_data.v = s.write_data[0]
          for j in range(num_write_ports):
            if s.write_call[j] and s.write_addr[j] == s.set_read_address_addr[i]:
              s.forward_hit[i].write_data.v = 1
              s.forward_data[i].write_data.v = s.write_data[j]
          s.read_result_data[i].v = (s.forward_data[i].read_data
                                     if s.forward_hit[i].read_data else s.ram_read_data[i])
    else:
      for i in range(num_read_ports):
        s.connect(s.read_result_data[i], s.ram_read_data[i])

  def line_trace(s):
    return ":".join(["{}".format(x) for x in s.regs])
