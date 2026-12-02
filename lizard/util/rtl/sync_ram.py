from pymtl import *
from lizard.bitutil import clog2nz
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.types import canonicalize_type


class SynchronousRAMInterface(Interface):

  def __init__(s,
               dtype,
               nwords,
               num_read_ports,
               num_write_ports,
               write_forwarding=False):
    s.Addr = Bits(clog2nz(nwords))
    s.Data = canonicalize_type(dtype)
    s.WriteForwarding = write_forwarding
    s.NumWords = nwords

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
                call=False,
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
                args={
                    'addr': s.Addr,
                    'data': s.Data,
                },
                rets=None,
                call=True,
                rdy=False,
                count=num_write_ports),
        ],
        ordering_chains=ordering_chains,
    )


# https://people.ece.cornell.edu/land/courses/ece5760/DE1_SOC/HDL_style_qts_qii51007.pdf
# Thanks Bruce Land, See 12-12
class SynchronousRAM(Model):
  """Sample read addresses on the clock edge and optionally forward writes.

  With write forwarding enabled, a read returns the new value on an
  address collision with a write sampled on the same edge.
  """

  def __init__(s, interface):
    UseInterface(s, interface)
    nwords = s.interface.NumWords
    num_read_ports = len(s.read_result_data)
    num_write_ports = len(s.write_data)
    s.regs = [Wire(s.interface.Data) for _ in range(nwords)]
    if num_read_ports == 1 and num_write_ports == 1:
      s._single_read_write_ports()
    else:
      s._multiple_ports(num_read_ports, num_write_ports)

  def _single_read_write_ports(s):
    # Suppress PyMTL's per-word debug reads so synthesis sees one read port.
    s.vmark_as_bram = True
    s.ram_word = Wire(s.interface.Data)

    @s.tick_rtl
    def access_array():
      if s.write_call[0]:
        s.regs[s.write_addr[0]].n = s.write_data[0]
      s.ram_word.n = s.regs[s.set_read_address_addr[0]]

    if s.interface.WriteForwarding:
      s.forward_hit = Register(RegisterInterface(1), reset_value=0)
      s.forward_data = Register(RegisterInterface(s.interface.Data))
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
