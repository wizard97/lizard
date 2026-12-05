from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.core.rtl.controlflow import ControlFlowManager, ControlFlowManagerInterface
from lizard.core.rtl.dataflow import DataFlowManager, DataFlowManagerInterface
from lizard.core.rtl.forwarder import Forwarder
from lizard.core.rtl.memoryflow import MemoryFlowManager, MemoryFlowManagerInterface
from lizard.core.rtl.csr_manager import CSRManager, CSRManagerInterface
from lizard.util.rtl.cam import RandomReplacementCAM, CAMInterface
from lizard.core.rtl.frontend.fetch import Fetch, FetchInterface
from lizard.core.rtl.frontend.branch_predictor import BranchPredictor
from lizard.core.rtl.frontend.pipelined_predictor import PipelinedBranchPredictor
from lizard.core.rtl.frontend.decode import Decode, DecodeInterface
from lizard.core.rtl.backend.rename import Rename, RenameInterface
from lizard.core.rtl.backend.issue_selector import IssueSelector
from lizard.core.rtl.backend.issue import Issue, IssueInterface, IssueInOrder, IssueOutOfOrder, IssueOrderedStores
from lizard.core.rtl.backend.dispatch import ALUReservingDispatch, Dispatch, DispatchInterface
from lizard.core.rtl.backend.pipe_selector import PipeSelector
from lizard.core.rtl.backend.alu import ALU
from lizard.core.rtl.backend.alu_reservation import ALU_RESULT_SLOTS, ReservedALU
from lizard.core.rtl.backend.branch import Branch, BranchInterface
from lizard.core.rtl.backend.csr import CSR, CSRInterface
from lizard.core.rtl.backend.mem_pipe import MemInterface, Mem, MemDataInterface, MemData, TaggedMem
from lizard.core.rtl.backend.m_pipe import MPipe
from lizard.core.rtl.pipeline_arbiter import PipelineArbiter, PipelineArbiterInterface
from lizard.core.rtl.backend.writeback import Writeback, WritebackInterface
from lizard.core.rtl.backend.commit import Commit, CommitInterface
from lizard.core.rtl.messages import ExecuteMsg
from lizard.core.rtl.kill_unit import KillNotifier, RedirectNotifier
from lizard.mem.rtl.memory_bus import split_data_port_methods
from lizard.util import line_block
from lizard.util.line_block import Divider, LineBlock
from lizard.config.general import *


class ProcInterface(Interface):

  def __init__(s):
    super(ProcInterface, s).__init__([])


class Proc(Model):
  """
         FRONTEND          :                      BACKEND
                           :                             |          |-> |   CSR   | -> |           |
  |       |    |        |  :  |        |    |       |    |          |-> |  BRANCH | -> |           |    |        |
  | Fetch | -> | Decode | -:> | Rename | -> | Issue | -> | Dispatch |-> |   ALU   | -> | Writeback | -> | Commit |
  |_______|    |________|  :  |________|    |_______|    |__________|-> | MUL/DIV | -> |___________|    |________|
                           :

  1. Fetch: Fetch the instruction word
  2. Decode: Determine control signals
  3. Rename: Rename any aregs, and allocate a seq number
  4. Issue: Issue instructions out of order and operands become ready
  5. Dispatch: Read pregs from RF (or maybe get from bypass network)
  6. Execute: Obvious
  7. Writeback: Write the result into the pref
  8. Commit: Reorder the instruction in a ROB and retire then when they reach the head
  """

  def __init__(s, interface, MemMsg, split_data_ports=False):
    assert not ALU_ISSUE_TIME_WAKEUP or (NATIVE_CORE and COMPACT_ISSUE), (
        'Issue-time ALU wakeup requires the native compact queues.')
    assert not BUFFERED_LOAD_FORWARDING or (NATIVE_CORE and COMPACT_ISSUE), (
        'Buffered load forwarding requires the native compact queues.')
    assert not split_data_ports or (NATIVE_CORE and STORE_CREDITS), (
        'Split data ports require the native core and store credits.')
    if SPECULATIVE_LOAD_WAKEUP:
      assert split_data_ports and ALU_ISSUE_TIME_WAKEUP and BUFFERED_LOAD_FORWARDING
      s.cache_load_hint_admit = InPort(1)
      s.cache_load_hint_valid = InPort(1)
      s.cache_load_hint_tag = InPort(2)
    UseInterface(s, interface)
    s.require(
        MethodSpec(
            'mb_recv_0',
            args=None,
            rets={'msg': MemMsg.resp},
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'mb_send_0',
            args={'msg': MemMsg.req},
            rets=None,
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'db_recv',
            args=None,
            rets={'msg': Bits(XLEN)},
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'db_send',
            args={'msg': Bits(XLEN)},
            rets=None,
            call=True,
            rdy=True,
        ),
    )
    if split_data_ports:
      data_methods = split_data_port_methods(MemMsg)
    else:
      data_methods = (
          MethodSpec('mb_recv_1', None, {'msg': MemMsg.resp}),
          MethodSpec('mb_send_1', {'msg': MemMsg.req}, None),
      )
    s.require(*data_methods)

    # Dataflow
    DFLOW_NUM_SRC_PORTS = 2
    DFLOW_NUM_DST_PORTS = 1
    DFLOW_NUM_IS_READY_PORTS = 4
    DFLOW_NUM_FORWARD_PORTS = ALU_RESULT_SLOTS + 1 if ALU_ISSUE_TIME_WAKEUP else 1
    s.dflow_interface = DataFlowManagerInterface(
        XLEN, AREG_COUNT, PREG_COUNT, MAX_SPEC_DEPTH, STORE_QUEUE_SIZE,
        DFLOW_NUM_SRC_PORTS, DFLOW_NUM_DST_PORTS, DFLOW_NUM_IS_READY_PORTS,
        DFLOW_NUM_FORWARD_PORTS, issue_time_wakeup=ALU_ISSUE_TIME_WAKEUP,
        buffered_load_forwarding=BUFFERED_LOAD_FORWARDING,
        early_load_wakeup=EARLY_LOAD_WAKEUP)
    s.dflow = DataFlowManager(s.dflow_interface, NATIVE_CORE)
    issue_num_updated_ports = s.dflow_interface.NumUpdatedPorts

    # Control flow
    s.cflow_interface = ControlFlowManagerInterface(
        XLEN, INST_IDX_NBITS, SPEC_IDX_NBITS, SPEC_MASK_NBITS, STORE_IDX_NBITS,
        split_branch_resolution=SPLIT_BRANCH_RESOLUTION)
    if NATIVE_CORE:
      s.cflow = ControlFlowManager(s.cflow_interface, RESET_VECTOR, True)
      s.connect(s.dflow.active_branches, s.cflow.active_branches)
      s.connect(s.dflow.ended_branches, s.cflow.ended_branches)
    else:
      s.cflow = ControlFlowManager(s.cflow_interface, RESET_VECTOR)
    s.connect_m(s.cflow.dflow_get_store_id, s.dflow.get_store_id[0])
    s.connect_m(s.cflow.dflow_snapshot, s.dflow.snapshot)
    s.connect_m(s.cflow.dflow_restore, s.dflow.restore)
    s.connect_m(s.cflow.dflow_free_snapshot, s.dflow.free_snapshot)
    s.connect_m(s.cflow.dflow_rollback, s.dflow.rollback)

    # Memory flow
    s.mflow_interface = MemoryFlowManagerInterface(
        XLEN, MEM_MAX_SIZE, STORE_QUEUE_SIZE, STORE_FORWARD_RAM_BITS)
    prioritize_store_addresses = (
        NATIVE_CORE and COMPACT_ISSUE and PRIORITIZE_STORE_ADDRESSES)
    if STORE_FORWARD_RAM_BITS:
      assert prioritize_store_addresses, (
          "Store forwarding requires native compact issue and ordered stores")
    s.mflow = MemoryFlowManager(
        s.mflow_interface, MemMsg, STORE_CREDITS if NATIVE_CORE else 0,
        seq_nbits=INST_IDX_NBITS if prioritize_store_addresses else 0,
        split_data_ports=split_data_ports)
    if prioritize_store_addresses:
      s.connect(s.mflow.rob_head, s.cflow.get_head_seq)
    if NATIVE_CORE:
      s.core_turnover = InPort(1)
      s.live_loads = OutPort(3)
      s.data_fence_done = InPort(1)
      s.data_fence_request = OutPort(1)
      s.instruction_invalidate = OutPort(1)
      s.retired = OutPort(1)
      if DUAL_RETIRE:
        s.enable_dual_retire = InPort(1)
        s.retired_second = OutPort(1)
        s.retired_second_pc = OutPort(XLEN)
      s.connect(s.mflow.core_turnover, s.core_turnover)
    if split_data_ports:
      for method in data_methods:
        s.connect_m(getattr(s, method.name), getattr(s.mflow, method.name))
    else:
      s.connect_m(s.mb_recv_1, s.mflow.mb_recv)
      s.connect_m(s.mb_send_1, s.mflow.mb_send)

    # Kill notifier
    s.kill_notifier = KillNotifier(s.cflow_interface.KillArgType)
    s.connect_m(s.kill_notifier.check_kill, s.cflow.check_kill)
    s.redirect_notifier = RedirectNotifier(XLEN)
    s.connect_m(s.redirect_notifier.check_redirect, s.cflow.check_redirect)

    # CSR
    s.csr_interface = CSRManagerInterface(3, 5)
    s.csr = CSRManager(s.csr_interface)
    s.connect_m(s.db_recv, s.csr.debug_recv)
    s.connect_m(s.db_send, s.csr.debug_send)

    # BTB
    if NATIVE_CORE and PREDICTOR_MODE != 'baseline':
      direction_bits = 0 if PREDICTOR_MODE == 'fast' else DIRECTION_INDEX_BITS
      target_bits = (LATE_BTB_INDEX_BITS if PREDICTOR_MODE in
                     ('gshare-btb', 'gshare-direct', 'gshare-precompute') else 0)
      s.btb = PipelinedBranchPredictor(
          CAMInterface(XLEN, XLEN), FAST_BTB_INDEX_BITS, direction_bits,
          HISTORY_BITS, RAS_DEPTH, RAS_SNAPSHOT_BITS, HISTORY_CAPTURE_BITS,
          target_bits, FAST_BTB_RAW_INDEX,
          indirect_targets_only=PREDICTOR_MODE == 'gshare-precompute',
          ras_bram=RAS_BRAM, fast_btb_bram=FAST_BTB_BRAM)
    elif NATIVE_CORE:
      s.btb = BranchPredictor(CAMInterface(XLEN, XLEN), BTB_INDEX_BITS,
                              DIRECTION_INDEX_BITS, HISTORY_BITS, RAS_DEPTH,
                              RAS_SNAPSHOT_BITS, HISTORY_CAPTURE_BITS)
    else:
      s.btb = RandomReplacementCAM(CAMInterface(XLEN, XLEN), BTB_SIZE)

    # Fetch
    s.fetch_interface = FetchInterface()
    s.fetch = Fetch(s.fetch_interface, MemMsg, ENABLE_BTB)
    s.connect_m(s.mb_recv_0, s.fetch.mem_recv)
    s.connect_m(s.mb_send_0, s.fetch.mem_send)
    s.connect_m(s.cflow.check_redirect, s.fetch.check_redirect)
    s.connect_m(s.btb.read, s.fetch.btb_read)
    if NATIVE_CORE and FAST_BTB_BRAM:
      s.connect(s.btb.fast_btb_pc, s.fetch.fast_btb_pc)
    if NATIVE_CORE and PERCEPTRON_LOOKAHEAD == 'response':
      s.connect(s.btb.early_direction_valid, s.fetch.early_direction_valid)
      s.connect(s.btb.early_taken_direction, s.fetch.early_taken_direction)
    if NATIVE_CORE and PREDICTOR_MODE != 'baseline':
      for name in ('late_direction_valid', 'late_taken', 'late_target_valid',
                   'late_target', 'late_ras_used'):
        s.connect(getattr(s.fetch, name), getattr(s.btb, name))

    # Decode
    s.decode_interface = DecodeInterface()
    s.decode = Decode(s.decode_interface)
    s.connect_m(s.decode.kill_notify, s.redirect_notifier.kill_notify)
    s.connect_m(s.fetch.peek, s.decode.in_peek)
    s.connect_m(s.fetch.take, s.decode.in_take)

    # Rename
    s.rename_interface = RenameInterface()
    s.rename = Rename(s.rename_interface)
    s.connect_m(s.rename.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.decode.peek, s.rename.in_peek)
    s.connect_m(s.decode.take, s.rename.in_take)
    s.connect_m(s.cflow.register, s.rename.register)
    s.connect_m(s.dflow.get_src[0], s.rename.get_src[0])
    s.connect_m(s.dflow.get_src[1], s.rename.get_src[1])
    s.connect_m(s.dflow.get_dst[0], s.rename.get_dst)
    s.connect_m(s.mflow.register_store, s.rename.mflow_register_store)

    # Split to normal and mem issue queues
    s.issue_selector = IssueSelector()
    s.connect_m(s.issue_selector.in_peek, s.rename.peek)
    s.connect_m(s.issue_selector.in_take, s.rename.take)

    # Issue
    ## Out of Order (OO) Issue
    s.oo_issue_interface = IssueInterface()
    s.oo_issue = Issue(
        s.oo_issue_interface,
        PREG_COUNT,
        NUM_ISSUE_SLOTS,
        issue_num_updated_ports,
        set_ordered=IssueOutOfOrder,
        bypass_ready=False)

    s.connect_m(s.oo_issue.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.issue_selector.normal_peek, s.oo_issue.in_peek)
    s.connect_m(s.issue_selector.normal_take, s.oo_issue.in_take)
    s.connect_m(s.issue_selector.normal_can_take, s.oo_issue.can_take)
    s.connect_m(s.dflow.is_ready[0], s.oo_issue.is_ready[0])
    s.connect_m(s.dflow.is_ready[1], s.oo_issue.is_ready[1])
    s.connect_m(s.dflow.get_updated, s.oo_issue.get_updated)

    ## In Order (IO) Issue (for memory)
    s.io_issue_interface = IssueInterface()
    s.io_issue = Issue(
        s.io_issue_interface,
        PREG_COUNT,
        NUM_MEM_ISSUE_SLOTS,
        num_updated=issue_num_updated_ports,
        set_ordered=IssueOrderedStores,
        bypass_ready=False)
    s.connect_m(s.io_issue.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.issue_selector.mem_peek, s.io_issue.in_peek)
    s.connect_m(s.issue_selector.mem_take, s.io_issue.in_take)
    s.connect_m(s.issue_selector.mem_can_take, s.io_issue.can_take)
    s.connect_m(s.dflow.is_ready[2], s.io_issue.is_ready[0])
    s.connect_m(s.dflow.is_ready[3], s.io_issue.is_ready[1])
    s.connect_m(s.dflow.get_updated, s.io_issue.get_updated)

    # Dispatch
    ## Dispatch OO
    s.oo_dispatch_interface = DispatchInterface()
    if ALU_ISSUE_TIME_WAKEUP:
      s.oo_dispatch = ALUReservingDispatch(s.oo_dispatch_interface)
    else:
      s.oo_dispatch = Dispatch(s.oo_dispatch_interface)
    s.connect_m(s.oo_dispatch.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.oo_issue.peek, s.oo_dispatch.in_peek)
    s.connect_m(s.oo_issue.take, s.oo_dispatch.in_take)
    s.connect_m(s.dflow.read[0], s.oo_dispatch.read[0])
    s.connect_m(s.dflow.read[1], s.oo_dispatch.read[1])

    ## Dispatch IO
    s.io_dispatch_interface = DispatchInterface()
    s.io_dispatch = Dispatch(s.io_dispatch_interface)
    s.connect_m(s.io_dispatch.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.io_issue.peek, s.io_dispatch.in_peek)
    s.connect_m(s.io_issue.take, s.io_dispatch.in_take)
    s.connect_m(s.dflow.read[2], s.io_dispatch.read[0])
    s.connect_m(s.dflow.read[3], s.io_dispatch.read[1])

    # Split
    # Only OO dispatch needs split - IO dispatch goes straight to mem
    s.pipe_selector = PipeSelector()
    s.connect_m(s.pipe_selector.in_peek, s.oo_dispatch.peek)
    s.connect_m(s.pipe_selector.in_take, s.oo_dispatch.take)

    # Execute
    ## ALU
    if ALU_ISSUE_TIME_WAKEUP:
      s.alu = ReservedALU()
      s.connect_m(s.alu.reserve_result, s.oo_dispatch.reserve_result)
      s.connect_m(s.dflow.wake_next, s.alu.wake_next)
      if BUFFERED_LOAD_FORWARDING:
        for port in range(DFLOW_NUM_FORWARD_PORTS):
          s.connect_m(s.dflow.forward[port], s.alu.forward[port])
      else:
        s.connect_m(s.dflow.forward, s.alu.forward)
    else:
      s.alu = ALU()
      s.connect_m(s.dflow.forward[0], s.alu.forward)
    s.connect_m(s.alu.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.alu.in_peek, s.pipe_selector.alu_peek)
    s.connect_m(s.alu.in_take, s.pipe_selector.alu_take)

    ## Branch
    s.branch_interface = BranchInterface()
    s.branch = Branch(s.branch_interface)
    s.connect_m(s.branch.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.cflow.redirect, s.branch.cflow_redirect)
    s.connect_m(s.branch.in_peek, s.pipe_selector.branch_peek)
    s.connect_m(s.branch.in_take, s.pipe_selector.branch_take)
    s.connect_m(s.btb.write, s.branch.btb_write)
    s.branch_conditional = Wire(1)
    s.connect(s.branch_conditional, s.branch.btb_class_conditional)
    if NATIVE_CORE:
      s.connect(s.btb.conditional, s.branch_conditional)
      s.connect(s.btb.read_inst, s.fetch.prediction_inst)
      s.connect(s.btb.read_accept, s.fetch.prediction_accept)
      s.connect(s.btb.write_push, s.branch.ras_hint_push)
      s.connect(s.btb.write_pop, s.branch.ras_hint_pop)
      s.connect(s.btb.branch_redirect, s.cflow.branch_mispredict)
      s.connect(s.btb.commit_redirect, s.cflow.commit_flush)
      if PREDICTOR_MODE == 'gshare-precompute':
        s.connect(s.btb.write_indirect, s.branch.btb_indirect_indirect)

    ## CSR
    s.csr_pipe_interface = CSRInterface()
    s.csr_pipe = CSR(s.csr_pipe_interface)
    s.connect_m(s.csr_pipe.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.csr_pipe.csr_op, s.csr.op)
    s.connect_m(s.csr_pipe.in_peek, s.pipe_selector.csr_peek)
    s.connect_m(s.csr_pipe.in_take, s.pipe_selector.csr_take)

    ## M Pipe
    s.m_pipe = MPipe()
    s.connect_m(s.m_pipe.in_peek, s.pipe_selector.m_pipe_peek)
    s.connect_m(s.m_pipe.in_take, s.pipe_selector.m_pipe_take)
    s.connect_m(s.m_pipe.kill_notify, s.kill_notifier.kill_notify)

    ## Mem
    ### Store Data
    s.mem_data_interface = MemDataInterface()
    s.mem_data = MemData(s.mem_data_interface)
    s.connect_m(s.mem_data.in_peek, s.pipe_selector.mem_data_peek)
    s.connect_m(s.mem_data.in_take, s.pipe_selector.mem_data_take)
    s.connect_m(s.mem_data.enter_store_data, s.mflow.enter_store_data)

    ### Loads and AGU
    if EARLY_LOAD_WAKEUP:
      assert NATIVE_CORE and COMPACT_ISSUE
    s.mem_interface = MemInterface()
    if NATIVE_CORE:
      if prioritize_store_addresses:
        s.mem = TaggedMem(s.mem_interface, LOAD_SLOTS, ADDRESS_PIPE,
                          prioritize_store_addresses=True)
        s.connect(s.mflow.address_seq, s.mem.address_seq)
      else:
        s.mem = TaggedMem(s.mem_interface, LOAD_SLOTS, ADDRESS_PIPE)
      s.connect(s.mflow.send_load_tag, s.mem.send_tag)
      s.connect(s.mem.recv_tag, s.mflow.recv_load_tag)
      s.connect(s.mem.core_turnover, s.core_turnover)
      s.connect(s.live_loads, s.mem.live_loads)
      if EARLY_LOAD_WAKEUP:
        s.connect_m(s.dflow.wake_load_next, s.mem.wake_load_next)
    else:
      s.mem = Mem(s.mem_interface)
    s.connect_m(s.mem.in_peek, s.io_dispatch.peek)
    s.connect_m(s.mem.in_take, s.io_dispatch.take)
    s.connect_m(s.mem.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.mem.store_pending, s.mflow.store_pending)
    s.connect_m(s.mem.send_load, s.mflow.send_load)
    s.connect_m(s.mem.enter_store_address, s.mflow.enter_store_address)
    s.connect_m(s.mem.valid_store_mask, s.dflow.valid_store_mask)
    s.connect_m(s.mem.recv_load, s.mflow.recv_load)

    if SPECULATIVE_LOAD_WAKEUP:
      if not ADDRESS_PIPE:
        s.connect(s.io_dispatch.raw_valid, s.mem.hint_request_valid)
      s.connect(s.cache_load_hint_admit, s.mem.cache_load_hint_admit)
      s.connect(s.cache_load_hint_valid, s.mem.cache_load_hint_valid)
      s.connect(s.cache_load_hint_tag, s.mem.cache_load_hint_tag)
      s.connect(s.mem.load_hint_valid, s.oo_issue.load_hint_valid)
      s.connect(s.mem.load_hint_tag, s.oo_issue.load_hint_tag)
      s.connect(s.mem.load_hint_confirmed, s.oo_dispatch.load_hint_confirmed)
      s.connect(s.oo_issue.remove_hint_src, s.oo_dispatch.load_hint_src)
      s.connect(s.mem.load_bypass_value, s.alu.load_bypass_value)
      s.alu_load_bypass = Wire(2)
      s.connect(s.alu_load_bypass, s.alu.load_bypass_src)

      @s.tick_rtl
      def capture_alu_load_bypass():
        # ReservedALU consumes this dispatch on the very next cycle unless
        # squashed. The LSU's result register supplies the matching operand.
        if s.reset:
          s.alu_load_bypass.n = 0
        elif s.oo_dispatch.in_take_call:
          s.alu_load_bypass.n = s.oo_issue.remove_hint_src
        else:
          s.alu_load_bypass.n = 0

    # Writeback Arbiter
    s.writeback_arbiter_interface = PipelineArbiterInterface(ExecuteMsg())
    s.writeback_arbiter = PipelineArbiter(
        s.writeback_arbiter_interface,
        ['mem', 'alu', 'm_pipe', 'branch', 'csr'], policy=WRITEBACK_POLICY)
    if WRITEBACK_POLICY == 'oldest':
      s.connect_m(s.writeback_arbiter.rob_head, s.cflow.get_head)
    s.connect_m(s.writeback_arbiter.alu_peek, s.alu.peek)
    s.connect_m(s.writeback_arbiter.alu_take, s.alu.take)
    s.connect_m(s.writeback_arbiter.csr_peek, s.csr_pipe.peek)
    s.connect_m(s.writeback_arbiter.csr_take, s.csr_pipe.take)
    s.connect_m(s.writeback_arbiter.branch_peek, s.branch.peek)
    s.connect_m(s.writeback_arbiter.branch_take, s.branch.take)
    if BUFFERED_LOAD_FORWARDING:
      # TaggedMem.peek exposes the registered completion. Reuse the standard
      # forwarding adapter with its execution-stage input tied off.
      s.load_forwarder = Forwarder()
      s.connect(s.load_forwarder.in_forward_call, 0)
      s.connect(s.load_forwarder.in_forward_tag, 0)
      s.connect(s.load_forwarder.in_forward_value, 0)
      s.connect_m(s.load_forwarder.in_peek, s.mem.peek)
      s.connect_m(s.load_forwarder.in_take, s.mem.take)
      s.connect_m(s.dflow.forward[DFLOW_NUM_FORWARD_PORTS],
                  s.load_forwarder.forward)
      s.connect_m(s.writeback_arbiter.mem_peek, s.load_forwarder.peek)
      s.connect_m(s.writeback_arbiter.mem_take, s.load_forwarder.take)
    else:
      s.connect_m(s.writeback_arbiter.mem_peek, s.mem.peek)
      s.connect_m(s.writeback_arbiter.mem_take, s.mem.take)
    s.connect_m(s.writeback_arbiter.m_pipe_peek, s.m_pipe.peek)
    s.connect_m(s.writeback_arbiter.m_pipe_take, s.m_pipe.take)

    # Writeback
    s.writeback_interface = WritebackInterface()
    s.writeback = Writeback(s.writeback_interface)
    s.connect_m(s.writeback.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.writeback_arbiter.peek, s.writeback.in_peek)
    s.connect_m(s.writeback_arbiter.take, s.writeback.in_take)
    s.connect_m(s.writeback.dataflow_write, s.dflow.write[0])

    # Commit
    s.commit_interface = CommitInterface()
    s.commit = Commit(s.commit_interface, ROB_SIZE, s.dflow.ZERO_TAG)
    s.connect_m(s.commit.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.writeback.peek, s.commit.in_peek)
    s.connect_m(s.writeback.take, s.commit.in_take)
    s.connect_m(s.commit.dataflow_commit, s.dflow.commit[0])
    s.connect_m(s.commit.dataflow_free_store_id, s.dflow.free_store_id)
    s.connect_m(s.cflow.commit, s.commit.cflow_commit)
    s.connect_m(s.cflow.get_head, s.commit.cflow_get_head)
    s.connect_m(s.commit.send_store, s.mflow.send_store)
    s.connect_m(s.commit.store_acks_outstanding, s.mflow.store_acks_outstanding)
    s.connect_m(s.commit.store_data_available, s.mflow.store_data_available)
    s.connect_m(s.commit.read_csr, s.csr.read)
    s.connect_m(s.commit.write_csr, s.csr.write)
    s.connect_m(s.commit.btb_clear, s.btb.clear)
    if NATIVE_CORE:
      s.connect(s.commit.fence_done, s.data_fence_done)
      s.connect(s.data_fence_request, s.commit.fence_request)
      s.connect(s.instruction_invalidate, s.commit.btb_clear_call)
      s.connect(s.retired, s.commit.retired)
      if DUAL_RETIRE:
        s.connect(s.commit.second_ready, s.cflow.commit_second_ready)
        s.connect(s.commit.enable_pair, s.enable_dual_retire)
        s.connect(s.cflow.commit_second, s.commit.retired_second)
        s.connect(s.retired_second, s.commit.retired_second)
        s.connect(s.retired_second_pc, s.commit.retired_second_pc)

  def line_trace(s):
    return line_block.join([
        s.fetch.line_trace(),
        Divider(' | '),
        s.decode.line_trace(),
        Divider(' || '),
        s.rename.line_trace(),
        Divider(' | '),
        LineBlock(
            line_block.join([
                'O',
                Divider(': '),
                s.oo_issue.line_trace(),
            ]).normalized().blocks + line_block.join([
                'I',
                Divider(': '),
                s.io_issue.line_trace(),
            ]).normalized().blocks),
        Divider(' | '),
        LineBlock(
            line_block.join([
                s.oo_dispatch.line_trace(),
            ]).normalized().blocks + line_block.join([
                s.io_dispatch.line_trace(),
            ]).normalized().blocks),
        Divider(' |( '),
        LineBlock(
            line_block.join([
                'A',
                Divider(': '),
                s.alu.line_trace(),
                Divider(' '),
                'B',
                Divider(': '),
                s.branch.line_trace(),
                Divider(' '),
                'C',
                Divider(': '),
                s.csr_pipe.line_trace(),
                Divider(' '),
                'd',
                Divider(': '),
                s.mem_data.line_trace(),
                Divider(' '),
                'M',
                Divider(': '),
                s.m_pipe.line_trace(),
            ]).normalized().blocks + line_block.join([
                'm',
                Divider(': '),
                s.mem.line_trace(),
            ]).normalized().blocks),
        Divider(' )| '),
        s.writeback.line_trace(),
        Divider(' | '),
        s.commit.line_trace()
    ])
