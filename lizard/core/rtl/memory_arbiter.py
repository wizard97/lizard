from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.mem.rtl.memory_bus import MemMsgType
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

  def __init__(s, interface, MemMsg, store_credits):
    assert store_credits > 0
    UseInterface(s, interface)

    s.require(
        MemoryControlSpec(),
        MethodSpec(
            'mb_send',
            args={'msg': MemMsg.req},
            rets=None,
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'mb_recv',
            args=None,
            rets={'msg': MemMsg.resp},
            call=True,
            rdy=True,
        ),
    )

    s.stores_pending = Register(
        RegisterInterface(Bits(clog2nz(store_credits + 1)), enable=True),
        reset_value=0)
    s.store_ack = Wire(1)
    size = s.interface.Size.nbits - 1
    opaque_bits = MemMsg.req.opaque.nbits
    s.send_tag_low = Wire(1)
    s.recv_tag_low = Wire(1)
    s.request_opaque = Wire(opaque_bits)
    s.response_opaque = Wire(opaque_bits)
    s.connect(s.send_tag_low, s.send_load_tag[0])
    s.connect(s.response_opaque, s.mb_recv_msg.opaque)
    if opaque_bits == 1:
      s.connect_wire(s.request_opaque, s.send_tag_low)
      s.connect_wire(s.recv_tag_low, s.response_opaque)
    else:
      s.connect_wire(s.recv_tag_low, s.response_opaque[0])

      @s.combinational
      def pack_opaque():
        s.request_opaque.v = zext(s.send_tag_low, opaque_bits)

    @s.combinational
    def receive():
      s.recv_load_tag.v = concat(s.mb_recv_msg.test[0], s.recv_tag_low)
      s.recv_load_data.v = s.mb_recv_msg.data
      s.store_ack.v = (s.mb_recv_rdy and
                       s.mb_recv_msg.type_ == MemMsgType.WRITE and
                       s.stores_pending.read_data != 0)
      s.recv_load_rdy.v = s.mb_recv_rdy and s.mb_recv_msg.type_ == MemMsgType.READ
      s.mb_recv_call.v = s.store_ack or (s.recv_load_rdy and s.recv_load_call)
      s.store_acks_outstanding_ret.v = s.stores_pending.read_data != 0 and not (
          s.stores_pending.read_data == 1 and s.store_ack)

    @s.combinational
    def send_ready():
      s.send_store_rdy.v = s.mb_send_rdy and (
          s.stores_pending.read_data < store_credits or
          (s.memory_control_turnover and s.store_ack))
      s.send_load_rdy.v = s.mb_send_rdy and not s.send_store_call

    @s.combinational
    def send():
      s.mb_send_msg.v = 0
      s.mb_send_call.v = s.send_store_call or s.send_load_call
      if s.send_store_call:
        s.mb_send_msg.type_.v = MemMsgType.WRITE
        s.mb_send_msg.addr.v = s.send_store_addr
        s.mb_send_msg.len_.v = s.send_store_size[0:size]
        s.mb_send_msg.data.v = s.send_store_data
      elif s.send_load_call:
        s.mb_send_msg.type_.v = MemMsgType.READ
        s.mb_send_msg.addr.v = s.send_load_addr
        s.mb_send_msg.len_.v = s.send_load_size[0:size]
        s.mb_send_msg.opaque.v = s.request_opaque
        # Preserve the board bus packing for the second load-tag bit.
        s.mb_send_msg.data[0].v = s.send_load_tag[1]

    @s.combinational
    def update_store_credits():
      s.stores_pending.write_call.v = s.send_store_call != s.store_ack
      if s.send_store_call:
        s.stores_pending.write_data.v = s.stores_pending.read_data + 1
      else:
        s.stores_pending.write_data.v = s.stores_pending.read_data - 1
