"""Connect tagged LSU loads and committed stores to independent memory ports."""

from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.mem.rtl.memory_bus import MemMsgType, split_data_port_methods
from lizard.bitutil import clog2nz


def LoadRequestSpec(addr, size):
  return MethodSpec(
      'send_load',
      args={'addr': addr, 'size': size, 'tag': Bits(2)},
      rets=None,
      call=True,
      rdy=True,
  )


def LoadReplySpec(data):
  return MethodSpec(
      'recv_load',
      args=None,
      rets={'data': data, 'tag': Bits(2)},
      call=True,
      rdy=True,
  )


def MemoryControlSpec():
  return MethodSpec(
      'memory_control',
      args=None,
      rets={'turnover': Bits(1)},
      call=False,
      rdy=False,
  )


class MemoryArbiterInterface(Interface):

  def __init__(s, Addr, Size, Data):
    s.Addr = Addr
    s.Size = Size
    s.Data = Data

    super(MemoryArbiterInterface, s).__init__([
        LoadReplySpec(s.Data),
        MethodSpec(
            'store_acks_outstanding',
            args=None,
            rets={
                'ret': Bits(1),
            },
            call=False,
            rdy=False,
        ),
        MethodSpec(
            'send_store',
            args={
                'addr': s.Addr,
                'size': s.Size,
                'data': s.Data,
            },
            rets=None,
            call=True,
            rdy=True,
        ),
        LoadRequestSpec(s.Addr, s.Size),
    ])


class MemoryArbiter(Model):
  """Track committed stores until acknowledgment and carry tagged load data."""

  def __init__(s, interface, MemMsg, store_credits):
    assert store_credits > 0
    UseInterface(s, interface)
    s.require(MemoryControlSpec(), *split_data_port_methods(MemMsg))
    s.stores_pending = Register(
        RegisterInterface(Bits(clog2nz(store_credits + 1)), enable=True),
        reset_value=0)
    s.store_ack = Wire(1)

    size = s.interface.Size.nbits - 1
    opaque_bits = MemMsg.req.opaque.nbits
    data_bits = MemMsg.req.data.nbits
    s.send_tag_low = Wire(1)
    s.send_tag_high = Wire(1)
    s.connect(s.send_tag_low, s.send_load_tag[0])
    s.connect(s.send_tag_high, s.send_load_tag[1])
    s.response_test = Wire(MemMsg.resp.test.nbits)
    s.response_opaque = Wire(MemMsg.resp.opaque.nbits)
    s.connect(s.response_test, s.mb_recv_load_msg.test)
    s.connect(s.response_opaque, s.mb_recv_load_msg.opaque)
    s.connect(s.send_load_rdy, s.mb_send_load_rdy)
    s.connect(s.mb_send_load_call, s.send_load_call)
    s.connect(s.mb_send_store_call, s.send_store_call)
    s.connect(s.recv_load_data, s.mb_recv_load_msg.data)

    @s.combinational
    def receive():
      # Carry the second load tag bit in the board's response test field.
      s.recv_load_tag.v = concat(s.response_test[0], s.response_opaque[0])
      s.recv_load_rdy.v = s.mb_recv_load_rdy and s.mb_recv_load_msg.type_ == MemMsgType.READ
      s.mb_recv_load_call.v = s.recv_load_rdy and s.recv_load_call
      s.store_ack.v = s.mb_recv_store_rdy and s.stores_pending.read_data != 0
      s.mb_recv_store_call.v = s.store_ack
      s.store_acks_outstanding_ret.v = s.stores_pending.read_data != 0 and not (
          s.stores_pending.read_data == 1 and s.store_ack)

    @s.combinational
    def send():
      # Reuse a credit on the edge that consumes the prior acknowledgment.
      s.send_store_rdy.v = s.mb_send_store_rdy and (
          s.stores_pending.read_data < store_credits or
          (s.memory_control_turnover and s.store_ack))
      s.mb_send_store_msg.v = 0
      s.mb_send_store_msg.type_.v = MemMsgType.WRITE
      s.mb_send_store_msg.addr.v = s.send_store_addr
      s.mb_send_store_msg.len_.v = s.send_store_size[0:size]
      s.mb_send_store_msg.data.v = s.send_store_data

      s.mb_send_load_msg.v = 0
      s.mb_send_load_msg.type_.v = MemMsgType.READ
      s.mb_send_load_msg.addr.v = s.send_load_addr
      s.mb_send_load_msg.len_.v = s.send_load_size[0:size]
      s.mb_send_load_msg.opaque.v = zext(s.send_tag_low, opaque_bits)
      s.mb_send_load_msg.data.v = zext(s.send_tag_high, data_bits)

    @s.combinational
    def update_store_credits():
      # Simultaneous store issue and acknowledgment leave the count unchanged.
      s.stores_pending.write_call.v = s.send_store_call != s.store_ack
      if s.send_store_call:
        s.stores_pending.write_data.v = s.stores_pending.read_data + 1
      else:
        s.stores_pending.write_data.v = s.stores_pending.read_data - 1
