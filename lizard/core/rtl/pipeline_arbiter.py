from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.case_mux import CaseMux, CaseMuxInterface
from lizard.util.rtl.arbiters import ArbiterInterface, PriorityArbiter
from lizard.util.rtl.pipeline_stage import PipelineStageInterface


def PipelineArbiterInterface(OutType):
  return PipelineStageInterface(OutType, None)


class PipelineArbiter(Model):

  def __init__(s, interface, clients, policy='fixed'):
    UseInterface(s, interface)
    reqs = []
    for client in clients:
      reqs.extend([
          MethodSpec(
              '{}_peek'.format(client),
              args=None,
              rets={
                  'msg': s.interface.MsgType,
              },
              call=False,
              rdy=True,
          ),
          MethodSpec(
              '{}_take'.format(client),
              args=None,
              rets=None,
              call=True,
              rdy=False,
          ),
      ])
    s.require(*reqs)

    ninputs = len(clients)
    s.index_peek_msg = [Wire(s.interface.MsgType) for _ in range(ninputs)]
    s.index_peek_rdy = [Wire(1) for _ in range(ninputs)]
    s.index_take_call = [Wire(1) for _ in range(ninputs)]
    for i, client in enumerate(clients):
      s.connect(s.index_peek_msg[i], getattr(s, '{}_peek'.format(client)).msg)
      s.connect(s.index_peek_rdy[i], getattr(s, '{}_peek'.format(client)).rdy)
      s.connect(getattr(s, '{}_take'.format(client)).call, s.index_take_call[i])

    s.grant = Wire(ninputs)
    if policy == 'oldest':
      seq_type = Bits(s.interface.MsgType.hdr_seq.nbits)
      seq_field = s.interface.MsgType.bitfields['hdr_seq']
      seq_lo, seq_hi = seq_field.start, seq_field.stop
      s.require(MethodSpec(
          'rob_head', args=None, rets={'seq': seq_type}, call=False, rdy=True))
      s.age = [Wire(seq_type) for _ in clients]
      for i in range(ninputs):

        @s.combinational
        def age_since_head(i=i):
          # Slice the packed message explicitly for the PyMTL2 translator.
          s.age[i].v = (s.index_peek_msg[i][seq_lo:seq_hi] - s.rob_head_seq)

        @s.combinational
        def select_oldest(i=i):
          s.grant[i].v = s.rob_head_rdy and s.index_peek_rdy[i]
          for j in range(ninputs):
            if s.index_peek_rdy[j] and (s.age[j] < s.age[i] or
                                       (j < i and s.age[j] == s.age[i])):
              s.grant[i].v = 0
    else:
      assert policy == 'fixed'
      s.arb = PriorityArbiter(ArbiterInterface(ninputs))
      for i in range(ninputs):
        s.connect(s.arb.grant_reqs[i], s.index_peek_rdy[i])
      s.connect(s.grant, s.arb.grant_grant)

    s.mux = CaseMux(
        CaseMuxInterface(s.interface.MsgType, Bits(ninputs), ninputs),
        [1 << i for i in range(ninputs)])

    @s.combinational
    def compute_ready():
      s.peek_rdy.v = (s.grant != 0)

    for i in range(ninputs):

      # call an input if granted and we are being called
      @s.combinational
      def compute_call(i=i):
        s.index_take_call[i].v = s.grant[i] & s.take_call

      s.connect(s.mux.mux_in_[i], s.index_peek_msg[i])

    s.connect(s.mux.mux_default, 0)
    s.connect(s.mux.mux_select, s.grant)
    s.connect(s.peek_msg, s.mux.mux_out)
