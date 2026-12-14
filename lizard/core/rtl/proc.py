"""Connect the scalar pipeline and shared core services."""

from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.core.rtl.controlflow import ControlFlowManager, ControlFlowManagerInterface
from lizard.core.rtl.dataflow import DataFlowManager, DataFlowManagerInterface
from lizard.core.rtl.forwarder import Forwarder
from lizard.core.rtl.memoryflow import MemoryFlowManager, MemoryFlowManagerInterface
from lizard.core.rtl.memory_arbiter import MemoryControlSpec
from lizard.core.rtl.csr_manager import CSRManager, CSRManagerInterface
from lizard.core.rtl.frontend.fetch import Fetch, FetchInterface
from lizard.core.rtl.frontend.branch_predictor.config import (
    DirectionPredictorMode, FastBtbIndex, GShareDirectionConfig,
    HashedPerceptronDirectionConfig, JumpTargetScope, LookupStart, PredictorMode,
    RasSnapshotRead, ReturnAddressStackConfig, TargetPredictorConfig)
from lizard.core.rtl.frontend.branch_predictor.pipelined import PipelinedBranchPredictor
from lizard.core.rtl.frontend.branch_predictor.single_cycle import BranchPredictor
from lizard.core.rtl.frontend.decode import Decode, DecodeInterface
from lizard.core.rtl.backend.rename import Rename, RenameInterface
from lizard.core.rtl.backend.issue_selector import IssueSelector
from lizard.core.rtl.backend.issue import Issue, IssueInterface, IssueInOrder, IssueOutOfOrder, IssueOrderedStores
from lizard.core.rtl.backend.dispatch import Dispatch, DispatchInterface, ResultReservingDispatch
from lizard.core.rtl.backend.pipe_selector import PipeSelector
from lizard.core.rtl.messages import OpClass
from lizard.core.rtl.backend.alu import ALU
from lizard.core.rtl.backend.early_wakeup_forwarding_alu import ALU_RESULT_SLOTS, EarlyWakeupForwardingALU
from lizard.core.rtl.backend.branch import Branch, BranchInterface
from lizard.core.rtl.backend.csr import CSR, CSRInterface
from lizard.core.rtl.backend.mem_pipe import LoadStatusSpec, LsuMemPipeInterface, LsuMemPipe, MemDataInterface, MemData
from lizard.core.rtl.backend.m_pipe import MPipe
from lizard.core.rtl.pipeline_arbiter import PipelineArbiter, PipelineArbiterInterface
from lizard.core.rtl.backend.writeback import Writeback, WritebackInterface
from lizard.core.rtl.backend.commit import Commit, CommitInterface, CommitStatusSpec, DataFenceSpec
from lizard.core.rtl.messages import BackendTypes
from lizard.core.rtl.kill_unit import KillNotifier, RedirectNotifier
from lizard.util import line_block
from lizard.util.line_block import Divider, LineBlock
from lizard.config.general import *
from lizard.mem.rtl.memory_bus import split_data_port_methods


class ProcInterface(Interface):

  def __init__(s):
    super(ProcInterface, s).__init__([LoadStatusSpec(), CommitStatusSpec()])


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

  def __init__(s, interface, MemMsg, config=None, ram_layout=None):
    """Build the processor with an optional layout for synchronous predictor RAMs."""
    if config is None:
      config = ProcConfig()
    types = BackendTypes(config)
    UseInterface(s, interface)
    data_methods = split_data_port_methods(MemMsg)
    s.require(*(
        DataFenceSpec(),
        MemoryControlSpec(),
        MethodSpec('invalidate_instructions', args=None, rets=None,
                   call=True, rdy=False),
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
    ) + data_methods + (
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
    ))

    # Dataflow
    DFLOW_NUM_SRC_PORTS = 2
    DFLOW_NUM_DST_PORTS = 1
    DFLOW_NUM_IS_READY_PORTS = 4
    DFLOW_NUM_FORWARD_PORTS = ALU_RESULT_SLOTS + 1 if config.alu_issue_time_wakeup else 1
    s.dflow_interface = DataFlowManagerInterface(
        XLEN, AREG_COUNT, config.physical_registers, config.speculation_depth,
        config.store_queue_size, DFLOW_NUM_SRC_PORTS, DFLOW_NUM_DST_PORTS,
        DFLOW_NUM_IS_READY_PORTS,
        DFLOW_NUM_FORWARD_PORTS, issue_time_wakeup=config.alu_issue_time_wakeup,
        buffered_load_forwarding=config.buffered_load_forwarding)
    s.dflow = DataFlowManager(s.dflow_interface)
    issue_num_updated_ports = s.dflow_interface.NumUpdatedPorts

    # Control flow
    s.cflow_interface = ControlFlowManagerInterface(
        XLEN, config.inst_idx_nbits, config.spec_idx_nbits,
        config.speculation_depth, config.store_idx_nbits,
        split_branch_resolution=config.split_branch_resolution)
    s.cflow = ControlFlowManager(s.cflow_interface, DEFAULT_RESET_VECTOR)
    s.connect_m(s.dflow.branch_state, s.cflow.branch_state)
    s.connect_m(s.cflow.dflow_get_store_id, s.dflow.get_store_id[0])
    s.connect_m(s.cflow.dflow_snapshot, s.dflow.snapshot)
    s.connect_m(s.cflow.dflow_restore, s.dflow.restore)
    s.connect_m(s.cflow.dflow_free_snapshot, s.dflow.free_snapshot)
    s.connect_m(s.cflow.dflow_rollback, s.dflow.rollback)

    # Store priority and forwarding both need the age of each memory access.
    track_store_age = config.prioritize_store_addresses or config.store_forward_ram_bits
    mem_seq_nbits = config.inst_idx_nbits if track_store_age else 0
    s.mflow_interface = MemoryFlowManagerInterface(
        XLEN, DEFAULT_MEM_MAX_SIZE, config.store_queue_size, mem_seq_nbits,
        store_forwarding=bool(config.store_forward_ram_bits))
    s.mflow = MemoryFlowManager(
        s.mflow_interface, MemMsg, config.store_credits,
        forward_ram_bits=config.store_forward_ram_bits,
        forwarding_mode=config.store_forwarding_mode,
        age_ordered_hazards=config.prioritize_store_addresses)
    if mem_seq_nbits:
      s.connect_m(s.mflow.get_head, s.cflow.get_head)
    s.connect_m(s.mflow.memory_control, s.memory_control)
    for method in data_methods:
      s.connect_m(getattr(s, method.name), getattr(s.mflow, method.name))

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
    mode = config.predictor_mode
    pipelined_predictor = mode is not PredictorMode.SINGLE_CYCLE
    hashed_direction = config.direction_predictor is DirectionPredictorMode.HASHED_PERCEPTRON
    assert not hashed_direction or (pipelined_predictor and
                                    mode is not PredictorMode.FAST_BTB and
                                    config.direction_index_bits)
    assert not config.parallel_btb or pipelined_predictor
    assert not config.perceptron_lookahead or (hashed_direction and config.parallel_btb)
    indirect_targets_only = mode is PredictorMode.PIPELINED_PRECOMPUTED_TARGETS
    if pipelined_predictor:
      lookup_start = (LookupStart.FETCH_REQUEST if config.parallel_btb else
                      LookupStart.FETCH_RESPONSE)
      jump_index_bits = config.jump_target_index_bits if (
          indirect_targets_only or
          mode is PredictorMode.PIPELINED_DIRECTION_AND_TARGET) else 0
      target_predictor_config = TargetPredictorConfig(
          fast_index_bits=config.fast_btb_index_bits,
          indexing=FastBtbIndex.RAW_PC if config.fast_btb_raw_index else FastBtbIndex.XOR,
          lookup_start=lookup_start,
          jump_index_bits=jump_index_bits,
          jump_scope=(JumpTargetScope.INDIRECT_ONLY if indirect_targets_only else
                      JumpTargetScope.DIRECT_AND_INDIRECT))
      ras_config = None
      if config.ras_depth:
        ras_config = ReturnAddressStackConfig(
            depth=config.ras_depth,
            snapshot_bits=config.ras_snapshot_bits,
            snapshot_read=(RasSnapshotRead.SYNCHRONOUS if config.ras_bram else
                           RasSnapshotRead.ASYNCHRONOUS))

      direction_predictor_config = None
      if mode is not PredictorMode.FAST_BTB and config.direction_index_bits:
        capture_bits = config.history_capture_bits or config.direction_index_bits
        if hashed_direction:
          direction_predictor_config = HashedPerceptronDirectionConfig(
              index_bits=config.perceptron_index_bits,
              weight_bits=config.perceptron_weight_bits,
              histories=config.perceptron_histories,
              threshold=config.perceptron_threshold,
              capture_bits=capture_bits,
              clear_bits=config.perceptron_clear_bits,
              lookup_start=(LookupStart.FETCH_REQUEST if config.perceptron_lookahead else
                            LookupStart.FETCH_RESPONSE))
        else:
          direction_predictor_config = GShareDirectionConfig(
              index_bits=config.direction_index_bits,
              history_bits=config.history_bits,
              capture_bits=capture_bits)
      s.btb = PipelinedBranchPredictor(
          target_predictor_config, ras_config, direction_predictor_config,
          ram_layout=ram_layout)
    else:
      s.btb = BranchPredictor(
          config.btb_index_bits,
          config.direction_index_bits,
          config.history_bits,
          config.ras_depth,
          config.ras_snapshot_bits,
          config.history_capture_bits)

    # Fetch
    s.fetch_interface = FetchInterface()
    if hashed_direction:
      s.fetch = Fetch(s.fetch_interface, MemMsg, config.enable_btb, mode,
                      precompare_direction=True, parallel_btb=config.parallel_btb)
    else:
      s.fetch = Fetch(s.fetch_interface, MemMsg, config.enable_btb, mode,
                      parallel_btb=config.parallel_btb)
    s.connect_m(s.mb_recv_0, s.fetch.mem_recv)
    s.connect_m(s.mb_send_0, s.fetch.mem_send)
    s.connect_m(s.cflow.check_redirect, s.fetch.check_redirect)
    s.connect_m(s.btb.predict_target, s.fetch.predict_target)
    s.connect_m(s.btb.observe_fetched_branch, s.fetch.observe_fetched_branch)
    if config.parallel_btb:
      s.connect_m(s.btb.request_fetch_prediction, s.fetch.request_fetch_prediction)
    if pipelined_predictor:
      s.connect_m(s.btb.request_prediction, s.fetch.request_prediction)
      s.connect_m(s.btb.read_prediction, s.fetch.read_prediction)
    s.connect_m(s.btb.handle_redirect, s.cflow.redirect_kind, {
        'branch': 'branch_redirect',
        'commit': 'commit_redirect',
    })

    # Decode
    s.decode_interface = DecodeInterface()
    s.decode = Decode(s.decode_interface, config.ras_depth > 0)
    s.connect_m(s.decode.kill_notify, s.redirect_notifier.kill_notify)
    s.connect_m(s.fetch.peek, s.decode.in_peek)
    s.connect_m(s.fetch.take, s.decode.in_take)

    # Rename
    s.rename_interface = RenameInterface(types)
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
    s.issue_selector = IssueSelector(types)
    s.connect_m(s.issue_selector.in_peek, s.rename.peek)
    s.connect_m(s.issue_selector.in_take, s.rename.take)

    # Issue
    ## Out of Order (OO) Issue
    s.oo_issue_interface = IssueInterface(types)
    s.oo_issue = Issue(
        s.oo_issue_interface,
        config.physical_registers,
        config.integer_issue_slots,
        issue_num_updated_ports,
        set_ordered=IssueOutOfOrder,
        types=types,
        buffered_load_forwarding=config.buffered_load_forwarding)

    s.connect_m(s.oo_issue.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.issue_selector.normal_peek, s.oo_issue.in_peek)
    s.connect_m(s.issue_selector.normal_take, s.oo_issue.in_take)
    s.connect_m(s.issue_selector.normal_can_take, s.oo_issue.can_take)
    s.connect_m(s.dflow.is_ready[0], s.oo_issue.is_ready[0])
    s.connect_m(s.dflow.is_ready[1], s.oo_issue.is_ready[1])
    s.connect_m(s.dflow.get_updated, s.oo_issue.get_updated)

    ## In Order (IO) Issue (for memory)
    s.io_issue_interface = IssueInterface(types)
    s.io_issue = Issue(
        s.io_issue_interface,
        config.physical_registers,
        config.memory_issue_slots,
        num_updated=issue_num_updated_ports,
        set_ordered=IssueOrderedStores,
        types=types,
        prioritize_store_addresses=config.prioritize_store_addresses,
        buffered_load_forwarding=config.buffered_load_forwarding,
        prioritize_oldest_memory_slot=config.prioritize_oldest_memory_slot)
    s.connect_m(s.io_issue.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.issue_selector.mem_peek, s.io_issue.in_peek)
    s.connect_m(s.issue_selector.mem_take, s.io_issue.in_take)
    s.connect_m(s.issue_selector.mem_can_take, s.io_issue.can_take)
    s.connect_m(s.dflow.is_ready[2], s.io_issue.is_ready[0])
    s.connect_m(s.dflow.is_ready[3], s.io_issue.is_ready[1])
    s.connect_m(s.dflow.get_updated, s.io_issue.get_updated)

    # Dispatch
    ## Dispatch OO
    s.oo_dispatch_interface = DispatchInterface(types)
    if config.alu_issue_time_wakeup:
      s.oo_dispatch = ResultReservingDispatch(
          s.oo_dispatch_interface, reservation_op_class=OpClass.OP_CLASS_ALU)
    else:
      s.oo_dispatch = Dispatch(s.oo_dispatch_interface)
    s.connect_m(s.oo_dispatch.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.oo_issue.peek, s.oo_dispatch.in_peek)
    s.connect_m(s.oo_issue.take, s.oo_dispatch.in_take)
    s.connect_m(s.dflow.read[0], s.oo_dispatch.read[0])
    s.connect_m(s.dflow.read[1], s.oo_dispatch.read[1])

    ## Dispatch IO
    s.io_dispatch_interface = DispatchInterface(types)
    s.io_dispatch = Dispatch(s.io_dispatch_interface)
    s.connect_m(s.io_dispatch.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.io_issue.peek, s.io_dispatch.in_peek)
    s.connect_m(s.io_issue.take, s.io_dispatch.in_take)
    s.connect_m(s.dflow.read[2], s.io_dispatch.read[0])
    s.connect_m(s.dflow.read[3], s.io_dispatch.read[1])

    # Split
    # Only OO dispatch needs split - IO dispatch goes straight to mem
    s.pipe_selector = PipeSelector(types)
    s.connect_m(s.pipe_selector.in_peek, s.oo_dispatch.peek)
    s.connect_m(s.pipe_selector.in_take, s.oo_dispatch.take)

    # Execute
    ## ALU
    if config.alu_issue_time_wakeup:
      s.alu = EarlyWakeupForwardingALU(types)
      s.connect_m(s.alu.reserve_result, s.oo_dispatch.reserve_result)
      s.connect_m(s.dflow.wake_next, s.alu.wake_next)
      if config.buffered_load_forwarding:
        for port in range(DFLOW_NUM_FORWARD_PORTS):
          s.connect_m(s.dflow.forward[port], s.alu.forward[port])
      else:
        s.connect_m(s.dflow.forward, s.alu.forward)
    else:
      s.alu = ALU(types)
      s.connect_m(s.dflow.forward[0], s.alu.forward)
    s.connect_m(s.alu.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.alu.in_peek, s.pipe_selector.alu_peek)
    s.connect_m(s.alu.in_take, s.pipe_selector.alu_take)

    ## Branch
    s.branch_interface = BranchInterface(
        types, split_branch_resolution=config.split_branch_resolution,
        report_indirect=indirect_targets_only)
    s.branch = Branch(s.branch_interface)
    s.connect_m(s.branch.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.cflow.redirect, s.branch.cflow_redirect)
    s.connect_m(s.branch.in_peek, s.pipe_selector.branch_peek)
    s.connect_m(s.branch.in_take, s.pipe_selector.branch_take)
    s.connect_m(s.btb.report_resolved_branch, s.branch.report_resolved_branch)

    ## CSR
    s.csr_pipe_interface = CSRInterface(types)
    s.csr_pipe = CSR(s.csr_pipe_interface)
    s.connect_m(s.csr_pipe.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.csr_pipe.csr_op, s.csr.op)
    s.connect_m(s.csr_pipe.in_peek, s.pipe_selector.csr_peek)
    s.connect_m(s.csr_pipe.in_take, s.pipe_selector.csr_take)

    ## M Pipe
    s.m_pipe = MPipe(types, config)
    s.connect_m(s.m_pipe.in_peek, s.pipe_selector.m_pipe_peek)
    s.connect_m(s.m_pipe.in_take, s.pipe_selector.m_pipe_take)
    s.connect_m(s.m_pipe.kill_notify, s.kill_notifier.kill_notify)

    ## Mem
    ### Store Data
    s.mem_data_interface = MemDataInterface()
    s.mem_data = MemData(s.mem_data_interface, types)
    s.connect_m(s.mem_data.in_peek, s.pipe_selector.mem_data_peek)
    s.connect_m(s.mem_data.in_take, s.pipe_selector.mem_data_take)
    s.connect_m(s.mem_data.enter_store_data, s.mflow.enter_store_data)

    ### Loads and AGU
    s.mem_interface = LsuMemPipeInterface(types)
    s.mem = LsuMemPipe(s.mem_interface, config.load_slots, mem_seq_nbits, types,
                       store_forwarding=bool(config.store_forward_ram_bits))
    s.connect_m(s.mem.memory_control, s.memory_control)
    s.connect_m(s.load_status, s.mem.load_status)
    s.connect_m(s.mem.in_peek, s.io_dispatch.peek)
    s.connect_m(s.mem.in_take, s.io_dispatch.take)
    s.connect_m(s.mem.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.mem.store_pending, s.mflow.store_pending)
    s.connect_m(s.mem.send_load, s.mflow.send_load)
    s.connect_m(s.mem.enter_store_address, s.mflow.enter_store_address)
    s.connect_m(s.mem.valid_store_mask, s.dflow.valid_store_mask)
    s.connect_m(s.mem.recv_load, s.mflow.recv_load)

    # Writeback Arbiter
    s.writeback_arbiter_interface = PipelineArbiterInterface(types.execute())
    s.writeback_arbiter = PipelineArbiter(
        s.writeback_arbiter_interface,
        ['mem', 'alu', 'm_pipe', 'branch', 'csr'],
        oldest_ready=config.oldest_ready_writeback)
    if config.oldest_ready_writeback:
      s.connect_m(s.writeback_arbiter.rob_head, s.cflow.get_head)
    s.connect_m(s.writeback_arbiter.alu_peek, s.alu.peek)
    s.connect_m(s.writeback_arbiter.alu_take, s.alu.take)
    s.connect_m(s.writeback_arbiter.csr_peek, s.csr_pipe.peek)
    s.connect_m(s.writeback_arbiter.csr_take, s.csr_pipe.take)
    s.connect_m(s.writeback_arbiter.branch_peek, s.branch.peek)
    s.connect_m(s.writeback_arbiter.branch_take, s.branch.take)
    if config.buffered_load_forwarding:
      # The LSU exposes its registered completion through peek.
      s.load_forwarder = Forwarder(forward_live=False, types=types)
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
    s.writeback_interface = WritebackInterface(types)
    s.writeback = Writeback(s.writeback_interface)
    s.connect_m(s.writeback.kill_notify, s.kill_notifier.kill_notify)
    s.connect_m(s.writeback_arbiter.peek, s.writeback.in_peek)
    s.connect_m(s.writeback_arbiter.take, s.writeback.in_take)
    s.connect_m(s.writeback.dataflow_write, s.dflow.write[0])

    # Commit
    s.commit_interface = CommitInterface(types)
    s.commit = Commit(s.commit_interface, config.rob_size, types)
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
    s.connect_m(s.btb.invalidate_all, s.commit.invalidate_predictor)
    s.connect_m(s.commit.data_fence, s.data_fence)
    s.connect_m(s.invalidate_instructions, s.commit.invalidate_predictor)
    s.connect_m(s.commit_status, s.commit.commit_status)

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
