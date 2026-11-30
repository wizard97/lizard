from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.case_mux import CaseMux, CaseMuxInterface
from lizard.util.rtl.arbiters import ArbiterInterface, PriorityArbiter
from lizard.util.rtl.pipeline_stage import PipelineStageInterface


def PipelineArbiterInterface(OutType):
  return PipelineStageInterface(OutType, None)


class PipelineArbiter(Model):

  def __init__(s, interface, clients, oldest_ready=False):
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

    if oldest_ready:
      s.grant = Wire(ninputs)
      seq_type = Bits(s.interface.MsgType.hdr_seq.nbits)
      seq_field = s.interface.MsgType.bitfields['hdr_seq']
      seq_lo, seq_hi = seq_field.start, seq_field.stop
      s.require(MethodSpec(
          'rob_head', args=None, rets={'seq': seq_type}, call=False, rdy=True))
      s.seq = [Wire(seq_type) for _ in clients]
      s.wrapped = [Wire(1) for _ in clients]
      s.age = [Wire(seq_type.nbits + 1) for _ in clients]
      for i in range(ninputs):

        @s.combinational
        def order_from_head(i=i):
          s.seq[i].v = s.index_peek_msg[i][seq_lo:seq_hi]
          # Indices below the head belong after the wrap. Within each
          # group, the index itself gives the age order.
          s.wrapped[i].v = s.seq[i] < s.rob_head_seq
          s.age[i].v = concat(s.wrapped[i], s.seq[i])

        @s.combinational
        def select_oldest(i=i):
          s.grant[i].v = s.rob_head_rdy and s.index_peek_rdy[i]
          for j in range(ninputs):
            if s.index_peek_rdy[j] and (s.age[j] < s.age[i] or
                                       (j < i and s.age[j] == s.age[i])):
              s.grant[i].v = 0
    else:
      s.arb = PriorityArbiter(ArbiterInterface(ninputs))
      for i in range(ninputs):
        s.connect(s.arb.grant_reqs[i], s.index_peek_rdy[i])

    s.mux = CaseMux(
        CaseMuxInterface(s.interface.MsgType, Bits(ninputs), ninputs),
        [1 << i for i in range(ninputs)])

    for i in range(ninputs):
      s.connect(s.mux.mux_in_[i], s.index_peek_msg[i])
    s.connect(s.mux.mux_default, 0)
    s.connect(s.peek_msg, s.mux.mux_out)

    if oldest_ready:
      s.connect(s.mux.mux_select, s.grant)
      @s.combinational
      def compute_ready():
        s.peek_rdy.v = (s.grant != 0)

      for i in range(ninputs):
        @s.combinational
        def compute_call(i=i):
          s.index_take_call[i].v = s.grant[i] & s.take_call

    else:
      s.connect(s.mux.mux_select, s.arb.grant_grant)
      @s.combinational
      def compute_ready():
        s.peek_rdy.v = (s.arb.grant_grant != 0)

      for i in range(ninputs):
        @s.combinational
        def compute_call(i=i):
          s.index_take_call[i].v = s.arb.grant_grant[i] & s.take_call
