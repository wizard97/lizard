from pymtl import *
from tests.context import lizard
from lizard.util.rtl.comparator import CMPFunc, ComparatorInterface, Comparator
from lizard.model.translate import translate


def test_translation():
  translate(Comparator(ComparatorInterface(64)))


def test_padded_comparison():
  # Three slices leave one empty leaf in the comparison tree.
  model = translate(Comparator(ComparatorInterface(19), chunk_bits=8))
  model.elaborate()
  sim = SimulationTool(model)
  sim.reset()
  model.exec_call.v = 1
  model.exec_src0.v = 1 << 18
  model.exec_src1.v = 1 << 18

  model.exec_func.v = CMPFunc.CMP_EQ
  sim.eval_combinational()
  assert model.exec_res

  model.exec_src1.v = 0
  model.exec_func.v = CMPFunc.CMP_LT
  model.exec_unsigned.v = 0
  sim.eval_combinational()
  assert model.exec_res

  model.exec_unsigned.v = 1
  sim.eval_combinational()
  assert not model.exec_res
