from pymtl import SimulationTool

from lizard.core.rtl.frontend.hashed_perceptron import HashedPerceptronPredictor
from lizard.core.rtl.frontend.pipelined_predictor import PredictorRAM


def test_training_prediction_and_clear():
  predictor = HashedPerceptronPredictor(
      PredictorRAM, 4, 5, (0, 2, 4), 4, 2, 23, 4)
  predictor.elaborate()
  sim = SimulationTool(predictor)
  sim.reset()

  predictor.read_pc.v = 0x200
  predictor.train_pc.v = 0x200
  predictor.read_accept.v = 1
  predictor.read_conditional.v = 1
  for _ in range(17):
    sim.cycle()
  assert predictor.valid and not predictor.taken

  predictor.train.v = 1
  predictor.train_taken.v = 1
  for _ in range(12):
    sim.cycle()
  assert predictor.valid and predictor.taken

  predictor.train_taken.v = 0
  for _ in range(12):
    sim.cycle()
  assert predictor.valid and not predictor.taken

  predictor.train.v = 0
  predictor.read_conditional.v = 0
  sim.cycle()
  assert not predictor.valid

  predictor.clear.v = 1
  sim.cycle()
  predictor.clear.v = 0
  predictor.read_conditional.v = 1
  for _ in range(16):
    sim.cycle()
    assert not predictor.valid
  sim.cycle()
  assert predictor.valid and not predictor.taken
