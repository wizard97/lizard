"""Check SRAM target lookup while fetch holds a PC."""

from pymtl import SimulationTool

from lizard.core.rtl.frontend.branch_predictor.bimodal_btb import BimodelBtb


def test_parallel_btb_same_edge_updates_and_invalidation():
  dut = BimodelBtb(4, 23, False, pipelined=True)
  dut.elaborate()
  sim = SimulationTool(dut)
  sim.reset()

  pc, target = 0x200, 0x280
  dut.predict_target_pc.v = pc
  dut.request_fetch_prediction_pc.v = pc
  dut.record_outcome_pc.v = pc
  dut.record_outcome_target.v = target
  dut.record_outcome_call.v = 1
  dut.record_outcome_conditional.v = 1
  dut.record_outcome_taken.v = 1
  sim.cycle()
  assert dut.predict_target_valid and dut.predict_target_target == target

  dut.record_outcome_taken.v = 0
  dut.record_outcome_target.v = 0x300
  sim.cycle()
  assert not dut.predict_target_valid
  assert dut.predict_target_target == target

  dut.record_outcome_taken.v = 1
  dut.record_outcome_target.v = target
  sim.cycle()
  assert dut.predict_target_valid and dut.predict_target_target == target

  dut.record_outcome_call.v = 0
  dut.invalidate_all_call.v = 1
  sim.cycle()
  assert not dut.predict_target_valid
