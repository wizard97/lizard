from pymtl import *
from lizard.bitutil import clog2
from lizard.config.general import OLDEST_READY_MEMORY_SLOT
from lizard.util.rtl.pipeline_stage import gen_valid_value_manager
from lizard.util.rtl.register import Register, RegisterInterface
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


class IssueQueueSlotInterface(Interface):

  def __init__(s, slot_type, KillArgType, num_notify, with_order=False):
    s.SlotType = slot_type
    s.SrcTag = Bits(slot_type.src0.nbits)
    s.Opaque = Bits(slot_type.opaque.nbits)
    s.KillArgType = KillArgType

    s.NumNotify = num_notify
    s.WithOrder = with_order

    status_rets = {'valid': Bits(1), 'ready': Bits(1)}
    if s.WithOrder:
      status_rets['ordered'] = Bits(1)
    super(IssueQueueSlotInterface, s).__init__(
        [
            MethodSpec(
                'status',
                args=None,
                rets=status_rets,
                call=False,
                rdy=False,
            ),
            MethodSpec(
                'input',
                args={
                    'value': s.SlotType,
                },
                rets=None,
                call=True,
                rdy=False,
            ),
            MethodSpec(
                'peek',
                args=None,
                rets={
                    'value': s.SlotType,
                },
                call=False,
                rdy=False,
            ),
            MethodSpec(
                'take',
                args=None,
                rets={},
                call=True,
                rdy=False,
            ),
            MethodSpec(
                'notify',
                args={
                    'tag': s.SrcTag.nbits,
                },
                rets=None,
                call=True,
                rdy=False,
                count=num_notify,
            ),
            MethodSpec(
                'kill_notify',
                args={
                    'msg': s.KillArgType,
                },
                rets=None,
                call=False,
                rdy=False,
            ),
        ],
        ordering_chains=[['notify', 'status', 'peek', 'take', 'input']],
    )


class GenericIssueSlot(Model):
  """
  make_kill is a lambda that generates a something that has DropControllerInterface

  """

  def __init__(s, interface, make_kill, bypass_ready=True):
    """ This model implements a generic issue slot, an issue queue has an instance
      of this for each slot in the queue

      SlotType: Should subclass AbstractSlotType and add any additional fields
    """
    UseInterface(s, interface)

    # The storage for everything
    #s.valid_ = Register(RegisterInterface(Bits(1)), reset_value=0)

    # Make the valid manager from the DropControllerInterface passed in
    s.val_manager_ = gen_valid_value_manager(make_kill)()

    s.opaque_ = Register(RegisterInterface(s.interface.Opaque, enable=True))
    s.src0_ = Register(RegisterInterface(s.interface.SrcTag, enable=True))
    s.src0_val_ = Register(RegisterInterface(Bits(1), enable=True))
    s.src0_rdy_ = Register(RegisterInterface(Bits(1), enable=True))
    s.src1_ = Register(RegisterInterface(s.interface.SrcTag, enable=True))
    s.src1_val_ = Register(RegisterInterface(Bits(1), enable=True))
    s.src1_rdy_ = Register(RegisterInterface(Bits(1), enable=True))
    if s.interface.WithOrder:
      s.ordered_ = Register(RegisterInterface(Bits(1), enable=True))
      s.connect(s.peek_value.ordered, s.ordered_.read_data)
      s.connect(s.status_ordered, s.ordered_.read_data)
      s.connect(s.ordered_.write_data, s.input_value.ordered)
      s.connect(s.ordered_.write_call, s.input_call)

    s.srcs_ready_ = Wire(1)
    s.kill_ = Wire(1)

    # Does it match this cycle?
    s.src0_match_ = Wire(1)
    s.src1_match_ = Wire(1)

    # Connect the output method
    s.connect(s.peek_value.opaque, s.opaque_.read_data)
    s.connect(s.peek_value.src0, s.src0_.read_data)
    s.connect(s.peek_value.src0_val, s.src0_val_.read_data)
    s.connect(s.peek_value.src1, s.src1_.read_data)
    s.connect(s.peek_value.src1_val, s.src1_val_.read_data)

    # Connect inputs into registers
    s.connect(s.opaque_.write_data, s.input_value.opaque)
    s.connect(s.src0_.write_data, s.input_value.src0)
    s.connect(s.src0_val_.write_data, s.input_value.src0_val)
    s.connect(s.src1_.write_data, s.input_value.src1)
    s.connect(s.src1_val_.write_data, s.input_value.src1_val)

    # Connect all the enables
    s.connect(s.opaque_.write_call, s.input_call)
    s.connect(s.src0_.write_call, s.input_call)
    s.connect(s.src0_val_.write_call, s.input_call)
    s.connect(s.src1_.write_call, s.input_call)
    s.connect(s.src1_val_.write_call, s.input_call)

    # Connect up val manager
    s.connect(s.val_manager_.add_msg, s.input_value.kill_opaque)
    s.connect(s.peek_value.kill_opaque, s.val_manager_.peek_msg)
    s.connect(s.val_manager_.add_call, s.input_call)
    s.connect(s.status_valid, s.val_manager_.peek_rdy)
    s.connect(s.val_manager_.take_call, s.take_call)
    # Lift the global kill notify signal
    s.connect_m(s.val_manager_.kill_notify, s.kill_notify)

    s.src0_notify_match = Wire(s.interface.NumNotify)
    s.src1_notify_match = Wire(s.interface.NumNotify)

    @s.combinational
    def match_src():
      for i in range(s.interface.NumNotify):
        s.src0_notify_match[i].v = s.src0_val_.read_data and s.notify_call[
            i] and (s.src0_.read_data == s.notify_tag[i])
        s.src1_notify_match[i].v = s.src1_val_.read_data and s.notify_call[
            i] and (s.src1_.read_data == s.notify_tag[i])

      s.src0_match_.v = reduce_or(s.src0_notify_match)
      s.src1_match_.v = reduce_or(s.src1_notify_match)

    @s.combinational
    def handle_ready():
      s.peek_value.src0_rdy.v = s.src0_rdy_.read_data or s.src0_match_
      s.peek_value.src1_rdy.v = s.src1_rdy_.read_data or s.src1_match_
      s.status_ready.v = s.status_valid and s.srcs_ready_

    if bypass_ready:

      @s.combinational
      def handle_srcs_ready():
        s.srcs_ready_.v = s.peek_value.src0_rdy and s.peek_value.src1_rdy
    else:

      @s.combinational
      def handle_srcs_ready():
        s.srcs_ready_.v = s.src0_rdy_.read_data and s.src1_rdy_.read_data

    @s.combinational
    def set_reg_rdy():
      s.src0_rdy_.write_call.v = s.input_call or (s.src0_match_ and
                                                  s.status_valid)
      s.src1_rdy_.write_call.v = s.input_call or (s.src1_match_ and
                                                  s.status_valid)

      if s.input_call:
        s.src0_rdy_.write_data.v = s.input_value.src0_rdy or not s.input_value.src0_val
        s.src1_rdy_.write_data.v = s.input_value.src1_rdy or not s.input_value.src1_val
      else:
        s.src0_rdy_.write_data.v = s.src0_match_
        s.src1_rdy_.write_data.v = s.src1_match_

  def line_trace(s):
    return str(s.val_manager.peek_rdy)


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

  def __init__(s, interface, make_kill, num_slots=4, bypass_ready=False):
    """ This model implements a generic issue queue

      create_slot: A function that instatiates a model that conforms
                    to the IssueSlot interface. In most cases, GenericIssueSlot
                    can be used instead of having to implement your own model

      input_type: the data type that wil be passed via the input() method
                  to the issue slot

      SlotType: A Bits() or BitStruct() that contains the data stored in each issue slot (IS)

      NotifyType: A Bits() or BitStruct() that will be passed in as an arg to the notify method

      BranchType: A Bits() or BitStruct() that will be broadcasted to each IS when a branch/kill event happens

      num_slots: The number of slots in the IQ
    """
    UseInterface(s, interface)

    # Create all the slots in our issue queue
    s.slots_ = [
        GenericIssueSlot(
            IssueQueueSlotInterface(
                s.interface.SlotType,
                s.interface.KillArgType,
                s.interface.NumNotify,
                with_order=s.interface.Ordered), make_kill, bypass_ready)
        for _ in range(num_slots)
    ]

    # nth entry is shifted from nth slot to n-1 slot
    s.do_shift_ = [Wire(1) for _ in range(num_slots - 1)]
    s.will_issue_ = [Wire(1) for _ in range(num_slots)]

    s.slot_ready_ = Wire(num_slots)
    s.first_rdy_ = Wire(num_slots)

    # PYMTL-BROKEN: array -> bitstruct -> element assignment broken
    s.last_slot_in_ = Wire(s.interface.SlotType)

    if s.interface.Ordered:
      s.wait_pred = Wire(num_slots)

      s.prev_ordered = Wire(num_slots)
      s.prev_nonordered = Wire(num_slots)

      @s.combinational
      def set_wait_pred_0():
        # Is there a ordered predicessor
        s.prev_ordered[0].v = 0
        # Is there non-ordered predecessor
        s.prev_nonordered[0].v = 0
        s.wait_pred[0].v = 0

      @s.combinational
      def set_wait_pred_k():
        for i in range(1, num_slots):
          s.prev_ordered[i].v = s.prev_ordered[i - 1] or (
              s.slots_[i - 1].status_valid and s.slots_[i - 1].status_ordered)
          s.prev_nonordered[i].v = s.prev_nonordered[i - 1] or (
              s.slots_[i - 1].status_valid and
              not s.slots_[i - 1].status_ordered)
          if s.slots_[i].status_ordered:  # If ordered, must make sure first one
            s.wait_pred[i].v = s.prev_ordered[i] or s.prev_nonordered[i]
          else:  # Otherwise only need to make sure there is not aordered predecessor
            s.wait_pred[i].v = s.prev_ordered[i]

    # Only the oldest ready slot can select a word. Express the prefix as
    # a reduction so the mapper can balance it, then use a one-hot OR tree.
    for i in range(num_slots):
      s.connect(s.slot_ready_[i], s.slots_[i].status_ready)

    @s.combinational
    def select_first_slot():
      s.first_rdy_[0].v = s.slot_ready_[0]

    for i in range(1, num_slots):

      @s.combinational
      def select_ready_slot(i=i):
        s.first_rdy_[i].v = s.slot_ready_[i] and not reduce_or(s.slot_ready_[:i])

    s.remove_tree_ = [Wire(s.interface.SlotType) for _ in range(2 * num_slots - 1)]
    for i in range(num_slots):

      @s.combinational
      def mask_output(i=i, leaf=num_slots - 1 + i):
        s.remove_tree_[leaf].v = s.slots_[i].peek_value if s.first_rdy_[i] else 0

    for i in range(num_slots - 1):

      @s.combinational
      def combine_output(i=i, left=2 * i + 1, right=2 * i + 2):
        s.remove_tree_[i].v = s.remove_tree_[left] | s.remove_tree_[right]

    s.connect(s.remove_value, s.remove_tree_[0])

    @s.combinational
    def last_slot_input():
      s.slots_[num_slots - 1].input_value.v = s.last_slot_in_.v

    # if ith slot shitting, ith slot input called, and i+1 output called
    for i in range(num_slots - 1):

      @s.combinational
      def slot_input(i=i):
        s.slots_[i].input_call.v = s.do_shift_[i]
        s.slots_[i].input_value.v = s.slots_[i + 1].peek_value

    # Broadcast kill and notify signal to each slot
    for i in range(num_slots):
      # Kill signal
      s.connect_m(s.slots_[i].kill_notify, s.kill_notify)
      # preg notify signal
      s.connect_m(s.slots_[i].notify, s.notify)

    # We need to forward the notify from the current cycle into the input

    s.src0_notify_match = Wire(s.interface.NumNotify)
    s.src1_notify_match = Wire(s.interface.NumNotify)

    @s.combinational
    def match_src():
      for i in range(s.interface.NumNotify):
        s.src0_notify_match[i].v = s.notify_call[i] and (
            s.add_value.src0 == s.notify_tag[i])
        s.src1_notify_match[i].v = s.notify_call[i] and (
            s.add_value.src1 == s.notify_tag[i])

    @s.combinational
    def handle_add():
      s.slots_[num_slots - 1].input_call.v = s.add_call
      s.last_slot_in_.v = s.add_value
      # Forward any notifications from current cycle
      s.last_slot_in_.src0_rdy.v = reduce_or(
          s.src0_notify_match) or s.add_value.src0_rdy
      s.last_slot_in_.src1_rdy.v = reduce_or(
          s.src1_notify_match) or s.add_value.src1_rdy

    if num_slots > 1:

      @s.combinational
      def shift0():
        # The 0th slot only shifts in if invalid or issuing
        s.do_shift_[0].v = (not s.slots_[0].status_valid or
                            s.will_issue_[0]) and (s.slots_[1].status_valid and
                                                   not s.will_issue_[1])

    for i in range(1, num_slots - 1):

      @s.combinational
      def shiftk(i=i):
        # We can only shift in if current slot is invalid, issuing, or shifting out
        # and predicessor is valid, and not issuing
        s.do_shift_[i].v = (not s.slots_[i].status_valid or s.will_issue_[i] or
                            s.do_shift_[i - 1]) and (
                                s.slots_[i + 1].status_valid and
                                not s.will_issue_[i + 1])

    @s.combinational
    def output0():
      # The 0th slot only outputs if issuing
      s.slots_[0].take_call.v = s.will_issue_[0]

    for i in range(1, num_slots):

      @s.combinational
      def outputk(i=i):
        s.slots_[i].take_call.v = s.will_issue_[i] or s.do_shift_[i - 1]

    # The add call, to add something to the IQ
    @s.combinational
    def add_rdy():
      s.add_rdy.v = not s.slots_[num_slots -
                                 1].status_valid or s.slots_[num_slots -
                                                             1].take_call

    if s.interface.Ordered:

      @s.combinational
      def handle_remove():
        # Must be valid and first entry
        s.remove_rdy.v = s.first_rdy_ != 0 and (
            (s.first_rdy_ & ~s.wait_pred) != 0)
        for i in range(num_slots):
          s.will_issue_[i].v = s.first_rdy_ != 0 and s.remove_call and (
              s.first_rdy_[i] and not s.wait_pred[i])
    else:

      @s.combinational
      def handle_remove():
        s.remove_rdy.v = s.first_rdy_ != 0
        for i in range(num_slots):
          s.will_issue_[i].v = s.remove_call and s.first_rdy_[i]

  def line_trace(s):
    return ":".join(["{}".format(x.valid_out) for x in s.slots_])


class CompactIssueQueue(Model):

  def __init__(s, interface, num_slots, registered_credit, late_kill=False,
               prioritize_ordered=False, bypass_last_notification=False,
               speculative_load_wakeup=False, equal_load_wakeup_priority=False):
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
    s.live = Wire(num_slots)
    s.resident = Wire(num_slots)
    s.late_kill = Wire(1)
    s.connect(s.late_kill, int(late_kill))
    s.selected = [Wire(s.interface.SlotType) for _ in range(num_slots)]
    s.ready = Wire(num_slots)
    s.ordered = Wire(num_slots)
    if prioritize_ordered:
      s.ready_ordered = Wire(num_slots)
      s.ready_load = Wire(num_slots)
      if OLDEST_READY_MEMORY_SLOT:
        s.ready_priority = Wire(num_slots)
        s.ready_age_group = Wire(num_slots)

        oldest_quota = min(1, num_slots)
        oldest_mask = (1 << oldest_quota) - 1

        @s.combinational
        def select_group():
          s.ready_age_group.v = s.ready_ordered | s.ready_load
          if s.ready_age_group[0:oldest_quota] != 0:
            s.ready_priority.v = s.ready_age_group & oldest_mask
          elif s.ready_ordered != 0:
            s.ready_priority.v = s.ready_ordered
          else:
            s.ready_priority.v = s.ready_load
      else:
        s.ordered_grant = Wire(num_slots)
      s.crossed_load = Wire(num_slots)
      s.crossed = [Wire(1) for _ in range(num_slots)]
      s.next_crossed = [Wire(1) for _ in range(num_slots + 1)]
      s.connect(s.next_crossed[num_slots], 0)
    s.occupied = [Wire(1) for _ in range(num_slots)]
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
    if speculative_load_wakeup:
      assert not prioritize_ordered
      s.load_hint_valid = InPort(1)
      s.load_hint_tag = InPort(s.interface.SlotType.src0.nbits)
      s.add_hint_eligible = InPort(1)
      s.remove_hint_src = OutPort(2)
      s.normal_ready = OutPort(1)
      s.hint_eligible = [Wire(1) for _ in range(num_slots)]
      s.hint_sources = [Wire(2) for _ in range(num_slots)]
      s.matched_hint = [Wire(2) for _ in range(num_slots + 1)]
      s.hint_ready = Wire(num_slots)
      if equal_load_wakeup_priority:
        s.candidates = Wire(num_slots)

        @s.combinational
        def combine_ready():
          s.candidates.v = s.ready | s.hint_ready
      else:
        s.normal_grant = Wire(num_slots)
        s.hint_grant = Wire(num_slots)
      s.selected_hints = [Wire(2) for _ in range(num_slots)]

      @s.combinational
      def prefer_normal_ready():
        s.normal_ready.v = s.ready != 0

      @s.combinational
      def match_inserted_hint():
        s.matched_hint[num_slots][0].v = (
            s.load_hint_valid and s.add_value.src0 == s.load_hint_tag)
        s.matched_hint[num_slots][1].v = (
            s.load_hint_valid and s.add_value.src1 == s.load_hint_tag)

      @s.combinational
      def selected_hint_operands():
        s.remove_hint_src.v = 0
        for i in range(num_slots):
          s.remove_hint_src.v = s.remove_hint_src | s.selected_hints[i]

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
        s.add_rdy.v = not s.resident[last] or s.shift_out[last] or s.issue[last]

    for i in range(num_slots):
      @s.combinational
      def slot(i=i, j=i + 1):
        s.occupancy[i].v = s.occupied[i]
        for n in range(notifications):
          s.wake0[i][n].v = s.notify_call[n] and s.notify_tag[n] == s.payload[i][src0_lo:src0_hi]
          s.wake1[i][n].v = s.notify_call[n] and s.notify_tag[n] == s.payload[i][src1_lo:src1_hi]
        s.killed[i].v = s.kill_notify_msg.force or (
            (s.payload[i][mask_lo:mask_hi] & s.kill_notify_msg.kill_mask) != 0)
        s.live[i].v = s.occupied[i] and not s.killed[i]
        s.resident[i].v = s.occupied[i] if s.late_kill else s.live[i]
        s.ordered[i].v = s.payload[i][ordered_bit]
        s.slot[i].v = s.payload[i]
        s.slot[i][mask_lo:mask_hi].v = s.payload[i][mask_lo:mask_hi] & ~s.kill_notify_msg.clear_mask
        s.slot[i][rdy0].v = s.payload[i][rdy0] or s.wake0[i] != 0
        s.slot[i][rdy1].v = s.payload[i][rdy1] or s.wake1[i] != 0
        s.selected[i].v = s.slot[i]
        if s.late_kill:
          s.selected[i][mask_lo:mask_hi].v = s.payload[i][mask_lo:mask_hi]
        s.next_payload[i].v = s.slot[j] if s.shift_in[i] else s.slot[i]
        s.issue[i].v = s.grant[i] and s.remove_call

      if bypass_last_notification:

        @s.combinational
        def select_ready_with_bypass(i=i):
          # The producer holds this value until normal writeback records
          # readiness. Use this notification for selection in this cycle.
          bypass0 = (s.notify_call[notifications] and
                     s.notify_tag[notifications] == s.payload[i][src0_lo:src0_hi])
          bypass1 = (s.notify_call[notifications] and
                     s.notify_tag[notifications] == s.payload[i][src1_lo:src1_hi])
          s.ready[i].v = (s.resident[i] and
                         (s.payload[i][rdy0] or bypass0) and
                         (s.payload[i][rdy1] or bypass1))
      else:

        @s.combinational
        def select_ready(i=i):
          s.ready[i].v = s.resident[i] and s.payload[i][rdy0] and s.payload[i][rdy1]

      if speculative_load_wakeup:

        @s.combinational
        def match_load_hint(i=i):
          s.matched_hint[i][0].v = (
              s.load_hint_valid and s.load_hint_tag == s.payload[i][src0_lo:src0_hi])
          s.matched_hint[i][1].v = (
              s.load_hint_valid and s.load_hint_tag == s.payload[i][src1_lo:src1_hi])

        @s.tick_rtl
        def register_hint(i=i, j=i + 1):
          # The match follows the instruction when a slot compacts.
          if s.reset:
            s.hint_sources[i].n = 0
          else:
            s.hint_sources[i].n = s.matched_hint[j] if s.shift_in[i] else s.matched_hint[i]

        @s.combinational
        def hinted_operands(i=i):
          s.hint_ready[i].v = (
              s.live[i] and s.hint_eligible[i] and
              ((s.hint_sources[i][0] and not s.payload[i][rdy0] and s.payload[i][rdy1]) or
               (s.hint_sources[i][1] and s.payload[i][rdy0] and not s.payload[i][rdy1])))

        @s.combinational
        def select_hint_operands(i=i):
          # A matching source can already be ready, including an unused
          # source field. Only mark the operand still waiting for its value.
          requires_hint = s.grant[i] and not s.ready[i]
          s.selected_hints[i][0].v = (
              requires_hint and s.hint_sources[i][0] and not s.payload[i][rdy0])
          s.selected_hints[i][1].v = (
              requires_hint and s.hint_sources[i][1] and not s.payload[i][rdy1])

        if i == last:

          @s.tick_rtl
          def insert_hint_eligibility(i=i):
            if s.shift_in[i]:
              s.hint_eligible[i].n = s.add_hint_eligible
        else:

          @s.tick_rtl
          def move_hint_eligibility(i=i, j=i + 1):
            if s.shift_in[i]:
              s.hint_eligible[i].n = s.hint_eligible[j]

      if prioritize_ordered:
        # A store address may overtake older loads. Until those loads issue,
        # don't let a younger load get stuck in dispatch on that store.
        @s.combinational
        def classify(i=i):
          s.ready_ordered[i].v = s.ordered[i] and s.ready[i]
          s.crossed_load[i].v = s.resident[i] and s.crossed[i]

        if OLDEST_READY_MEMORY_SLOT:
          if i == 0:

            @s.combinational
            def first_grant():
              s.ready_load[0].v = s.ready[0] and not s.ordered[0]
              s.grant[0].v = s.ready_priority[0]
          else:
            @s.combinational
            def priority_grant(i=i):
              s.ready_load[i].v = (
                  s.ready[i] and not s.ordered[i] and
                  (s.resident[:i] & s.ordered[:i]) == 0 and
                  s.crossed_load[:i] == 0)
              s.grant[i].v = s.ready_priority[i] and s.ready_priority[:i] == 0

          if i < last:
            @s.combinational
            def note_overtake(i=i):
              s.next_crossed[i].v = (
                  s.crossed[i] or
                  (not s.ordered[i] and s.remove_call and
                   (s.grant[i + 1:] & s.ordered[i + 1:]) != 0))
        else:
          if i == 0:
            s.connect_wire(s.ordered_grant[0], s.ready_ordered[0])

            @s.combinational
            def first_grant():
              s.ready_load[0].v = s.ready[0] and not s.ordered[0]
              s.grant[0].v = s.ordered_grant[0] or (
                  s.ready_load[0] and s.ready_ordered == 0)
          else:
            @s.combinational
            def priority_grant(i=i):
              s.ordered_grant[i].v = (
                  s.ready_ordered[i] and s.ready_ordered[:i] == 0)
              s.ready_load[i].v = (
                  s.ready[i] and not s.ordered[i] and
                  (s.resident[:i] & s.ordered[:i]) == 0 and
                  s.crossed_load[:i] == 0)
              s.grant[i].v = s.ordered_grant[i] or (
                  s.ready_ordered == 0 and s.ready_load[i] and
                  s.ready_load[:i] == 0)

          if i < last:
            @s.combinational
            def note_overtake(i=i):
              s.next_crossed[i].v = (
                  s.crossed[i] or
                  (not s.ordered[i] and s.remove_call and
                   s.ordered_grant[i + 1:] != 0))
        if i == last:
          s.connect_wire(s.next_crossed[i], s.crossed[i])

        @s.tick_rtl
        def move_overtake(i=i, j=i + 1):
          if s.reset:
            s.crossed[i].n = 0
          elif s.shift_in[i]:
            s.crossed[i].n = s.next_crossed[j]
          else:
            s.crossed[i].n = s.next_crossed[i]
      elif speculative_load_wakeup and equal_load_wakeup_priority:
        # A single age encoder arbitrates across both kinds of wakeup.
        if i == 0:
          s.connect_wire(s.grant[0], s.candidates[0])
        else:

          @s.combinational
          def oldest_candidate(i=i):
            s.grant[i].v = s.candidates[i] and s.candidates[0:i] == 0
      elif speculative_load_wakeup:
        # Keep the normal selector independent of the speculative mask.
        # The integer queue supplies no ordered entries.
        if i == 0:
          s.connect_wire(s.normal_grant[0], s.ready[0])
          s.connect_wire(s.hint_grant[0], s.hint_ready[0])
        else:

          @s.combinational
          def independent_grants(i=i):
            s.normal_grant[i].v = s.ready[i] and s.ready[0:i] == 0
            s.hint_grant[i].v = s.hint_ready[i] and s.hint_ready[0:i] == 0

        @s.combinational
        def grant_with_hint(i=i):
          s.grant[i].v = s.normal_grant[i] or (
              not s.normal_ready and s.hint_grant[i])
      elif i == 0:
        s.connect_wire(s.grant[0], s.ready[0])
      else:

        @s.combinational
        def grant(i=i):
          s.grant[i].v = (s.ready[i] and not reduce_or(s.ready[0:i]) and
                          (s.resident[0:i] & s.ordered[0:i]) == 0 and
                          (not s.ordered[i] or s.resident[0:i] == 0))

      if i < last:

        @s.combinational
        def shift(i=i, j=i + 1):
          s.shift_in[i].v = ((not s.resident[i] or s.issue[i] or s.shift_out[i]) and
                             s.resident[j] and not s.issue[j])

      if i > 0:

        @s.combinational
        def remove_slot(i=i, prev=i - 1):
          s.shift_out[i].v = s.shift_in[prev]

      @s.combinational
      def select(i=i, leaf=last + i):
        s.tree[leaf].v = s.selected[i] if s.grant[i] else 0

      @s.tick_rtl
      def advance(i=i, j=min(i + 1, last)):
        if s.reset:
          s.occupied[i].n = 0
        else:
          if s.shift_in[i]:
            s.occupied[i].n = i == last or not s.killed[j]
          elif s.killed[i] or s.issue[i] or s.shift_out[i]:
            s.occupied[i].n = 0
          if s.occupied[i] or s.shift_in[i]:
            s.payload[i].n = s.next_payload[i]

    for i in range(last):

      @s.combinational
      def combine(i=i, left=2*i + 1, right=2*i + 2):
        s.tree[i].v = s.tree[left] | s.tree[right]
