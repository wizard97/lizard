from lizard.util.rtl.register import Register, RegisterInterface
from pymtl import *
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.types import canonicalize_type


class AbstractIssueType(BitStructDefinition):

  def __init__(s, src_tag, opaque, KillOpaqueType):
    s.src0_val = BitField(1)
    s.src0_rdy = BitField(1)
    s.src0 = BitField(canonicalize_type(src_tag).nbits)
    s.src1_val = BitField(1)
    s.src1_rdy = BitField(1)
    s.src1 = BitField(canonicalize_type(src_tag).nbits)
    # A custom opaque field for passing private info
    s.opaque = BitField(canonicalize_type(opaque).nbits)
    s.kill_opaque = BitField(canonicalize_type(KillOpaqueType).nbits)
    s.ordered = BitField(1)  # This is ignore if the interface is not ordered


class IssueQueueInterface(Interface):

  def __init__(s, slot_type, KillArgType, num_notify, ordered=True):
    s.SlotType = slot_type
    s.SrcTag = Bits(slot_type.src0.nbits)
    s.Opaque = Bits(slot_type.opaque.nbits)
    s.KillArgType = KillArgType
    s.NumNotify = num_notify
    s.Ordered = ordered

    super(IssueQueueInterface, s).__init__([
        MethodSpec(
            'add', args={
                'value': s.SlotType,
            }, rets=None, call=True, rdy=True),
        MethodSpec(
            'remove',
            args=None,
            rets={
                'value': s.SlotType,
            },
            call=True,
            rdy=True),
        MethodSpec(
            'notify',
            args={
                'tag': s.SrcTag.nbits,
            },
            rets=None,
            call=True,
            rdy=False,
            count=num_notify),
        MethodSpec(
            'kill_notify',
            args={
                'msg': s.KillArgType,
            },
            rets=None,
            call=False,
            rdy=False),
    ])


class CompactingIssueQueue(Model):

  def __init__(s, interface, num_slots, registered_credit,
               prioritize_ordered=False, bypass_last_notification=False,
               prioritize_oldest_slot=False):
    assert not prioritize_oldest_slot or prioritize_ordered
    UseInterface(s, interface)
    last = num_slots - 1
    notifications = s.interface.NumNotify - int(bypass_last_notification)
    fields = s.interface.SlotType._bitfields
    src0_lo, src0_hi = fields['src0'].start, fields['src0'].stop
    src1_lo, src1_hi = fields['src1'].start, fields['src1'].stop
    rdy0 = fields['src0_rdy'].start
    rdy1 = fields['src1_rdy'].start
    ordered_bit = fields['ordered'].start
    mask_lo, mask_hi = fields['kill_opaque'].start, fields['kill_opaque'].stop
    s.slot = [Wire(s.interface.SlotType) for _ in range(num_slots + 1)]
    s.payload = [Wire(s.interface.SlotType) for _ in range(num_slots)]
    s.next_payload = [Wire(s.interface.SlotType) for _ in range(num_slots)]
    s.ready = Wire(num_slots)
    s.ordered = Wire(num_slots)
    if prioritize_ordered:
      s.ready_store = Wire(num_slots)
      s.ready_load = Wire(num_slots)
      s.store_grant = Wire(num_slots)
      s.overtaken_load = Wire(num_slots)
      s.overtaken = [Register(RegisterInterface(1), reset_value=0)
                     for _ in range(num_slots)]
      s.next_overtaken = [Wire(1) for _ in range(num_slots)]
    s.occupied = [Wire(1) for _ in range(num_slots)]
    s.payload_reg = [Register(RegisterInterface(s.interface.SlotType, enable=True))
                     for _ in range(num_slots)]
    s.occupied_reg = [Register(RegisterInterface(1), reset_value=0)
                      for _ in range(num_slots)]
    s.killed = [Wire(1) for _ in range(num_slots)]
    s.shift_in = [Wire(1) for _ in range(num_slots)]
    s.shift_out = [Wire(1) for _ in range(num_slots)]
    s.issue = [Wire(1) for _ in range(num_slots)]
    s.grant = Wire(num_slots)
    s.occupancy = Wire(num_slots)
    s.tree = [Wire(s.interface.SlotType) for _ in range(2 * num_slots - 1)]
    s.add_wake0 = Wire(notifications)
    s.add_wake1 = Wire(notifications)
    s.wake0 = [Wire(notifications) for _ in range(num_slots)]
    s.wake1 = [Wire(notifications) for _ in range(num_slots)]
    s.connect(s.remove_value, s.tree[0])

    @s.combinational
    def insert():
      s.shift_out[0].v = 0
      s.shift_in[last].v = s.add_call
      for j in range(notifications):
        s.add_wake0[j].v = s.notify_call[j] and s.notify_tag[j] == s.add_value.src0
        s.add_wake1[j].v = s.notify_call[j] and s.notify_tag[j] == s.add_value.src1
      s.slot[num_slots].v = s.add_value
      s.slot[num_slots][rdy0].v = (
          not s.add_value.src0_val or s.add_value.src0_rdy or s.add_wake0 != 0)
      s.slot[num_slots][rdy1].v = (
          not s.add_value.src1_val or s.add_value.src1_rdy or s.add_wake1 != 0)
      s.remove_rdy.v = s.grant != 0

    if registered_credit:

      @s.combinational
      def add_credit():
        s.add_rdy.v = not reduce_and(s.occupancy)
    else:

      @s.combinational
      def add_credit():
        s.add_rdy.v = not s.occupied[last] or s.shift_out[last] or s.issue[last]

    for i in range(num_slots):
      s.connect(s.payload[i], s.payload_reg[i].read_data)
      s.connect(s.occupied[i], s.occupied_reg[i].read_data)
      s.connect(s.payload_reg[i].write_data, s.next_payload[i])

      @s.combinational
      def slot(i=i):
        s.occupancy[i].v = s.occupied[i]
        for n in range(notifications):
          s.wake0[i][n].v = s.notify_call[n] and s.notify_tag[n] == s.payload[i][src0_lo:src0_hi]
          s.wake1[i][n].v = s.notify_call[n] and s.notify_tag[n] == s.payload[i][src1_lo:src1_hi]
        s.killed[i].v = s.kill_notify_msg.force or (
            (s.payload[i][mask_lo:mask_hi] & s.kill_notify_msg.kill_mask) != 0)
        s.ordered[i].v = s.payload[i][ordered_bit]
        s.slot[i].v = s.payload[i]
        s.slot[i][mask_lo:mask_hi].v = s.payload[i][mask_lo:mask_hi] & ~s.kill_notify_msg.clear_mask
        s.slot[i][rdy0].v = s.payload[i][rdy0] or s.wake0[i] != 0
        s.slot[i][rdy1].v = s.payload[i][rdy1] or s.wake1[i] != 0
        s.issue[i].v = s.grant[i] and s.remove_call

      if bypass_last_notification:

        @s.combinational
        def select_ready_with_bypass(i=i):
          # The result remains forwardable until writeback records readiness.
          # This notification only participates in this cycle's selection.
          bypass0 = (s.notify_call[notifications] and
                     s.notify_tag[notifications] == s.payload[i][src0_lo:src0_hi])
          bypass1 = (s.notify_call[notifications] and
                     s.notify_tag[notifications] == s.payload[i][src1_lo:src1_hi])
          s.ready[i].v = (s.occupied[i] and
                         (s.payload[i][rdy0] or bypass0) and
                         (s.payload[i][rdy1] or bypass1))
      else:

        @s.combinational
        def select_ready(i=i):
          s.ready[i].v = s.occupied[i] and s.payload[i][rdy0] and s.payload[i][rdy1]

      if prioritize_ordered:

        if prioritize_oldest_slot and i > 0:

          @s.combinational
          def classify(i=i):
            # A ready head uses the existing oldest-load or oldest-store grant.
            # Suppressing younger stores also prevents recording false overtakes.
            s.ready_store[i].v = s.ready[i] and s.ordered[i] and not s.ready[0]
            s.overtaken_load[i].v = s.occupied[i] and s.overtaken[i].read_data
        else:

          @s.combinational
          def classify(i=i):
            s.ready_store[i].v = s.ready[i] and s.ordered[i]
            s.overtaken_load[i].v = s.occupied[i] and s.overtaken[i].read_data

        if i == 0:
          s.connect_wire(s.store_grant[0], s.ready_store[0])

          @s.combinational
          def first_grant():
            s.ready_load[0].v = s.ready[0] and not s.ordered[0]
            s.grant[0].v = s.store_grant[0] or (
                s.ready_store == 0 and s.ready_load[0])
        else:

          @s.combinational
          def store_priority_grant(i=i):
            s.store_grant[i].v = s.ready_store[i] and s.ready_store[:i] == 0
            s.ready_load[i].v = (
                s.ready[i] and not s.ordered[i] and
                (s.occupancy[:i] & s.ordered[:i]) == 0 and
                s.overtaken_load[:i] == 0)
            s.grant[i].v = s.store_grant[i] or (
                s.ready_store == 0 and s.ready_load[i] and s.ready_load[:i] == 0)

        # Drain loads that a store passed before admitting younger loads.
        if i < last:

          @s.combinational
          def note_overtake(i=i):
            s.next_overtaken[i].v = s.overtaken[i].read_data or (
                not s.ordered[i] and s.remove_call and s.store_grant[i + 1:] != 0)
        else:

          @s.combinational
          def note_overtake(i=i):
            s.next_overtaken[i].v = s.overtaken[i].read_data

        @s.combinational
        def move_overtake(i=i, j=min(i + 1, last)):
          s.overtaken[i].write_data.v = s.next_overtaken[i]
          if s.shift_in[i]:
            s.overtaken[i].write_data.v = s.next_overtaken[j] if i < last else 0
      elif i == 0:
        s.connect_wire(s.grant[0], s.ready[0])
      else:

        @s.combinational
        def grant(i=i):
          s.grant[i].v = (s.ready[i] and not reduce_or(s.ready[0:i]) and
                          (s.occupancy[0:i] & s.ordered[0:i]) == 0 and
                          (not s.ordered[i] or s.occupancy[0:i] == 0))

      if i < last:

        @s.combinational
        def shift(i=i, j=i + 1):
          s.shift_in[i].v = ((not s.occupied[i] or s.issue[i] or s.shift_out[i]) and
                             s.occupied[j] and not s.issue[j])

      if i > 0:

        @s.combinational
        def remove_slot(i=i, prev=i - 1):
          s.shift_out[i].v = s.shift_in[prev]

      @s.combinational
      def update_payload(i=i, j=i + 1):
        s.next_payload[i].v = s.slot[j] if s.shift_in[i] else s.slot[i]

      @s.combinational
      def select(i=i, leaf=last + i):
        # Dispatch checks the original branch mask before accepting the slot.
        s.tree[leaf].v = s.payload[i] if s.grant[i] else 0

      @s.combinational
      def advance(i=i, j=min(i + 1, last)):
        s.occupied_reg[i].write_data.v = s.occupied[i] and not (
            s.killed[i] or s.issue[i] or s.shift_out[i])
        if s.shift_in[i]:
          s.occupied_reg[i].write_data.v = i == last or not s.killed[j]
        s.payload_reg[i].write_call.v = not s.reset and (
            s.occupied[i] or s.shift_in[i])

    for i in range(last):

      @s.combinational
      def combine(i=i, left=2*i + 1, right=2*i + 2):
        s.tree[i].v = s.tree[left] | s.tree[right]
