"""Exercise perceptron requests, training, and warmup."""

from pymtl import SimulationTool

from lizard.core.rtl.frontend.branch_predictor.hashed_perceptron import PipelinedHashedPerceptron


def test_training_prediction_and_clear():
  predictor = PipelinedHashedPerceptron(4, 5, (0, 2, 4), 4, 2, 23, 4)
  predictor.elaborate()
  sim = SimulationTool(predictor)
  sim.reset()

  predictor.request_prediction_pc.v = 0x200
  predictor.train_pc.v = 0x200
  predictor.request_prediction_call.v = 1
  for _ in range(17):
    sim.cycle()
  assert predictor.predict_direction_valid and not predictor.predict_direction_taken

  predictor.train_call.v = 1
  predictor.train_taken.v = 1
  for _ in range(12):
    sim.cycle()
  assert predictor.predict_direction_valid and predictor.predict_direction_taken

  predictor.train_taken.v = 0
  for _ in range(12):
    sim.cycle()
  assert predictor.predict_direction_valid and not predictor.predict_direction_taken

  predictor.train_call.v = 0
  predictor.request_prediction_call.v = 0
  sim.cycle()
  assert not predictor.predict_direction_valid

  predictor.invalidate_all_call.v = 1
  sim.cycle()
  predictor.invalidate_all_call.v = 0
  predictor.request_prediction_call.v = 1
  for _ in range(16):
    sim.cycle()
    assert not predictor.predict_direction_valid
  sim.cycle()
  assert predictor.predict_direction_valid and not predictor.predict_direction_taken


def test_lookahead_uses_the_fetched_pc_then_latches_on_acceptance():
  predictor = PipelinedHashedPerceptron(
      4, 5, (0, 2, 4), 4, 2, 23, 4, lookahead=True)
  predictor.elaborate()
  sim = SimulationTool(predictor)
  sim.reset()

  taken_pc, cold_pc = 0x200, 0x234
  predictor.request_fetch_prediction_pc.v = taken_pc
  for _ in range(17):
    sim.cycle()
  predictor.train_pc.v = taken_pc
  predictor.train_call.v = 1
  predictor.train_taken.v = 1
  for _ in range(12):
    sim.cycle()
  predictor.train_call.v = 0
  sim.cycle()

  # Accept the first lookup while the next PC begins its SRAM read.
  predictor.request_prediction_pc.v = taken_pc
  predictor.request_prediction_call.v = 1
  predictor.request_fetch_prediction_pc.v = cold_pc
  sim.cycle()
  assert predictor.predict_direction_valid and predictor.predict_direction_taken

  predictor.request_prediction_pc.v = cold_pc
  sim.cycle()
  assert predictor.predict_direction_valid and not predictor.predict_direction_taken

  predictor.request_prediction_call.v = 0
  sim.cycle()
  assert not predictor.predict_direction_valid
