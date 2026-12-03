from pymtl import *
from lizard.mem.rtl.memory_bus import MemMsgType, split_data_port_methods
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec


class SharedDataPort(Model):
  """Connect a split data port to one legacy read/write memory port."""

  def __init__(s, MemMsg):
    UseInterface(s, Interface(split_data_port_methods(MemMsg)))
    s.require(
        MethodSpec('mb_send', {'msg': MemMsg.req}, None),
        MethodSpec('mb_recv', None, {'msg': MemMsg.resp}),
    )
    s.connect(s.mb_send_store_rdy, s.mb_send_rdy)
    s.connect(s.mb_recv_load_msg, s.mb_recv_msg)

    @s.combinational
    def send():
      # Preserve store priority and accept at most one request per cycle.
      s.mb_send_load_rdy.v = s.mb_send_rdy and not s.mb_send_store_call
      s.mb_send_call.v = s.mb_send_store_call or s.mb_send_load_call
      s.mb_send_msg.v = s.mb_send_load_msg
      if s.mb_send_store_call:
        s.mb_send_msg.v = s.mb_send_store_msg

    @s.combinational
    def receive():
      s.mb_recv_store_rdy.v = s.mb_recv_rdy and s.mb_recv_msg.type_ == MemMsgType.WRITE
      s.mb_recv_load_rdy.v = s.mb_recv_rdy and s.mb_recv_msg.type_ == MemMsgType.READ
      s.mb_recv_call.v = s.mb_recv_store_call or s.mb_recv_load_call
