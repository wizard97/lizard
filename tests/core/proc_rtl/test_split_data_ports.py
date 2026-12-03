from pymtl import Bits, SimulationTool

from lizard.core.rtl.memory_arbiter import MemoryArbiter, MemoryArbiterInterface
from lizard.mem.rtl.memory_bus import MemMsg, MemMsgType
from lizard.mem.rtl.shared_data_port import SharedDataPort


def test_split_data_ports():
  messages = MemMsg(1, 2, 64, 8)
  dut = MemoryArbiter(
      MemoryArbiterInterface(Bits(64), Bits(4), Bits(64)), messages,
      store_credits=1, split_data_ports=True)
  dut.elaborate()
  sim = SimulationTool(dut)
  sim.reset()

  dut.mb_send_load_rdy.v = 1
  dut.mb_send_store_rdy.v = 0
  dut.send_load_size.v = 8
  dut.send_load_tag.v = 3
  dut.send_store_size.v = 4
  dut.send_store_data.v = 0x1234
  sim.eval_combinational()
  assert dut.send_load_rdy and not dut.send_store_rdy

  dut.mb_send_store_rdy.v = 1
  dut.send_load_call.v = 1
  dut.send_store_call.v = 1
  sim.eval_combinational()
  assert dut.mb_send_load_call and dut.mb_send_store_call
  assert dut.mb_send_load_msg.type_ == MemMsgType.READ
  assert dut.mb_send_load_msg.len_ == 0
  assert dut.mb_send_load_msg.opaque == 1 and dut.mb_send_load_msg.data == 1
  assert dut.mb_send_store_msg.type_ == MemMsgType.WRITE
  assert dut.mb_send_store_msg.len_ == 4 and dut.mb_send_store_msg.data == 0x1234
  sim.cycle()
  dut.send_load_call.v = 0
  dut.send_store_call.v = 0
  sim.eval_combinational()
  assert dut.store_acks_outstanding_ret and not dut.send_store_rdy

  reply = messages.resp.mk_rd(1, 0, 0x5678)
  reply.test = 1
  dut.mb_recv_load_msg.v = reply
  dut.mb_recv_load_rdy.v = 1
  dut.mb_recv_store_rdy.v = 1
  dut.core_turnover.v = 1
  sim.eval_combinational()
  assert not dut.mb_recv_load_call and dut.mb_recv_store_call
  assert dut.send_store_rdy and not dut.store_acks_outstanding_ret
  assert dut.recv_load_rdy and dut.recv_load_tag == 3
  assert dut.recv_load_data == 0x5678

  dut.recv_load_call.v = 1
  dut.send_store_call.v = 1
  sim.eval_combinational()
  assert dut.mb_recv_load_call and dut.mb_recv_store_call
  sim.cycle()
  dut.send_store_call.v = 0
  dut.mb_recv_store_rdy.v = 0
  sim.eval_combinational()
  assert dut.store_acks_outstanding_ret

  dut.mb_recv_store_rdy.v = 1
  sim.cycle()
  sim.eval_combinational()
  assert not dut.store_acks_outstanding_ret and not dut.mb_recv_store_call


def test_shared_data_port():
  messages = MemMsg(1, 2, 64, 8)
  dut = SharedDataPort(messages)
  dut.elaborate()
  sim = SimulationTool(dut)
  sim.reset()

  dut.mb_send_rdy.v = 1
  dut.mb_send_load_msg.v = messages.req.mk_rd(1, 0x1000, 0)
  dut.mb_send_store_msg.v = messages.req.mk_wr(0, 0x2000, 4, 0x1234)
  dut.mb_send_store_call.v = 1
  sim.eval_combinational()
  assert dut.mb_send_store_rdy and not dut.mb_send_load_rdy
  assert dut.mb_send_call and dut.mb_send_msg == dut.mb_send_store_msg

  dut.mb_send_store_call.v = 0
  dut.mb_send_load_call.v = 1
  sim.eval_combinational()
  assert dut.mb_send_load_rdy
  assert dut.mb_send_call and dut.mb_send_msg == dut.mb_send_load_msg

  dut.mb_recv_rdy.v = 1
  dut.mb_recv_msg.v = messages.resp.mk_wr(0, 0)
  sim.eval_combinational()
  assert dut.mb_recv_store_rdy and not dut.mb_recv_load_rdy
  assert not dut.mb_recv_call
  dut.mb_recv_store_call.v = 1
  sim.eval_combinational()
  assert dut.mb_recv_call

  dut.mb_recv_store_call.v = 0
  dut.mb_recv_msg.v = messages.resp.mk_rd(1, 0, 0x4321)
  sim.eval_combinational()
  assert not dut.mb_recv_store_rdy and dut.mb_recv_load_rdy
  assert dut.mb_recv_load_msg.data == 0x4321 and not dut.mb_recv_call
  dut.mb_recv_load_call.v = 1
  sim.eval_combinational()
  assert dut.mb_recv_call
