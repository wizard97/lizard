from enum import Enum

from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.types import canonicalize_type
from lizard.util.rtl.register import Register, RegisterInterface
from lizard.util.rtl.registerfile import RegisterFile
from lizard.util.rtl.overlap_checker import AlignedOverlapChecker, OverlapCheckerInterface
from lizard.util.rtl.logic import LogicOperatorInterface, Or
from lizard.core.rtl.memory_arbiter import LoadReplySpec, LoadRequestSpec, MemoryArbiter, MemoryArbiterInterface
from lizard.bitutil import clog2, clog2nz
from lizard.bitutil.bit_struct_generator import *


def StorePendingSpec(nslots, addr_type, size_type, seq_nbits=0,
                     data_type=None):
  args = {'live_mask': Bits(nslots), 'addr': addr_type, 'size': size_type}
  if seq_nbits:
    args['seq'] = Bits(seq_nbits)
  rets = {'pending': Bits(1)}
  if data_type is not None:
    rets.update(forward_valid=Bits(1), forward_data=data_type)
  return MethodSpec('store_pending', args=args, rets=rets,
                    call=False, rdy=False)


def EnterStoreAddressSpec(store_id_type, addr_type, size_type, seq_nbits=0):
  args = {'id_': store_id_type, 'addr': addr_type, 'size': size_type}
  if seq_nbits:
    args['seq'] = Bits(seq_nbits)
  return MethodSpec('enter_store_address', args=args, rets=None,
                    call=True, rdy=False)


class MemoryFlowManagerInterface(Interface):

  def __init__(s, addr_len, max_size, nslots, seq_nbits=0,
               store_forwarding=False):
    s.StoreForwarding = store_forwarding
    s.nslots = nslots
    s.SeqNbits = seq_nbits
    s.max_size = max_size
    s.StoreID = canonicalize_type(clog2nz(nslots))
    s.Addr = canonicalize_type(addr_len)
    s.Size = canonicalize_type(clog2nz(max_size + 1))
    # size is in bytes
    s.Data = Bits(max_size * 8)

    super(MemoryFlowManagerInterface, s).__init__([
        StorePendingSpec(nslots, s.Addr, s.Size, seq_nbits,
                         s.Data if store_forwarding else None),
        LoadReplySpec(s.Data),
        MethodSpec(
            'store_data_available',
            args={
                'id_': s.StoreID,
            },
            rets={
                'ret': Bits(1),
            },
            call=False,
            rdy=False,
        ),
        MethodSpec(
            'send_store',
            args={
                'id_': s.StoreID,
            },
            rets=None,
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'store_acks_outstanding',
            args=None,
            rets={
                'ret': Bits(1),
            },
            call=False,
            rdy=False,
        ),
        LoadRequestSpec(s.Addr, s.Size),
        MethodSpec(
            'register_store',
            args={
                'id_': s.StoreID,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
        EnterStoreAddressSpec(s.StoreID, s.Addr, s.Size, seq_nbits),
        MethodSpec(
            'enter_store_data',
            args={
                'id_': s.StoreID,
                'data': s.Data,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
    ])


@bit_struct_generator
def AddrSizePair(addr_len, size_len):
  return [
      Field('addr', addr_len),
      Field('size', size_len),
  ]


class StoreForwardingMode(Enum):
  """Choose how an eligible load looks up pending stores."""

  SINGLE = 'single'
  BYTE = 'byte'


class MemoryFlowManager(Model):
  """Track pending store addresses and data and arbitrate memory requests.

  Forwarding uses ROB sequences to find the youngest older store. Store
  address priority also uses these sequences in the normal overlap check.
  """

  def __init__(s, interface, MemMsg, store_credits, forward_ram_bits=0,
               forwarding_mode=StoreForwardingMode.SINGLE,
               age_ordered_hazards=True):
    UseInterface(s, interface)
    assert isinstance(forwarding_mode, StoreForwardingMode)
    assert bool(forward_ram_bits) == s.interface.StoreForwarding
    assert not forward_ram_bits or (s.interface.SeqNbits and
                                    s.interface.max_size == 8 and
                                    3 <= forward_ram_bits < s.interface.Addr.nbits)

    s.store_address_table = RegisterFile(
        AddrSizePair(s.interface.Addr.nbits, s.interface.Size.nbits),
        s.interface.nslots, 1, 1, False, False, reset_data=False)
    s.address_valid_table = RegisterFile(
        Bits(1), s.interface.nslots, 0, 2, False, False,
        [0] * s.interface.nslots)
    if forward_ram_bits:
      s.store_data_table = RegisterFile(
          s.interface.Data, s.interface.nslots, 1, 1, False, False,
          reset_data=False)
      s.connect(s.store_data_table.set_call, 0)
      for port in s.store_data_table.set_in_:
        s.connect(port, 0)
    else:
      s.store_data_table = AsynchronousRAM(
          AsynchronousRAMInterface(s.interface.Data, s.interface.nslots, 1, 1))
    s.data_valid_table = RegisterFile(
        Bits(1), s.interface.nslots, 1, 2, False, False,
        [0] * s.interface.nslots)
    s.overlap_checkers = [
        AlignedOverlapChecker(
            OverlapCheckerInterface(s.interface.Addr.nbits,
                                    s.interface.max_size))
        for _ in range(s.interface.nslots)
    ]
    s.memory_arbiter = MemoryArbiter(
        MemoryArbiterInterface(s.interface.Addr, s.interface.Size,
                               s.interface.Data), MemMsg, store_credits)
    s.wrap(s.memory_arbiter)
    s.connect_m(s.memory_arbiter.store_acks_outstanding,
                s.store_acks_outstanding)

    if s.interface.SeqNbits:
      s.require(MethodSpec('get_head', args={},
                           rets={'seq': Bits(s.interface.SeqNbits)},
                           call=False, rdy=True))
      # Address validity guards these registers when a store ID is reused.
      s.store_seq = [Register(RegisterInterface(s.interface.SeqNbits, enable=True))
                     for _ in range(s.interface.nslots)]
      s.older_store = [Wire(1) for _ in range(s.interface.nslots)]
      s.access_wrapped = Wire(1)

      @s.combinational
      def access_age():
        s.access_wrapped.v = s.store_pending_seq < s.get_head_seq

    s.overlapped_and_live = [Wire(1) for _ in range(s.interface.nslots)]
    # PYMTL_BROKEN for some reason reduce_or verilates, but then the C++ fails to compile
    s.or_ = Or(LogicOperatorInterface(s.interface.nslots))
    for i in range(s.interface.nslots):
      s.connect(s.overlap_checkers[i].check_base_a, s.store_pending_addr)
      s.connect(s.overlap_checkers[i].check_size_a, s.store_pending_size)
      s.connect(s.overlap_checkers[i].check_base_b,
                s.store_address_table.dump_out[i].addr)
      s.connect(s.overlap_checkers[i].check_size_b,
                s.store_address_table.dump_out[i].size)

      s.connect(s.or_.op_in_[i], s.overlapped_and_live[i])

      if s.interface.SeqNbits:
        s.connect(s.store_seq[i].write_data, s.enter_store_address_seq)

        # Record the store sequence on the same call that saves its address.
        @s.combinational
        def record_age(i=i):
          s.store_seq[i].write_call.v = s.enter_store_address_call and s.enter_store_address_id_ == i

        @s.combinational
        def check_age(i=i):
          # Indices below the head come after the high segment of the ROB.
          # Reverse the numeric ordering when exactly one access wraps.
          s.older_store[i].v = ((s.store_seq[i].read_data < s.store_pending_seq) ^
                                (s.store_seq[i].read_data < s.get_head_seq) ^
                                s.access_wrapped)

      if s.interface.SeqNbits and age_ordered_hazards:

        @s.combinational
        def check_overlapped(i=i):
          s.overlapped_and_live[i].v = (
              s.older_store[i] and not s.overlap_checkers[i].check_disjoint and
              s.store_pending_live_mask[i] and s.address_valid_table.dump_out[i])
      else:

        @s.combinational
        def check_overlapped(i=i):
          s.overlapped_and_live[i].v = not s.overlap_checkers[
              i].check_disjoint and s.store_pending_live_mask[
                  i] and s.address_valid_table.dump_out[i]

    s.connect(s.store_pending_pending, s.or_.op_out)
    if forward_ram_bits:
      s.add_store_forwarding(forward_ram_bits, forwarding_mode)

    s.connect(s.address_valid_table.write_call[0], s.register_store_call)
    s.connect(s.address_valid_table.write_addr[0], s.register_store_id_)
    s.connect(s.address_valid_table.write_data[0], 0)
    s.connect(s.data_valid_table.write_call[0], s.register_store_call)
    s.connect(s.data_valid_table.write_addr[0], s.register_store_id_)
    s.connect(s.data_valid_table.write_data[0], 0)

    s.connect(s.store_address_table.write_call[0], s.enter_store_address_call)
    s.connect(s.store_address_table.write_addr[0], s.enter_store_address_id_)
    s.connect(s.store_address_table.write_data[0].addr,
              s.enter_store_address_addr)
    s.connect(s.store_address_table.write_data[0].size,
              s.enter_store_address_size)
    s.connect(s.address_valid_table.write_call[1], s.enter_store_address_call)
    s.connect(s.address_valid_table.write_addr[1], s.enter_store_address_id_)
    s.connect(s.address_valid_table.write_data[1], 1)

    s.connect(s.store_data_table.write_call[0], s.enter_store_data_call)
    s.connect(s.store_data_table.write_addr[0], s.enter_store_data_id_)
    s.connect(s.store_data_table.write_data[0], s.enter_store_data_data)
    s.connect(s.data_valid_table.write_call[1], s.enter_store_data_call)
    s.connect(s.data_valid_table.write_addr[1], s.enter_store_data_id_)
    s.connect(s.data_valid_table.write_data[1], 1)

    s.connect_m(s.memory_arbiter.recv_load, s.recv_load)
    s.connect_m(s.memory_arbiter.send_load, s.send_load)
    s.connect(s.store_address_table.read_addr[0], s.send_store_id_)
    s.connect(s.store_data_table.read_addr[0], s.send_store_id_)
    s.connect(s.memory_arbiter.send_store_addr,
              s.store_address_table.read_data[0].addr)
    s.connect(s.memory_arbiter.send_store_size,
              s.store_address_table.read_data[0].size)
    s.connect(s.memory_arbiter.send_store_data, s.store_data_table.read_data[0])
    s.connect(s.memory_arbiter.send_store_call, s.send_store_call)
    s.connect(s.send_store_rdy, s.memory_arbiter.send_store_rdy)

    s.connect(s.data_valid_table.read_addr[0], s.store_data_available_id_)
    s.connect(s.store_data_available_ret, s.data_valid_table.read_data[0])

    s.connect(s.store_address_table.set_call, 0)
    for port in s.store_address_table.set_in_:
      s.connect(port, 0)
    s.connect(s.address_valid_table.set_call, 0)
    for port in s.address_valid_table.set_in_:
      s.connect(port, 0)
    s.connect(s.data_valid_table.set_call, 0)
    for port in s.data_valid_table.set_in_:
      s.connect(port, 0)

  def add_store_forwarding(s, ram_bits, mode):
    """Track store age and guard forwarding to ordinary aligned RAM."""
    seq_nbits = s.interface.SeqNbits
    slots = s.interface.nslots
    addr_bits = s.interface.Addr.nbits
    s.forward_blockers = Wire(slots)
    s.forward_store_addr = [Wire(s.interface.Addr) for _ in range(slots)]
    s.forward_store_size = [Wire(s.interface.Size) for _ in range(slots)]
    s.forward_age = [Wire(seq_nbits) for _ in range(slots)]
    s.forward_newer = [Wire(slots) for _ in range(slots)]
    s.forward_load_allowed = Wire(1)

    for i in range(slots):
      s.connect(s.forward_store_addr[i], s.store_address_table.dump_out[i].addr)
      s.connect(s.forward_store_size[i], s.store_address_table.dump_out[i].size)

      @s.combinational
      def check_store(i=i):
        addr = s.forward_store_addr[i]
        size = s.forward_store_size[i]
        live = s.store_pending_live_mask[i]
        known = s.address_valid_table.dump_out[i]
        aligned = (concat(Bits(1, 0), addr[0:3]) & (size - 1)) == 0
        normal_ram = addr[ram_bits:addr_bits] == 0 and aligned
        s.forward_blockers[i].v = live and (
            not known or (s.older_store[i] and not normal_ram))
        s.forward_age[i].v = s.store_seq[i].read_data - s.get_head_seq

      @s.combinational
      def newer_stores(i=i):
        for j in range(slots):
          s.forward_newer[i][j].v = s.forward_age[j] > s.forward_age[i]

    @s.combinational
    def check_load():
      addr = s.store_pending_addr
      size = s.store_pending_size
      s.forward_load_allowed.v = (
          s.forward_blockers == 0 and addr[ram_bits:addr_bits] == 0 and
          (concat(Bits(1, 0), addr[0:3]) & (size - 1)) == 0)

    if mode == StoreForwardingMode.SINGLE:
      s.add_single_store_forwarding()
    else:
      s.add_byte_store_forwarding(ram_bits)

  def add_single_store_forwarding(s):
    """Forward when the youngest older overlap covers the entire load."""
    slots = s.interface.nslots
    s.forward_candidates = Wire(slots)
    s.forward_winner = Wire(slots)
    s.forward_word = Wire(64)
    s.forward_offset = Wire(3)

    for i in range(slots):

      @s.combinational
      def match_store(i=i):
        s.forward_candidates[i].v = s.older_store[i] and s.overlapped_and_live[i]

      @s.combinational
      def select_store(i=i):
        # Overlapping naturally aligned accesses are nested when the
        # store is at least as wide as the load.
        s.forward_winner[i].v = (
            s.forward_candidates[i] and
            (s.forward_candidates & s.forward_newer[i]) == 0 and
            s.forward_store_size[i] >= s.store_pending_size and
            s.data_valid_table.dump_out[i])

    @s.combinational
    def select_data():
      word = Bits(64, 0)
      offset = Bits(3, 0)
      for i in range(slots):
        if s.forward_winner[i]:
          word = word | s.store_data_table.dump_out[i]
          offset = offset | s.forward_store_addr[i][0:3]
      s.forward_word.v = word
      s.forward_offset.v = s.store_pending_addr[0:3] - offset

    @s.combinational
    def forward():
      s.store_pending_forward_valid.v = (
          s.forward_load_allowed and s.forward_winner != 0)
      s.store_pending_forward_data.v = s.forward_word >> concat(
          s.forward_offset, Bits(3, 0))

  def add_byte_store_forwarding(s, ram_bits):
    """Merge byte lanes from the youngest older writer for each lane."""
    slots = s.interface.nslots
    # Keep the word index non-empty even for an eight-byte RAM window.
    word_bits = max(4, ram_bits)
    s.forward_candidates = Wire(slots)
    s.forward_store_mask = [Wire(8) for _ in range(slots)]
    s.forward_store_word = [Wire(64) for _ in range(slots)]
    s.forward_hits = [Wire(slots) for _ in range(8)]
    s.forward_coverage = Wire(8)
    s.forward_word = Wire(64)
    s.forward_load_mask = Wire(8)

    for i in range(slots):

      @s.combinational
      def align_store(i=i):
        addr = s.forward_store_addr[i]
        size = s.forward_store_size[i]
        s.forward_candidates[i].v = (
            s.store_pending_live_mask[i] and s.address_valid_table.dump_out[i] and
            s.older_store[i] and addr[3:word_bits] == s.store_pending_addr[3:word_bits])
        s.forward_store_mask[i].v = ((Bits(8, 1) << size) - 1) << addr[0:3]
        s.forward_store_word[i].v = (
            s.store_data_table.dump_out[i] << concat(addr[0:3], Bits(3, 0)))

    for lane in range(8):

      @s.combinational
      def find_writers(lane=lane):
        for i in range(slots):
          s.forward_hits[lane][i].v = (
              s.forward_candidates[i] and s.forward_store_mask[i][lane])

      @s.combinational
      def select_byte(lane=lane, low=lane * 8, high=(lane + 1) * 8):
        # A younger store with missing data still masks older writers.
        data = Bits(8, 0)
        ready = Bits(1, 0)
        for i in range(slots):
          if (s.forward_hits[lane][i] and
              (s.forward_hits[lane] & s.forward_newer[i]) == 0 and
              s.data_valid_table.dump_out[i]):
            data = data | s.forward_store_word[i][low:high]
            ready = Bits(1, 1)
        s.forward_word[low:high].v = data
        s.forward_coverage[lane].v = ready

    @s.combinational
    def forward():
      addr = s.store_pending_addr
      s.forward_load_mask.v = ((Bits(8, 1) << s.store_pending_size) - 1) << addr[0:3]
      s.store_pending_forward_valid.v = (
          s.forward_load_allowed and
          (s.forward_load_mask & s.forward_coverage) == s.forward_load_mask)
      s.store_pending_forward_data.v = s.forward_word >> concat(addr[0:3], Bits(3, 0))
