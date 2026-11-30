from attr import evolve
from pymtl import *
from tests.context import lizard
from tests.config import test_verilog
from lizard.model.test_model import run_test_state_machine
from lizard.mem.rtl.memory_bus import MemMsg
from lizard.core.rtl.proc import Proc, ProcInterface
from lizard.config.general import CoreProfile, DefaultConfig
from lizard.model.translate import translate


def test_translate():
  translate(Proc(ProcInterface(), MemMsg(8, 2, 64, 8)))



def test_core_layouts_are_independent():
  stock = DefaultConfig(CoreProfile.ASIC_LARGE)
  wide = evolve(
      DefaultConfig(CoreProfile.FPGA_LARGE),
      physical_registers=96,
      speculation_depth=4,
      store_queue_size=16)

  class Cores(Model):

    def __init__(s):
      mem_msg = MemMsg(8, 2, 64, 8)
      s.stock = Proc(ProcInterface(), mem_msg, stock)
      s.wide = Proc(ProcInterface(), mem_msg, wide)

  cores = Cores()
  cores.elaborate()
  for core, expected in ((cores.stock, stock), (cores.wide, wide)):
    renamed = core.oo_issue.in_peek_msg
    assert renamed.rs1.nbits == expected.preg_idx_nbits
    assert renamed.hdr_seq.nbits == expected.inst_idx_nbits
    assert renamed.hdr_store_id.nbits == expected.store_idx_nbits
    assert core.mem.kill_notify_msg.kill_mask.nbits == expected.speculation_depth
    assert core.mem.valid_store_mask_mask.nbits == expected.store_queue_size
    assert len(core.m_pipe.mult.vvms) == expected.multiply_stages

  assert cores.stock.commit.rob.valids_[0].class_name != cores.wide.commit.rob.valids_[0].class_name
