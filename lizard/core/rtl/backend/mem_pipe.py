from pymtl import *
from lizard.util.rtl.interface import IncludeAll, Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.core.rtl.messages import DEFAULT_BACKEND_TYPES, MemFunc
from lizard.util.rtl.pipeline_stage import PipelineStageInterface
from lizard.core.rtl.memory_arbiter import LoadReplySpec, LoadRequestSpec, MemoryControlSpec
from lizard.core.rtl.controlflow import KillType
from lizard.core.rtl.memoryflow import EnterStoreAddressSpec, StorePendingSpec
from lizard.config.general import *


def MemDataInterface():
  return PipelineStageInterface(None, None)


class MemData(Model):

  def __init__(s, interface, types=DEFAULT_BACKEND_TYPES):
    UseInterface(s, interface)

    s.require(
        MethodSpec(
            'in_peek',
            args=None,
            rets={
                'msg': types.dispatch(),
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
                'id_': types.store_nbits,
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


def MemRequestInterface(types=DEFAULT_BACKEND_TYPES, store_forwarding=False):
  args = {'in_': types.dispatch(), 'addr': XLEN, 'tag': Bits(2)}
  rets = {'accepted': Bits(1)}
  if store_forwarding:
    args['forward_ready'] = Bits(1)
    rets['forwarded'] = Bits(1)
  return Interface([
      MethodSpec(
          'process',
          args=args,
          rets=rets,
          call=True,
          rdy=False,
      ),
  ])


def mem_request_methods(types, seq_nbits, store_forwarding):
  return (
      StorePendingSpec(types.store_count, XLEN, DEFAULT_MEM_SIZE_NBITS,
                       seq_nbits, XLEN if store_forwarding else None),
      LoadRequestSpec(XLEN, DEFAULT_MEM_SIZE_NBITS),
      EnterStoreAddressSpec(types.store_nbits, XLEN, DEFAULT_MEM_SIZE_NBITS, seq_nbits),
      MethodSpec(
          'valid_store_mask',
          args=None,
          rets={
              'mask': types.store_count,
          },
          call=False,
          rdy=False,
      ),
  )


class MemRequestStage(Model):

  def __init__(s, interface, seq_nbits=0, types=DEFAULT_BACKEND_TYPES,
               store_forwarding=False):
    UseInterface(s, interface)

    s.require(*mem_request_methods(types, seq_nbits, store_forwarding))
    if seq_nbits:
      s.connect(s.store_pending_seq, s.process_in_.hdr_seq)
      s.connect(s.enter_store_address_seq, s.process_in_.hdr_seq)

    s.len = Wire(DEFAULT_MEM_SIZE_NBITS)
    # PYMTL_BROKEN
    s.constant_1 = Wire(DEFAULT_MEM_SIZE_NBITS)
    s.connect(s.constant_1, 1)
    s.width = Wire(s.process_in_.mem_msg_width.nbits)
    s.connect(s.width, s.process_in_.mem_msg_width)

    @s.combinational
    def compute_size():
      # The width encoding is:
      # 00: Byte (1)
      # 01: Half word (2)
      # 10: Word (4)
      # 11: Double word (8)
      # so 1 << width will compute that
      s.len.v = s.constant_1 << s.width

    s.can_send = Wire(1)
    s.connect(s.store_pending_addr, s.process_addr)
    s.connect(s.store_pending_size, s.len)
    s.connect(s.store_pending_live_mask, s.valid_store_mask_mask)

    # Accept a request if the memory bus is ready
    s.connect(s.process_accepted, s.can_send)
    # Send a request if we accepted it and are being called
    s.sending_load = Wire(1)
    s.sending_store = Wire(1)

    if store_forwarding:
      s.forward_candidate = Wire(1)
      s.forward_ready = Wire(1)
      s.connect(s.forward_candidate, s.store_pending_forward_valid)
      s.connect(s.forward_ready, s.process_forward_ready)

      @s.combinational
      def confirm_forwarding():
        s.process_forwarded.v = (s.process_call and s.can_send and
                                 s.forward_candidate and
                                 s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD)

      @s.combinational
      def compute_can_send():
        if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD:
          if s.forward_candidate:
            s.can_send.v = s.forward_ready
          else:
            s.can_send.v = not s.store_pending_pending and s.send_load_rdy
        else:
          s.can_send.v = 1

      @s.combinational
      def compute_sending():
        if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD:
          s.sending_load.v = s.can_send and s.process_call and not s.forward_candidate
          s.sending_store.v = 0
        else:
          s.sending_load.v = 0
          s.sending_store.v = s.can_send and s.process_call

    else:
      @s.combinational
      def compute_can_send():
        if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD:
          s.can_send.v = not s.store_pending_pending and s.send_load_rdy
        else:
          s.can_send.v = 1

      @s.combinational
      def compute_sending():
        if s.process_in_.mem_msg_func == MemFunc.MEM_FUNC_LOAD:
          s.sending_load.v = s.can_send and s.process_call
          s.sending_store.v = 0
        else:
          s.sending_load.v = 0
          s.sending_store.v = s.can_send and s.process_call

    s.connect(s.send_load_call, s.sending_load)
    s.connect(s.enter_store_address_call, s.sending_store)
    s.connect(s.send_load_addr, s.process_addr)
    s.connect(s.send_load_size, s.len)
    s.connect(s.enter_store_address_id_, s.process_in_.hdr_store_id)
    s.connect(s.enter_store_address_addr, s.process_addr)
    s.connect(s.enter_store_address_size, s.len)

    s.connect(s.send_load_tag, s.process_tag)

  def line_trace(s):
    return s.process_in_.hdr_seq.hex()[2:]


def MemResponseInterface(types=DEFAULT_BACKEND_TYPES):
  return Interface([
      MethodSpec(
          'format',
          args={'in_': types.dispatch(), 'data': XLEN},
          rets={'out': types.execute()},
          call=False,
          rdy=False,
      ),
  ])


class MemResponseStage(Model):

  def __init__(s, interface):
    UseInterface(s, interface)

    s.result = Wire(XLEN)
    s.data = Wire(XLEN)
    s.connect(s.data, s.format_data)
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
      if s.format_in_.mem_msg_func == MemFunc.MEM_FUNC_STORE:
        s.result.v = 0
      elif s.format_in_.mem_msg_unsigned:
        if s.format_in_.mem_msg_width == 0:
          s.result.v = zext(s.data_b, XLEN)
        elif s.format_in_.mem_msg_width == 1:
          s.result.v = zext(s.data_h, XLEN)
        else:
          s.result.v = zext(s.data_w, XLEN)
      else:
        if s.format_in_.mem_msg_width == 0:
          s.result.v = sext(s.data_b, XLEN)
        elif s.format_in_.mem_msg_width == 1:
          s.result.v = sext(s.data_h, XLEN)
        elif s.format_in_.mem_msg_width == 2:
          s.result.v = sext(s.data_w, XLEN)
        else:
          s.result.v = sext(s.data_d, XLEN)

    @s.combinational
    def set_process_out():
      s.format_out.v = 0
      s.format_out.hdr.v = s.format_in_.hdr
      s.format_out.result.v = s.result
      s.format_out.rd.v = s.format_in_.rd
      s.format_out.rd_val.v = s.format_in_.rd_val
      s.format_out.areg_d.v = s.format_in_.areg_d

  def line_trace(s):
    return s.format_in_.hdr_seq.hex()[2:]


def LoadStatusSpec():
  return MethodSpec(
      'load_status',
      args=None,
      rets={'outstanding': Bits(3)},
      call=False,
      rdy=False,
  )


def LsuMemPipeInterface(types=DEFAULT_BACKEND_TYPES):
  return Interface(
      [LoadStatusSpec()],
      bases=[IncludeAll(PipelineStageInterface(types.execute(), KillType(types.spec_nbits)))],
  )


class LsuMemPipe(Model):

  def __init__(s, interface, slots, seq_nbits=0, types=DEFAULT_BACKEND_TYPES,
               store_forwarding=False):
    assert 1 <= slots <= 4
    UseInterface(s, interface)
    s.require(
        MethodSpec('in_peek', args=None, rets={'msg': types.dispatch()},
                   call=False, rdy=True),
        MethodSpec('in_take', args=None, rets=None, call=True, rdy=False),
        LoadReplySpec(XLEN),
        MemoryControlSpec(),
    )
    slot_bits = clog2(max(2, slots))
    s.request = MemRequestStage(MemRequestInterface(types, store_forwarding),
                                seq_nbits, types, store_forwarding)
    s.response = MemResponseStage(MemResponseInterface(types))
    s.issue_msg = Wire(types.dispatch())
    s.issue_rdy = Wire(1)
    s.issue_take = Wire(1)
    s.issue_addr = Wire(XLEN)
    s.connect(s.request.process_in_, s.issue_msg)
    s.connect(s.request.process_addr, s.issue_addr)
    s.wrap(s.request)
    if store_forwarding:
      s.forward_candidate = Wire(1)
      s.forward_result = Wire(1)
      s.connect(s.forward_candidate, s.store_pending_forward_valid)
      s.connect(s.forward_result, s.request.process_forwarded)

      @s.combinational
      def merge_forwarded_result():
        # A live memory reply has first use of the registered result slot.
        s.request.process_forward_ready.v = s.result_space and not s.load_result
        s.response.format_data.v = (s.store_pending_forward_data
                                    if s.forward_result else s.recv_load_data)
    else:
      s.connect(s.response.format_data, s.recv_load_data)

    s.slot_tags = [Wire(slot_bits) for _ in range(slots)]
    for i in range(slots):
      s.connect(s.slot_tags[i], i)
    s.pending = [Wire(1) for _ in range(slots)]
    s.dead = [Wire(1) for _ in range(slots)]
    s.load_msg = [Wire(types.dispatch()) for _ in range(slots)]
    s.load_mask = [Wire(types.spec_nbits) for _ in range(slots)]
    # Keep the slot reads in arrays for selecting a returned tag.
    s.pending_reg = [
        Register(RegisterInterface(Bits(1), enable=True), reset_value=0)
        for _ in range(slots)]
    s.dead_reg = [
        Register(RegisterInterface(Bits(1), enable=True), reset_value=0)
        for _ in range(slots)]
    s.load_msg_reg = [
        Register(RegisterInterface(types.dispatch(), enable=True))
        for _ in range(slots)]
    s.load_mask_reg = [
        Register(RegisterInterface(Bits(types.spec_nbits), enable=True))
        for _ in range(slots)]
    for i in range(slots):
      s.connect(s.pending[i], s.pending_reg[i].read_data)
      s.connect(s.dead[i], s.dead_reg[i].read_data)
      s.connect(s.load_msg[i], s.load_msg_reg[i].read_data)
      s.connect(s.load_mask[i], s.load_mask_reg[i].read_data)

    s.result = Register(RegisterInterface(types.execute(), enable=True))
    s.result_mask = Register(
        RegisterInterface(Bits(types.spec_nbits)), reset_value=0)
    s.result_valid = Register(
        RegisterInterface(Bits(1), enable=True), reset_value=0)
    s.connect(s.result.write_data, s.response.format_out)
    s.result_space = Wire(1)
    s.incoming_load = Wire(1)
    s.incoming_killed = Wire(1)
    s.receiver_live = Wire(1)
    s.load_result = Wire(1)
    s.tag_found = Wire(1)
    s.selected_tag = Wire(slot_bits)
    s.return_tag = Wire(slot_bits)
    s.format_mask = Wire(types.spec_nbits)
    s.recv_mask = Wire(types.spec_nbits)
    s.recv_msg = Wire(types.dispatch())
    s.kill_mask = Wire(types.spec_nbits)
    s.clear_mask = Wire(types.spec_nbits)
    s.kill_all = Wire(1)
    if slots == 1:
      s.connect(s.return_tag, 0)
    else:
      s.connect(s.return_tag, s.recv_load_tag[0:slot_bits])
    s.connect(s.kill_mask, s.kill_notify_msg.kill_mask)
    s.connect(s.clear_mask, s.kill_notify_msg.clear_mask)
    s.connect(s.kill_all, s.kill_notify_msg.force)

    @s.combinational
    def result_and_return():
      s.peek_msg.v = s.result.read_data
      s.peek_msg.hdr_branch_mask.v = s.result_mask.read_data & ~s.clear_mask
      s.peek_rdy.v = (s.result_valid.read_data and not s.kill_all and
                     (s.result_mask.read_data & s.kill_mask) == 0)
      s.result_space.v = not s.peek_rdy or s.take_call
      s.recv_msg.v = s.load_msg[s.return_tag]
      s.recv_mask.v = s.load_mask[s.return_tag]
      s.receiver_live.v = (s.pending[s.return_tag] and
                           not s.dead[s.return_tag] and not s.kill_all and
                           (s.recv_mask & s.kill_mask) == 0)
      s.recv_load_call.v = s.recv_load_rdy and (
          not s.receiver_live or s.result_space)
      s.load_result.v = s.recv_load_call and s.receiver_live

    @s.combinational
    def find_slot():
      s.tag_found.v = s.memory_control_turnover and s.recv_load_call
      s.selected_tag.v = s.return_tag
      for i in range(slots - 1, -1, -1):
        if not s.pending[i]:
          s.tag_found.v = 1
          s.selected_tag.v = s.slot_tags[i]

    @s.combinational
    def set_request_tag():
      s.request.process_tag.v = zext(s.selected_tag, 2)

    s.load_count = [Wire(3) for _ in range(slots + 1)]
    s.connect(s.load_count[0], 0)
    s.connect(s.load_status_outstanding, s.load_count[slots])
    for i in range(slots):

      @s.combinational
      def count_pending(i=i, next_i=i + 1):
        s.load_count[next_i].v = (s.load_count[i] + Bits(3, 1)
                                  if s.pending[i] else s.load_count[i])

    if store_forwarding:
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
          s.response.format_in_.v = s.recv_msg
          s.format_mask.v = s.recv_mask
        else:
          s.response.format_in_.v = s.issue_msg
          s.format_mask.v = s.issue_msg.hdr_branch_mask

    else:
      @s.combinational
      def issue():
        s.incoming_load.v = s.issue_msg.mem_msg_func == MemFunc.MEM_FUNC_LOAD
        s.incoming_killed.v = s.kill_all or (
            (s.issue_msg.hdr_branch_mask & s.kill_mask) != 0)
        s.request.process_call.v = (
            s.issue_rdy and not s.incoming_killed and
            ((s.incoming_load and s.tag_found) or
             (not s.incoming_load and s.result_space and not s.load_result)))
        s.issue_take.v = (s.issue_rdy and
                            (s.incoming_killed or (s.request.process_call and
                                                  s.request.process_accepted)))
        if s.load_result:
          s.response.format_in_.v = s.recv_msg
          s.format_mask.v = s.recv_mask
        else:
          s.response.format_in_.v = s.issue_msg
          s.format_mask.v = s.issue_msg.hdr_branch_mask

    for i in range(slots):
      s.connect(s.load_msg_reg[i].write_data, s.issue_msg)

      @s.combinational
      def update_load_slot(i=i):
        allocate = s.send_load_call and s.selected_tag == s.slot_tags[i]
        drain = (s.pending[i] and s.recv_load_call and
                 s.return_tag == s.slot_tags[i])
        # A new request takes priority when it reuses a returning tag.
        s.pending_reg[i].write_call.v = allocate or drain
        s.pending_reg[i].write_data.v = allocate
        s.dead_reg[i].write_call.v = allocate or s.pending[i]
        s.dead_reg[i].write_data.v = not allocate and (
            s.dead[i] or s.kill_all or (s.load_mask[i] & s.kill_mask) != 0)
        s.load_msg_reg[i].write_call.v = not s.reset and allocate
        s.load_mask_reg[i].write_call.v = not s.reset and (allocate or s.pending[i])
        if allocate:
          s.load_mask_reg[i].write_data.v = s.issue_msg.hdr_branch_mask & ~s.clear_mask
        else:
          s.load_mask_reg[i].write_data.v = s.load_mask[i] & ~s.clear_mask

    if store_forwarding:
      @s.combinational
      def update_result():
        capture = s.load_result or s.forward_result or s.enter_store_address_call
        s.result.write_call.v = not s.reset and capture
        s.result_valid.write_call.v = capture or s.result_space
        s.result_valid.write_data.v = capture
        if capture:
          s.result_mask.write_data.v = s.format_mask & ~s.clear_mask
        else:
          s.result_mask.write_data.v = s.result_mask.read_data & ~s.clear_mask

    else:
      @s.combinational
      def update_result():
        capture = s.load_result or s.enter_store_address_call
        s.result.write_call.v = not s.reset and capture
        s.result_valid.write_call.v = capture or s.result_space
        s.result_valid.write_data.v = capture
        if capture:
          s.result_mask.write_data.v = s.format_mask & ~s.clear_mask
        else:
          s.result_mask.write_data.v = s.result_mask.read_data & ~s.clear_mask

    s.displacement = Wire(DECODED_IMM_LEN)
    s.next_addr = Wire(XLEN)
    s.connect(s.displacement, s.in_peek_msg.imm)

    @s.combinational
    def effective_address():
      s.next_addr.v = s.in_peek_msg.rs1 + sext(s.displacement, XLEN)

    s.connect(s.issue_msg, s.in_peek_msg)
    s.connect(s.issue_rdy, s.in_peek_rdy)
    s.connect(s.in_take_call, s.issue_take)
    s.connect_wire(s.issue_addr, s.next_addr)

  def line_trace(s):
    return s.in_peek_msg.hdr_seq.hex()[2:]
