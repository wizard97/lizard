from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.mem.rtl.memory_bus import MemMsgType, split_data_port_methods
from lizard.bitutil import clog2nz


class MemoryArbiterInterface(Interface):

  def __init__(s, Addr, Size, Data):
    s.Addr = Addr
    s.Size = Size
    s.Data = Data

    super(MemoryArbiterInterface, s).__init__([
        MethodSpec(
            'recv_load',
            args=None,
            rets={
                'data': s.Data,
            },
            call=True,
            rdy=True,
        ),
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
        MethodSpec(
            'send_load',
            args={
                'addr': s.Addr,
                'size': s.Size,
            },
            rets=None,
            call=True,
            rdy=True,
        ),
    ])


class MemoryArbiter(Model):

  def __init__(s, interface, MemMsg, store_credits=0, split_data_ports=False):
    UseInterface(s, interface)

    if split_data_ports:
      assert store_credits > 0
      s.require(*split_data_port_methods(MemMsg))
      s.add_credits(store_credits, split_data_ports=True)
      return

    s.require(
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

    if store_credits:
      s.add_credits(store_credits)
      return

    s.store_in_flight = Register(RegisterInterface(Bits(1)))
    s.store_in_flight_after_recv = Wire(1)

    @s.combinational
    def handle_recv():
      s.recv_load_data.v = s.mb_recv_msg.data
      if s.mb_recv_rdy:
        if s.store_in_flight.read_data:
          s.mb_recv_call.v = 1
          s.recv_load_rdy.v = 0
          s.store_in_flight_after_recv.v = 0
        else:
          s.mb_recv_call.v = s.recv_load_call
          s.recv_load_rdy.v = 1
          s.store_in_flight_after_recv.v = 0
      else:
        s.mb_recv_call.v = 0
        s.recv_load_rdy.v = 0
        s.store_in_flight_after_recv.v = s.store_in_flight.read_data

    @s.combinational
    def handle_send_rdy():
      if s.mb_send_rdy:
        s.send_store_rdy.v = 1
        s.send_load_rdy.v = not s.send_store_call
      else:
        s.send_store_rdy.v = 0
        s.send_load_rdy.v = 0

    @s.combinational
    def handle_send(size=s.interface.Size.nbits - 1):
      s.mb_send_msg.v = 0
      if s.send_store_call:
        s.mb_send_call.v = 1
        s.mb_send_msg.type_.v = MemMsgType.WRITE
        s.mb_send_msg.opaque.v = 0
        s.mb_send_msg.addr.v = s.send_store_addr
        # This size will have to be truncated by 1 bit because full for a mem msg
        # is 0. The length field must always be a power of 2 so this works
        s.mb_send_msg.len_.v = s.send_store_size[0:size]
        s.mb_send_msg.data.v = s.send_store_data
        s.store_in_flight.write_data.v = 1
      elif s.send_load_call:
        s.mb_send_call.v = 1
        s.mb_send_msg.type_.v = MemMsgType.READ
        s.mb_send_msg.opaque.v = 0
        s.mb_send_msg.addr.v = s.send_load_addr
        s.mb_send_msg.len_.v = s.send_load_size[0:size]
        s.mb_send_msg.data.v = 0
        s.store_in_flight.write_data.v = 0
      else:
        s.mb_send_call.v = 0
        s.store_in_flight.write_data.v = s.store_in_flight_after_recv

    s.connect(s.store_acks_outstanding_ret, s.store_in_flight_after_recv)


  def add_credits(s, store_credits, split_data_ports=False):
    s.send_load_tag = InPort(2)
    s.recv_load_tag = OutPort(2)
    s.core_turnover = InPort(1)
    s.stores_pending = Wire(clog2nz(store_credits + 1))
    s.store_ack = Wire(1)

    if split_data_ports:
      s.connect_split_bus(store_credits)
    else:
      s.connect_shared_bus(store_credits)

    @s.tick_rtl
    def count_stores():
      if s.reset:
        s.stores_pending.n = 0
      elif s.send_store_call and not s.store_ack:
        s.stores_pending.n = s.stores_pending + 1
      elif s.store_ack and not s.send_store_call:
        s.stores_pending.n = s.stores_pending - 1

  def connect_shared_bus(s, store_credits):
    size = s.interface.Size.nbits - 1

    @s.combinational
    def receive():
      s.recv_load_tag.v = concat(s.mb_recv_msg.test[0], s.mb_recv_msg.opaque)
      s.recv_load_data.v = s.mb_recv_msg.data
      s.store_ack.v = (s.mb_recv_rdy and
                       s.mb_recv_msg.type_ == MemMsgType.WRITE and
                       s.stores_pending != 0)
      s.recv_load_rdy.v = s.mb_recv_rdy and s.mb_recv_msg.type_ == MemMsgType.READ
      s.mb_recv_call.v = s.store_ack or (s.recv_load_rdy and s.recv_load_call)
      s.store_acks_outstanding_ret.v = s.stores_pending != 0 and not (
          s.stores_pending == 1 and s.store_ack)

    @s.combinational
    def send_ready():
      s.send_store_rdy.v = s.mb_send_rdy and (
          s.stores_pending < store_credits or (s.core_turnover and s.store_ack))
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
        s.mb_send_msg.opaque.v = s.send_load_tag[0]
        # Preserve the board bus packing for the second load-tag bit.
        s.mb_send_msg.data[0].v = s.send_load_tag[1]

  def connect_split_bus(s, store_credits):
    size = s.interface.Size.nbits - 1
    s.connect(s.send_load_rdy, s.mb_send_load_rdy)
    s.connect(s.mb_send_load_call, s.send_load_call)
    s.connect(s.mb_send_store_call, s.send_store_call)
    s.connect(s.recv_load_rdy, s.mb_recv_load_rdy)
    s.connect(s.recv_load_data, s.mb_recv_load_msg.data)
    s.connect(s.mb_recv_store_call, s.store_ack)

    @s.combinational
    def receive():
      s.recv_load_tag.v = concat(s.mb_recv_load_msg.test[0],
                                 s.mb_recv_load_msg.opaque)
      s.mb_recv_load_call.v = s.recv_load_rdy and s.recv_load_call
      s.store_ack.v = s.mb_recv_store_rdy and s.stores_pending != 0
      s.store_acks_outstanding_ret.v = s.stores_pending != 0 and not (
          s.stores_pending == 1 and s.store_ack)

    @s.combinational
    def send():
      s.send_store_rdy.v = s.mb_send_store_rdy and (
          s.stores_pending < store_credits or (s.core_turnover and s.store_ack))
      s.mb_send_store_msg.v = 0
      s.mb_send_store_msg.type_.v = MemMsgType.WRITE
      s.mb_send_store_msg.addr.v = s.send_store_addr
      s.mb_send_store_msg.len_.v = s.send_store_size[0:size]
      s.mb_send_store_msg.data.v = s.send_store_data

      s.mb_send_load_msg.v = 0
      s.mb_send_load_msg.type_.v = MemMsgType.READ
      s.mb_send_load_msg.addr.v = s.send_load_addr
      s.mb_send_load_msg.len_.v = s.send_load_size[0:size]
      s.mb_send_load_msg.opaque.v = s.send_load_tag[0]
      # Preserve the board bus packing for the second load-tag bit.
      s.mb_send_load_msg.data[0].v = s.send_load_tag[1]
