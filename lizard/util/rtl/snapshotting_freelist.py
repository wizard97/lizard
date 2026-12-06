from pymtl import *
from lizard.bitutil import clog2nz
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.interface import Interface, IncludeSome, UseInterface
from lizard.util.rtl.freelist import FreeList, FreeListInterface
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.registerfile import RegisterFile
from lizard.util.rtl.mux import Mux
from lizard.util.rtl.packers import Packer


class SnapshottingFreeListInterface(Interface):

  def __init__(s, nslots, num_alloc_ports, num_free_ports, nsnapshots):
    base = FreeListInterface(
        nslots,
        num_alloc_ports,
        num_free_ports,
        free_alloc_bypass=False,
        release_alloc_bypass=False)

    s.SnapshotId = Bits(clog2nz(nsnapshots))

    super(SnapshottingFreeListInterface, s).__init__(
        [
            MethodSpec(
                'reset_alloc_tracking',
                args={
                    'target_id': s.SnapshotId,
                },
                rets=None,
                call=True,
                rdy=False,
            ),
            MethodSpec(
                'revert_allocs',
                args={
                    'source_id': s.SnapshotId,
                },
                rets=None,
                call=True,
                rdy=False,
            ),
            # calling reset_alloc_tracking and revert_allocs
            # with the same target ID in the same cycle is not permitted
        ],
        bases=[
            IncludeSome(base, {'free', 'alloc', 'set', 'get_state'}),
        ],
        ordering_chains=[
            ['alloc', 'reset_alloc_tracking', 'revert_allocs', 'set'],
        ],
    )


class SnapshottingFreeList(Model):

  def __init__(s,
               nslots,
               num_alloc_ports,
               num_free_ports,
               nsnapshots,
               used_slots_initial=0,
               freelist_impl=FreeList):
    UseInterface(
        s,
        SnapshottingFreeListInterface(nslots, num_alloc_ports, num_free_ports,
                                      nsnapshots))

    s.free_list = freelist_impl(
        nslots,
        num_alloc_ports,
        num_free_ports,
        free_alloc_bypass=False,
        release_alloc_bypass=False,
        used_slots_initial=used_slots_initial)

    s.connect_m(s.alloc, s.free_list.alloc)
    s.connect_m(s.free, s.free_list.free)
    s.connect_m(s.set, s.free_list.set)
    s.connect_m(s.get_state, s.free_list.get_state)

    s.snapshots = [
        RegisterFile(
            Bits(1),
            nslots,
            0,
            num_alloc_ports,
            write_read_bypass=False,
            write_dump_bypass=True) for _ in range(nsnapshots)
    ]

    # pack the dump ports (arrays of 1 bit ports) into bit vectors to make
    # them easier to manage
    s.snapshot_packers = [Packer(Bits(1), nslots) for _ in range(nsnapshots)]

    s.dump_mux = Mux(Bits(nslots), nsnapshots)

    for i in range(nsnapshots):
      for j in range(num_alloc_ports):
        # Write a 1 into every snapshot for every allocated entry
        s.connect(s.alloc_index[j], s.snapshots[i].write_addr[j])
        s.connect(s.snapshots[i].write_data[j], 1)
        s.connect(s.alloc_call[j], s.snapshots[i].write_call[j])

      for j in range(nslots):
        s.connect(s.snapshots[i].dump_out[j], s.snapshot_packers[i].pack_in_[j])
        s.connect(s.snapshots[i].set_in_[j], 0)

      @s.combinational
      def handle_reset_alloc_tracking_set_call(i=i):
        if s.reset_alloc_tracking_call and s.reset_alloc_tracking_target_id == i:
          s.snapshots[i].set_call.v = 1
        else:
          s.snapshots[i].set_call.v = 0

      s.connect(s.dump_mux.mux_in_[i], s.snapshot_packers[i].pack_packed)

    # Pick from a snapshot to revert
    s.connect(s.dump_mux.mux_select, s.revert_allocs_source_id)
    s.connect(s.free_list.release_mask, s.dump_mux.mux_out)

    # if reset_alloc_tracking and revert_allocs are called in the same cycle
    # with the same target_id, then revert_allocs should revert the new
    # value, which is nothing
    @s.combinational
    def handle_revert_alloc():
      if s.reset_alloc_tracking_call and s.revert_allocs_call and s.reset_alloc_tracking_target_id == s.revert_allocs_source_id:
        s.free_list.release_call.v = 0
      else:
        s.free_list.release_call.v = s.revert_allocs_call

  def line_trace(s):
    return s.free_list.line_trace()


def BranchStateSpec(nbits):
  return MethodSpec(
      'branch_state',
      args=None,
      rets={'active': Bits(nbits), 'ended': Bits(nbits)},
      call=False,
      rdy=False,
  )


class StoreCheckpointFreeList(Model):
  """Track the unresolved older branches of each allocated store ID."""

  def __init__(s, slots, checkpoints):
    UseInterface(s, SnapshottingFreeListInterface(slots, 1, 1, checkpoints))
    # Active ownership is sampled before same-cycle branch resolution.
    s.require(BranchStateSpec(checkpoints))
    s.owner = [Register(RegisterInterface(checkpoints), reset_value=0)
               for _ in range(slots)]
    s.current_owner = [Wire(checkpoints) for _ in range(slots)]
    s.clear = Wire(checkpoints)
    s.allocated = Wire(slots)
    s.free_state = Wire(slots)
    s.release_mask = Wire(slots)
    s.free_list = FreeList(slots, 1, 1, free_alloc_bypass=False,
                           release_alloc_bypass=False)
    s.connect_m(s.alloc, s.free_list.alloc)
    s.connect_m(s.free, s.free_list.free)
    s.connect_m(s.set, s.free_list.set)
    s.connect_m(s.get_state, s.free_list.get_state)
    s.connect(s.free_state, s.free_list.get_state_state)
    s.connect(s.free_list.release_mask, s.release_mask)

    @s.combinational
    def update():
      s.allocated.v = s.alloc_mask[0] if s.alloc_call[0] else 0
      s.clear.v = s.branch_state_ended
      if s.reset_alloc_tracking_call:
        s.clear[s.reset_alloc_tracking_target_id].v = 1
      s.free_list.release_call.v = s.revert_allocs_call and not (
          s.reset_alloc_tracking_call and
          s.reset_alloc_tracking_target_id == s.revert_allocs_source_id)

    for i in range(slots):

      @s.combinational
      def release(i=i):
        # Include a store allocated on the misprediction cycle.
        s.current_owner[i].v = (s.branch_state_active if s.allocated[i]
                                else s.owner[i].read_data)
        s.release_mask[i].v = (s.allocated[i] or not s.free_state[i]) and (
            s.current_owner[i][s.revert_allocs_source_id])

      @s.combinational
      def record(i=i):
        if s.set_call or (s.free_call[0] and s.free_index[0] == i):
          s.owner[i].write_data.v = 0
        else:
          s.owner[i].write_data.v = s.current_owner[i] & ~s.clear

  def line_trace(s):
    return s.free_list.line_trace()
