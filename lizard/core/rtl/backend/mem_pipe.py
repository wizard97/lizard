from pymtl import *
from lizard.util.rtl.interface import UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.core.rtl.messages import MemFunc, DispatchMsg, ExecuteMsg, PipelineMsgStatus
from lizard.util.rtl.pipeline_stage import gen_stage, StageInterface, PipelineStageInterface
from lizard.util.rtl.killable_pipeline_wrapper import InputPipelineAdapterInterface, OutputPipelineAdapterInterface, PipelineWrapper
from lizard.util import line_block
from lizard.util.line_block import Divider
from lizard.core.rtl.controlflow import KillType
from lizard.core.rtl.kill_unit import KillDropController, KillDropControllerInterface
from lizard.core.rtl.memoryflow import store_pending_method
from lizard.config.general import *


def MemDataInterface():
  return PipelineStageInterface(None, None)


class MemData(Model):

  def __init__(s, interface):
    UseInterface(s, interface)

    s.require(
        MethodSpec(
            'in_peek',
            args=None,
            rets={
                'msg': DispatchMsg(),
            },
            call=False,
            rdy=True,
        ),
        MethodSpec(
            'in_take',
            args=None,
            rets=None,
            call=True,
            rdy=False,
        ),
        MethodSpec(
            'enter_store_data',
            args={
                'id_': STORE_IDX_NBITS,
                'data': XLEN,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
    )

    s.connect(s.in_take_call, s.in_peek_rdy)
    s.connect(s.enter_store_data_id_, s.in_peek_msg.hdr_store_id)
    s.connect(s.enter_store_data_data, s.in_peek_msg.rs2)
    s.connect(s.enter_store_data_call, s.in_peek_rdy)

  def line_trace(s):
    incoming = s.in_peek_msg.hdr_seq.hex()[2:]
    if not s.in_take_call:
      incoming = ' ' * len(incoming)
    return incoming


def MemRequestInterface():
  return StageInterface(DispatchMsg(), DispatchMsg())


def mem_request_methods(store_forwarding=False):
  return (
      store_pending_method(XLEN, MEM_SIZE_NBITS, STORE_QUEUE_SIZE, store_forwarding),
      MethodSpec(
          'send_load',
          args={
              'addr': XLEN,
              'size': MEM_SIZE_NBITS,
          },
          rets=None,
          call=True,
          rdy=True,
      ),
      MethodSpec(
          'enter_store_address',
          args={
              'id_': STORE_IDX_NBITS,
              'addr': XLEN,
              'size': MEM_SIZE_NBITS,
          },
          rets=None,
          call=True,
          rdy=False,
      ),
      MethodSpec(
          'valid_store_mask',
          args=None,
          rets={
              'mask': STORE_QUEUE_SIZE,
          },
          call=False,
          rdy=False,
      ),
  )


class MemRequestStage(Model):

  def __init__(s, interface, precomputed=False, store_forwarding=False):
    UseInterface(s, interface)

    s.require(*mem_request_methods(store_forwarding))

    # Address generation
    s.imm = Wire(DECODED_IMM_LEN)
    s.connect(s.imm, s.process_in_.imm)
    s.sext_imm = Wire(XLEN)
    s.DEBUG_PC = Wire(XLEN)
    s.connect(s.DEBUG_PC, s.process_in_.hdr_pc)

    @s.combinational
    def handle_sext_imm():
      s.sext_imm.v = sext(s.imm, XLEN)

    s.addr = Wire(XLEN)
    # The memory message is 8 bytes, so this is 3 bits (numbers 1-8)
    s.len = Wire(MEM_SIZE_NBITS)
    # PYMTL_BROKEN
    s.constant_1 = Wire(MEM_SIZE_NBITS)
    s.connect(s.constant_1, 1)
    s.width = Wire(s.process_in_.mem_msg_width.nbits)
    s.connect(s.width, s.process_in_.mem_msg_width)

    @s.combinational
    def compute_addr():
      # The width encoding is:
      # 00: Byte (1)
      # 01: Half word (2)
      # 10: Word (4)
      # 11: Double word (8)
      # so 1 << width will compute that
      s.len.v = s.constant_1 << s.width

    if precomputed:
      s.precomputed_addr = InPort(XLEN)
      s.connect(s.addr, s.precomputed_addr)
    else:

      @s.combinational
      def add_displacement():
        s.addr.v = s.process_in_.rs1 + s.sext_imm

    s.can_send = Wire(1)
    s.connect(s.store_pending_addr, s.addr)
    s.connect(s.store_pending_size, s.len)
    s.connect(s.store_pending_live_mask, s.valid_store_mask_mask)
    s.forward_candidate = Wire(1)
    s.forward_ready = InPort(1) if store_forwarding else Wire(1)
    s.forward_call = OutPort(1) if store_forwarding else Wire(1)
    if store_forwarding:
      s.connect(s.forward_candidate, s.store_pending_forward_valid)
    else:
      s.connect(s.forward_candidate, 0)
      s.connect(s.forward_ready, 0)

    @s.combinational
    def compute_can_send():
      if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD:
        if s.forward_candidate:
          s.can_send.v = s.forward_ready
        else:
          s.can_send.v = not s.store_pending_pending and s.send_load_rdy
      else:
        s.can_send.v = 1

    # Accept a request if the memory bus is ready
    s.connect(s.process_accepted, s.can_send)
    # Send a request if we accepted it and are being called
    s.sending_load = Wire(1)
    s.sending_store = Wire(1)

    @s.combinational
    def compute_sending():
      s.forward_call.v = 0
      if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD:
        s.sending_load.v = s.can_send and s.process_call and not s.forward_candidate
        s.forward_call.v = s.can_send and s.process_call and s.forward_candidate
        s.sending_store.v = 0
      else:
        s.sending_load.v = 0
        s.sending_store.v = s.can_send and s.process_call

    s.connect(s.send_load_call, s.sending_load)
    s.connect(s.enter_store_address_call, s.sending_store)
    s.connect(s.send_load_addr, s.addr)
    s.connect(s.send_load_size, s.len)
    s.connect(s.enter_store_address_id_, s.process_in_.hdr_store_id)
    s.connect(s.enter_store_address_addr, s.addr)
    s.connect(s.enter_store_address_size, s.len)

    s.connect(s.process_out, s.process_in_)

  def line_trace(s):
    return s.process_in_.hdr_seq.hex()[2:]


def MemResponseInterface():
  return StageInterface(DispatchMsg(), ExecuteMsg())


class MemResponseStage(Model):

  def __init__(s, interface):
    UseInterface(s, interface)
    s.require(
        MethodSpec(
            'recv_load',
            args=None,
            rets={
                'data': XLEN,
            },
            call=True,
            rdy=True,
        ))

    s.response_needed = Wire(1)
    s.can_accept = Wire(1)

    @s.combinational
    def compute_accept():
      s.response_needed.v = s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD
      if s.response_needed:
        s.can_accept.v = s.recv_load_rdy
      else:
        s.can_accept.v = 1

    s.connect(s.process_accepted, s.can_accept)
    s.receiving_load = Wire(1)

    @s.combinational
    def compute_receiving_load():
      s.receiving_load.v = s.process_call and s.response_needed

    s.connect(s.recv_load_call, s.receiving_load)

    s.result = Wire(XLEN)
    s.data = Wire(XLEN)
    s.connect(s.data, s.recv_load_data)
    s.data_b = Wire(8)
    s.data_h = Wire(16)
    s.data_w = Wire(32)
    s.data_d = Wire(64)
    # PYMTL_BROKEN
    @s.combinational
    def handle_data_slices():
      s.data_b.v = s.data[0:8]
      s.data_h.v = s.data[0:16]
      s.data_w.v = s.data[0:32]
      s.data_d.v = s.data[0:64]

    @s.combinational
    def compute_result():
      if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_STORE:
        s.result.v = 0
      elif s.process_in_.mem_msg_unsigned:
        if s.process_in_.mem_msg_width == 0:
          s.result.v = zext(s.data_b, XLEN)
        elif s.process_in_.mem_msg_width == 1:
          s.result.v = zext(s.data_h, XLEN)
        else:
          s.result.v = zext(s.data_w, XLEN)
      else:
        if s.process_in_.mem_msg_width == 0:
          s.result.v = sext(s.data_b, XLEN)
        elif s.process_in_.mem_msg_width == 1:
          s.result.v = sext(s.data_h, XLEN)
        elif s.process_in_.mem_msg_width == 2:
          s.result.v = sext(s.data_w, XLEN)
        else:
          s.result.v = sext(s.data_d, XLEN)

    @s.combinational
    def set_process_out():
      s.process_out.v = 0
      s.process_out.hdr.v = s.process_in_.hdr
      s.process_out.result.v = s.result
      s.process_out.rd.v = s.process_in_.rd
      s.process_out.rd_val.v = s.process_in_.rd_val
      s.process_out.areg_d.v = s.process_in_.areg_d

  def line_trace(s):
    return s.process_in_.hdr_seq.hex()[2:]


MemRequest = gen_stage(MemRequestStage)
MemResponse = gen_stage(MemResponseStage)


def MemJointInterface():
  return PipelineStageInterface(ExecuteMsg(), None)


class MemJoint(Model):

  def __init__(s, interface):
    UseInterface(s, interface)
    s.mem_request = MemRequest(MemRequestInterface())
    s.mem_response = MemResponse(MemResponseInterface())
    s.require(
        MethodSpec(
            'recv_load',
            args=None,
            rets={
                'data': XLEN,
            },
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'store_pending',
            args={
                'live_mask': Bits(STORE_QUEUE_SIZE),
                'addr': XLEN,
                'size': MEM_SIZE_NBITS,
            },
            rets={
                'pending': Bits(1),
            },
            call=False,
            rdy=False,
        ),
        MethodSpec(
            'send_load',
            args={
                'addr': XLEN,
                'size': MEM_SIZE_NBITS,
            },
            rets=None,
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'enter_store_address',
            args={
                'id_': STORE_IDX_NBITS,
                'addr': XLEN,
                'size': MEM_SIZE_NBITS,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
        MethodSpec(
            'valid_store_mask',
            args=None,
            rets={
                'mask': STORE_QUEUE_SIZE,
            },
            call=False,
            rdy=False,
        ),
    )
    s.connect_m(s.mem_request.store_pending, s.store_pending)
    s.connect_m(s.mem_request.send_load, s.send_load)
    s.connect_m(s.mem_request.enter_store_address, s.enter_store_address)
    s.connect_m(s.mem_request.valid_store_mask, s.valid_store_mask)
    s.connect_m(s.mem_response.recv_load, s.recv_load)

    # Require the methods of an incoming pipeline stage
    # Name the methods in_peek, in_take
    s.require(*[
        m.variant(name='in_{}'.format(m.name))
        for m in PipelineStageInterface(DispatchMsg(), None).methods.values()
    ])

    s.connect_m(s.mem_request.in_peek, s.in_peek)
    s.connect_m(s.mem_request.in_take, s.in_take)
    s.connect_m(s.mem_response.in_peek, s.mem_request.peek)
    s.connect_m(s.mem_response.in_take, s.mem_request.take)
    s.connect_m(s.peek, s.mem_response.peek)
    s.connect_m(s.take, s.mem_response.take)

  def line_trace(s):
    return line_block.join([
        s.mem_request.line_trace(),
        Divider(' | '),
        s.mem_response.line_trace()
    ])


def BranchMaskInputPipelineAdapterInterface(In):
  return InputPipelineAdapterInterface(In, In, Bits(In.hdr_branch_mask.nbits))


class BranchMaskInputPipelineAdapter(Model):

  def __init__(s, interface):
    UseInterface(s, interface)

    s.connect(s.split_internal_in, s.split_in_)
    s.connect(s.split_kill_data, s.split_in_.hdr_branch_mask)


def BranchMaskOutputPipelineAdapterInterface(Out):
  return OutputPipelineAdapterInterface(Out, Bits(Out.hdr_branch_mask.nbits),
                                        Out)


class BranchMaskOutputPipelineAdapter(Model):

  def __init__(s, interface):
    UseInterface(s, interface)

    s.out_temp = Wire(s.interface.Out)
    # PYMTL_BROKEN
    # Use temporary wire to prevent pymtl bug
    @s.combinational
    def compute_out():
      s.out_temp.v = s.fuse_internal_out
      s.out_temp.hdr_branch_mask.v = s.fuse_kill_data

    s.connect(s.fuse_out, s.out_temp)


def MemInputPipelineAdapter():
  return BranchMaskInputPipelineAdapter(
      BranchMaskInputPipelineAdapterInterface(DispatchMsg()))


def MemOutputPipelineAdapter():
  return BranchMaskOutputPipelineAdapter(
      BranchMaskOutputPipelineAdapterInterface(ExecuteMsg()))


def MemDropController():
  return KillDropController(KillDropControllerInterface(MAX_SPEC_DEPTH))


def MemInterface():
  return PipelineStageInterface(ExecuteMsg(), KillType(MAX_SPEC_DEPTH))


def Mem(interface):

  def internal_pipeline():
    return MemJoint(MemJointInterface())

  return PipelineWrapper(interface, 2, MemInputPipelineAdapter,
                         internal_pipeline, MemOutputPipelineAdapter,
                         MemDropController)


class TaggedMem(Model):

  def __init__(s, interface, slots, address_pipe=False,
               prioritize_store_addresses=False):
    UseInterface(s, interface)
    store_forwarding = bool(STORE_FORWARD_RAM_BITS)
    s.require(*mem_request_methods(store_forwarding))
    s.require(
        MethodSpec('in_peek', args=None, rets={'msg': DispatchMsg()},
                   call=False, rdy=True),
        MethodSpec('in_take', args=None, rets=None, call=True, rdy=False),
        MethodSpec('recv_load', args=None, rets={'data': XLEN},
                   call=True, rdy=True))
    if EARLY_LOAD_WAKEUP:
      s.require(
          MethodSpec(
              'wake_load_next',
              args={'tag': PREG_IDX_NBITS},
              rets=None,
              call=True,
              rdy=False))
    slot_bits = clog2(max(2, slots))
    s.send_tag = OutPort(2)
    s.live_loads = OutPort(3)
    s.recv_tag = InPort(2)
    s.core_turnover = InPort(1)
    s.request = MemRequestStage(MemRequestInterface(), address_pipe,
                                store_forwarding)
    s.format = MemResponseStage(MemResponseInterface())
    s.issue_msg = Wire(DispatchMsg())
    s.issue_rdy = Wire(1)
    s.issue_take = Wire(1)
    s.connect(s.request.process_in_, s.issue_msg)
    if prioritize_store_addresses:
      s.address_seq = OutPort(INST_IDX_NBITS)
      s.connect(s.address_seq, s.issue_msg.hdr_seq)
    s.forward_candidate = Wire(1)
    s.forward_result = Wire(1)
    if store_forwarding:
      s.connect(s.forward_candidate, s.store_pending_forward_valid)
      s.connect(s.forward_result, s.request.forward_call)

      @s.combinational
      def merge_forwarded_result():
        # A live cache reply uses the original writeback slot first.
        s.request.forward_ready.v = s.result_space and not s.load_result
        s.format.recv_load_data.v = (s.store_pending_forward_data
                                    if s.forward_result else s.recv_load_data)
    else:
      s.connect(s.forward_candidate, 0)
      s.connect(s.forward_result, 0)
      s.connect(s.format.recv_load_data, s.recv_load_data)
    s.connect(s.format.recv_load_rdy, 1)
    s.connect(s.format.process_call, 0)
    for method in ('send_load', 'store_pending', 'enter_store_address',
                   'valid_store_mask'):
      s.connect_m(getattr(s.request, method), getattr(s, method))

    s.pending = [Wire(1) for _ in range(slots)]
    s.dead = [Wire(1) for _ in range(slots)]
    s.load_msg = [Wire(DispatchMsg()) for _ in range(slots)]
    s.load_mask = [Wire(MAX_SPEC_DEPTH) for _ in range(slots)]
    s.result = Wire(ExecuteMsg())
    s.result_mask = Wire(MAX_SPEC_DEPTH)
    s.result_valid = Wire(1)
    s.result_space = Wire(1)
    s.incoming_load = Wire(1)
    s.incoming_killed = Wire(1)
    s.receiver_live = Wire(1)
    s.load_result = Wire(1)
    s.tag_found = Wire(1)
    s.selected_tag = Wire(slot_bits)
    s.return_tag = Wire(slot_bits)
    s.format_mask = Wire(MAX_SPEC_DEPTH)
    s.recv_mask = Wire(MAX_SPEC_DEPTH)
    s.recv_msg = Wire(DispatchMsg())
    s.kill_mask = Wire(MAX_SPEC_DEPTH)
    s.clear_mask = Wire(MAX_SPEC_DEPTH)
    s.kill_all = Wire(1)
    s.connect(s.kill_mask, s.kill_notify_msg.kill_mask)
    s.connect(s.clear_mask, s.kill_notify_msg.clear_mask)
    s.connect(s.kill_all, s.kill_notify_msg.force)

    @s.combinational
    def result_and_return():
      s.peek_msg.v = s.result
      s.peek_msg.hdr_branch_mask.v = s.result_mask & ~s.clear_mask
      s.peek_rdy.v = (s.result_valid and not s.kill_all and
                     (s.result_mask & s.kill_mask) == 0)
      s.result_space.v = not s.peek_rdy or s.take_call
      s.return_tag.v = s.recv_tag[0:slot_bits]
      s.recv_msg.v = s.load_msg[s.return_tag]
      s.recv_mask.v = s.load_mask[s.return_tag]
      s.receiver_live.v = (s.pending[s.return_tag] and
                           not s.dead[s.return_tag] and not s.kill_all and
                           (s.recv_mask & s.kill_mask) == 0)
      s.recv_load_call.v = s.recv_load_rdy and (
          not s.receiver_live or s.result_space)
      s.load_result.v = s.recv_load_call and s.receiver_live

    if SPECULATIVE_LOAD_WAKEUP:
      s.cache_load_hint_admit = InPort(1)
      if not address_pipe:
        s.hint_request_valid = InPort(1)
      s.cache_load_hint_valid = InPort(1)
      s.cache_load_hint_tag = InPort(2)
      s.load_hint_valid = OutPort(1)
      s.load_hint_tag = OutPort(PREG_IDX_NBITS)
      s.load_hint_confirmed = OutPort(1)
      s.load_bypass_value = OutPort(XLEN)
      s.hint_transaction = Wire(2)
      s.hint_armed = Wire(1)
      s.forecast_tag = Wire(2)
      s.forecast_slot = Wire(slot_bits)
      s.forecast_msg = Wire(DispatchMsg())
      s.hint_input_valid = Wire(1)
      s.connect(s.hint_input_valid, s.issue_rdy if address_pipe else s.hint_request_valid)
      s.admission_hint = Wire(1)
      s.hint_free_tag = Wire(2)
      s.hint_have_free = Wire(1)
      s.connect(s.load_bypass_value, s.result.result)

      @s.combinational
      def forecast():
        # Use a tag that is already free. A reply retiring this cycle can
        # supply a tag to normal issue, but cannot feed the speculative path.
        s.hint_free_tag.v = 0
        s.hint_have_free.v = 0
        for i in range(slots - 1, -1, -1):
          if not s.pending[i]:
            s.hint_free_tag.v = i
            s.hint_have_free.v = 1

        s.admission_hint.v = (
            s.cache_load_hint_admit and s.hint_have_free and
            s.hint_input_valid and s.incoming_load)
        s.forecast_slot.v = s.cache_load_hint_tag[0:slot_bits]
        s.forecast_msg.v = (s.issue_msg if s.admission_hint else
                            s.load_msg[s.forecast_slot])
        s.forecast_tag.v = (s.hint_free_tag if s.admission_hint else
                            s.cache_load_hint_tag)
        s.load_hint_tag.v = s.forecast_msg.rd
        s.load_hint_valid.v = (
            (s.admission_hint or
             (s.cache_load_hint_valid and s.pending[s.forecast_slot] and
              not s.dead[s.forecast_slot])) and
            s.forecast_msg.rd_val and s.forecast_msg.rd != 0 and
            s.forecast_msg.hdr_status == PipelineMsgStatus.PIPELINE_MSG_STATUS_VALID)

      @s.tick_rtl
      def record_confirmation_tag():
        if s.reset:
          s.hint_armed.n = 0
        else:
          s.hint_armed.n = s.load_hint_valid
          s.hint_transaction.n = s.forecast_tag

      @s.combinational
      def qualify_take():
        # Kill, reply-space and transaction checks stay on the take path.
        # A free tag could only return here if the hinted load was sent.
        s.load_hint_confirmed.v = (
            s.hint_armed and s.load_result and s.recv_tag == s.hint_transaction)

    if EARLY_LOAD_WAKEUP:
      # Use the returning request's metadata directly. The wakeup pulse
      # qualifies the same edge that captures the formatted load value.
      s.connect(s.wake_load_next_tag, s.recv_msg.rd)

      @s.combinational
      def notify_accepted_load():
        s.wake_load_next_call.v = (
            s.load_result and s.recv_msg.rd_val and
            s.recv_msg.hdr_status == PipelineMsgStatus.PIPELINE_MSG_STATUS_VALID)

    @s.combinational
    def find_slot():
      s.live_loads.v = 0
      s.tag_found.v = s.core_turnover and s.recv_load_call
      s.selected_tag.v = s.return_tag
      for i in range(slots - 1, -1, -1):
        if not s.pending[i]:
          s.tag_found.v = 1
          s.selected_tag.v = i
        else:
          s.live_loads.v = s.live_loads + 1
      s.send_tag.v = zext(s.selected_tag, 2)

    @s.combinational
    def issue():
      s.incoming_load.v = s.issue_msg.mem_msg_func == MemFunc.MEM_FUNC_LOAD
      s.incoming_killed.v = s.kill_all or (
          (s.issue_msg.hdr_branch_mask & s.kill_mask) != 0)
      s.request.process_call.v = (
          s.issue_rdy and not s.incoming_killed and
          ((s.incoming_load and (s.tag_found or s.forward_candidate)) or
           (not s.incoming_load and s.result_space and not s.load_result)))
      s.issue_take.v = (s.issue_rdy and
                          (s.incoming_killed or (s.request.process_call and
                                                s.request.process_accepted)))
      if s.load_result:
        s.format.process_in_.v = s.recv_msg
        s.format_mask.v = s.recv_mask
      else:
        s.format.process_in_.v = s.request.process_out
        s.format_mask.v = s.issue_msg.hdr_branch_mask

    @s.tick_rtl
    def buffer():
      if s.reset:
        for i in range(slots):
          s.pending[i].n = 0
          s.dead[i].n = 0
        s.result_valid.n = 0
        s.result_mask.n = 0
      else:
        for i in range(slots):
          if s.send_load_call and s.selected_tag == i:
            s.pending[i].n = 1
            s.dead[i].n = 0
            s.load_mask[i].n = s.issue_msg.hdr_branch_mask & ~s.clear_mask
            s.load_msg[i].n = s.request.process_out
          elif s.pending[i]:
            if s.recv_load_call and s.return_tag == i:
              s.pending[i].n = 0
            s.dead[i].n = (s.dead[i] or s.kill_all or
                           (s.load_mask[i] & s.kill_mask) != 0)
            s.load_mask[i].n = s.load_mask[i] & ~s.clear_mask
        if s.load_result or s.forward_result or s.enter_store_address_call:
          s.result.n = s.format.process_out
          s.result_mask.n = s.format_mask & ~s.clear_mask
          s.result_valid.n = 1
        else:
          s.result_mask.n = s.result_mask & ~s.clear_mask
          if s.result_space:
            s.result_valid.n = 0

    if address_pipe:
      s.address_stage()
    else:
      s.connect(s.issue_msg, s.in_peek_msg)
      s.connect(s.issue_rdy, s.in_peek_rdy)
      s.connect(s.in_take_call, s.issue_take)

  def address_stage(s):
    s.address_entry = Wire(DispatchMsg())
    s.address_valid = Wire(1)
    s.address_mask = Wire(MAX_SPEC_DEPTH)
    s.saved_addr = Wire(XLEN)
    s.displacement = Wire(DECODED_IMM_LEN)
    s.next_addr = Wire(XLEN)
    s.address_space = Wire(1)
    s.address_killed = Wire(1)
    s.connect_wire(s.issue_rdy, s.address_valid)
    s.connect(s.request.precomputed_addr, s.saved_addr)
    s.connect(s.displacement, s.in_peek_msg.imm)

    @s.combinational
    def address_input():
      s.issue_msg.v = s.address_entry
      s.issue_msg.hdr_branch_mask.v = s.address_mask
      s.next_addr.v = s.in_peek_msg.rs1 + sext(s.displacement, XLEN)
      s.address_killed.v = s.kill_all or (
          (s.in_peek_msg.hdr_branch_mask & s.kill_mask) != 0)
      s.address_space.v = not s.address_valid or s.issue_take
      s.in_take_call.v = s.in_peek_rdy and (s.address_killed or s.address_space)

    @s.tick_rtl
    def register_address():
      if s.reset:
        s.address_valid.n = 0
        s.address_mask.n = 0
      elif s.address_space and s.in_peek_rdy and not s.address_killed:
        s.address_valid.n = 1
        s.address_entry.n = s.in_peek_msg
        s.address_mask.n = s.in_peek_msg.hdr_branch_mask & ~s.clear_mask
        s.saved_addr.n = s.next_addr
      else:
        s.address_mask.n = s.address_mask & ~s.clear_mask
        if s.issue_take:
          s.address_valid.n = 0

  def line_trace(s):
    return s.in_peek_msg.hdr_seq.hex()[2:]
