from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.bitutil import clog2
from lizard.core.rtl.messages import DEFAULT_BACKEND_TYPES, PipelineMsgStatus
from lizard.core.rtl.backend.result_reservation import ReserveResultMethod
from lizard.util.rtl.pipeline_stage import gen_stage, StageInterface, DropControllerInterface, PipelineStageInterface
from lizard.core.rtl.kill_unit import PipelineKillDropController
from lizard.core.rtl.controlflow import KillType
from lizard.config.general import *


def DispatchInterface(types=DEFAULT_BACKEND_TYPES):
  return StageInterface(types.issue(), types.dispatch())


class DispatchStage(Model):

  def __init__(s, dispatch_interface):
    UseInterface(s, dispatch_interface)
    preg_nbits = s.interface.In.rs1.nbits
    data_nbits = s.interface.Out.rs1.nbits

    s.require(
        # Methods needed from dflow:
        MethodSpec(
            'read',
            args={'tag': preg_nbits},
            rets={
                'value': data_nbits,
            },
            call=False,
            rdy=False,
            count=2,
        ),)

    s.connect(s.process_accepted, 1)
    s.dispatched_ = Wire(s.interface.Out)
    s.connect(s.process_out, s.dispatched_)

    # connect the register file read
    s.connect(s.read_tag[0], s.process_in_.rs1)
    s.connect(s.read_tag[1], s.process_in_.rs2)

    @s.combinational
    def set_output():
      s.dispatched_.v = 0
      s.dispatched_.hdr.v = s.process_in_.hdr
      if s.process_in_.hdr_status != PipelineMsgStatus.PIPELINE_MSG_STATUS_VALID:
        s.dispatched_.exception_info.v = s.process_in_.exception_info
        # Copy exception info
        s.dispatched_.exception_info.v = s.process_in_.exception_info
      else:
        s.dispatched_.rs1.v = s.read_value[0]
        s.dispatched_.rs1_val.v = s.process_in_.rs1_val
        s.dispatched_.rs2.v = s.read_value[1]
        s.dispatched_.rs2_val.v = s.process_in_.rs2_val
        s.dispatched_.rd.v = s.process_in_.rd
        s.dispatched_.rd_val.v = s.process_in_.rd_val
        s.dispatched_.areg_d.v = s.process_in_.areg_d
        s.dispatched_.execution_data.v = s.process_in_.execution_data

  def line_trace(s):
    return s.process_in_.hdr_seq.hex()[2:]


def DispatchDropController(stage_interface):
  out = stage_interface.Out
  return PipelineKillDropController(
      DropControllerInterface(out, out, KillType(out.hdr_branch_mask.nbits)))


Dispatch = gen_stage(DispatchStage, DispatchDropController,
                     drop_input=True, drop_from_stage=True)


class ResultReservingDispatch(Model):
  """Notify the execution pipe of incoming work to enable early wakeup.

  The operation class is selected at elaboration. A live, valid instruction
  of that class can dispatch when reserve_result.rdy is high. On the same
  cycle it takes the instruction, dispatch calls reserve_result(tag, dst_valid).
  This lets the pipe reserve capacity and announce the destination through
  Dataflow before the result is computed, so dependent instructions can
  become ready earlier.
  """

  def __init__(s, dispatch_interface, reservation_op_class):
    issue_msg = dispatch_interface.In
    s.dispatch = Dispatch(dispatch_interface)
    UseInterface(s, s.dispatch.interface)
    s.wrap(s.dispatch, ['in_peek', 'in_take'])
    s.require(*[
        method.variant(name='in_{}'.format(method.name))
        for method in PipelineStageInterface(issue_msg, None).methods.values()
    ])
    s.require(ReserveResultMethod(issue_msg.rd.nbits))
    s.connect_m(s.dispatch.peek, s.peek)
    s.connect_m(s.dispatch.take, s.take)
    s.connect_m(s.dispatch.kill_notify, s.kill_notify)
    s.connect(s.dispatch.in_peek_msg, s.in_peek_msg)
    s.connect(s.in_take_call, s.dispatch.in_take_call)

    s.check = PipelineKillDropController(
        DropControllerInterface(issue_msg, issue_msg, KillType(issue_msg.hdr_branch_mask.nbits)))
    s.connect(s.check.check_in_, s.in_peek_msg)
    s.connect(s.check.check_msg, s.kill_notify_msg)
    s.candidate = Wire(issue_msg)
    s.connect(s.candidate, s.in_peek_msg)
    s.needs_reservation = Wire(1)
    s.connect(s.reserve_result_tag, s.candidate.rd)
    s.connect(s.reserve_result_dst_valid, s.candidate.rd_val)

    @s.combinational
    def admit():
      s.needs_reservation.v = (
          s.check.check_keep and
          s.candidate.hdr_status == PipelineMsgStatus.PIPELINE_MSG_STATUS_VALID and
          s.candidate.op_class == reservation_op_class)
      s.dispatch.in_peek_rdy.v = (
          s.in_peek_rdy and (not s.needs_reservation or s.reserve_result_rdy))
      s.reserve_result_call.v = s.dispatch.in_take_call and s.needs_reservation

  def line_trace(s):
    return s.dispatch.line_trace()
