from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.types import canonicalize_type
from lizard.util.rtl.registerfile import RegisterFile
from lizard.util.rtl.overlap_checker import AlignedOverlapChecker, OverlapChecker, OverlapCheckerInterface
from lizard.util.rtl.logic import LogicOperatorInterface, Or
from lizard.core.rtl.memory_arbiter import MemoryArbiterInterface, MemoryArbiter
from lizard.mem.rtl.memory_bus import split_data_port_methods
from lizard.bitutil import clog2, clog2nz
from lizard.bitutil.bit_struct_generator import *


def store_pending_method(addr, size, nslots, forward=False):
  results = {'pending': Bits(1)}
  if forward:
    results.update(forward_valid=Bits(1), forward_data=Bits(64))
  return MethodSpec(
      'store_pending',
      args={'live_mask': Bits(nslots), 'addr': addr, 'size': size},
      rets=results,
      call=False,
      rdy=False,
  )


class MemoryFlowManagerInterface(Interface):

  def __init__(s, addr_len, max_size, nslots, forward_ram_bits=0):
    s.nslots = nslots
    s.max_size = max_size
    s.StoreID = canonicalize_type(clog2nz(nslots))
    s.Addr = canonicalize_type(addr_len)
    s.Size = canonicalize_type(clog2nz(max_size + 1))
    # size is in bytes
    s.Data = Bits(max_size * 8)
    s.forward_ram_bits = forward_ram_bits

    super(MemoryFlowManagerInterface, s).__init__([
        store_pending_method(s.Addr, s.Size, nslots, bool(forward_ram_bits)),
        MethodSpec(
            'recv_load',
            args=None,
            rets={
                'data': s.Data,
            },
            call=True,
            rdy=True,
        ),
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
        MethodSpec(
            'send_load',
            args={
                'addr': s.Addr,
                'size': s.Size,
            },
            rets=None,
            call=True,
            rdy=True,
        ),
        MethodSpec(
            'register_store',
            args={
                'id_': s.StoreID,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
        MethodSpec(
            'enter_store_address',
            args={
                'id_': s.StoreID,
                'addr': s.Addr,
                'size': s.Size,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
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


class MemoryFlowManager(Model):

  def __init__(s, interface, MemMsg, store_credits=0, seq_nbits=0,
               split_data_ports=False):
    UseInterface(s, interface)

    if split_data_ports:
      data_methods = split_data_port_methods(MemMsg)
    else:
      data_methods = (
          MethodSpec('mb_send', {'msg': MemMsg.req}, None),
          MethodSpec('mb_recv', None, {'msg': MemMsg.resp}),
      )
    s.require(*data_methods)

    s.store_address_table = RegisterFile(
        AddrSizePair(s.interface.Addr.nbits, s.interface.Size.nbits),
        s.interface.nslots, 1, 1, False, False)
    s.address_valid_table = RegisterFile(
        Bits(1), s.interface.nslots, 0, 2, False, False,
        [0] * s.interface.nslots)
    s.store_data_table = RegisterFile(s.interface.Data, s.interface.nslots, 1,
                                      1, False, False)
    s.data_valid_table = RegisterFile(
        Bits(1), s.interface.nslots, 1, 2, False, False,
        [0] * s.interface.nslots)
    overlap = AlignedOverlapChecker if store_credits else OverlapChecker
    s.overlap_checkers = [
        overlap(
            OverlapCheckerInterface(s.interface.Addr.nbits,
                                    s.interface.max_size))
        for _ in range(s.interface.nslots)
    ]
    s.memory_arbiter = MemoryArbiter(
        MemoryArbiterInterface(s.interface.Addr, s.interface.Size,
                               s.interface.Data), MemMsg, store_credits,
        split_data_ports=split_data_ports)
    if store_credits:
      s.send_load_tag = InPort(2)
      s.recv_load_tag = OutPort(2)
      s.core_turnover = InPort(1)
      s.connect(s.memory_arbiter.send_load_tag, s.send_load_tag)
      s.connect(s.recv_load_tag, s.memory_arbiter.recv_load_tag)
      s.connect(s.memory_arbiter.core_turnover, s.core_turnover)
    for method in data_methods:
      s.connect_m(getattr(s.memory_arbiter, method.name), getattr(s, method.name))
    s.connect_m(s.memory_arbiter.store_acks_outstanding,
                s.store_acks_outstanding)

    if seq_nbits:
      s.rob_head = InPort(seq_nbits)
      s.address_seq = InPort(seq_nbits)
      s.store_seq = [Wire(seq_nbits) for _ in range(s.interface.nslots)]
      s.older_store = [Wire(1) for _ in range(s.interface.nslots)]
      s.access_wrapped = Wire(1)

      @s.combinational
      def access_age():
        s.access_wrapped.v = s.address_seq < s.rob_head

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

      if seq_nbits:
        @s.tick_rtl
        def record_store_age(i=i):
          if s.enter_store_address_call and s.enter_store_address_id_ == i:
            s.store_seq[i].n = s.address_seq

        @s.combinational
        def check_age(i=i):
          # Compare live ROB entries in program order, accounting for wrap.
          s.older_store[i].v = ((s.store_seq[i] < s.address_seq) ^
                                (s.store_seq[i] < s.rob_head) ^
                                s.access_wrapped)

        @s.combinational
        def check_overlapped(i=i):
          s.overlapped_and_live[i].v = not s.overlap_checkers[
              i].check_disjoint and s.store_pending_live_mask[
                  i] and s.address_valid_table.dump_out[i] and s.older_store[i]
      else:

        @s.combinational
        def check_overlapped(i=i):
          s.overlapped_and_live[i].v = not s.overlap_checkers[
              i].check_disjoint and s.store_pending_live_mask[
                  i] and s.address_valid_table.dump_out[i]

    s.connect(s.store_pending_pending, s.or_.op_out)
    if s.interface.forward_ram_bits:
      assert seq_nbits and s.interface.max_size == 8
      s.add_store_forwarding(seq_nbits)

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
    s.connect(s.store_data_table.set_call, 0)
    for port in s.store_data_table.set_in_:
      s.connect(port, 0)
    s.connect(s.data_valid_table.set_call, 0)
    for port in s.data_valid_table.set_in_:
      s.connect(port, 0)

  def add_store_forwarding(s, seq_nbits):
    slots = s.interface.nslots
    ram_bits = s.interface.forward_ram_bits
    addr_bits = s.interface.Addr.nbits
    s.forward_blockers = Wire(slots)
    s.forward_candidates = Wire(slots)
    s.forward_store_addr = [Wire(s.interface.Addr) for _ in range(slots)]
    s.forward_store_size = [Wire(s.interface.Size) for _ in range(slots)]
    s.forward_store_mask = [Wire(8) for _ in range(slots)]
    s.forward_store_word = [Wire(64) for _ in range(slots)]
    s.forward_age = [Wire(seq_nbits) for _ in range(slots)]
    s.forward_newer = [Wire(slots) for _ in range(slots)]
    s.forward_hits = [Wire(slots) for _ in range(8)]
    s.forward_coverage = Wire(8)
    s.forward_word = Wire(64)
    s.forward_load_mask = Wire(8)

    for i in range(slots):
      s.connect(s.forward_store_addr[i], s.store_address_table.dump_out[i].addr)
      s.connect(s.forward_store_size[i], s.store_address_table.dump_out[i].size)

      @s.combinational
      def match_store(i=i):
        addr = s.forward_store_addr[i]
        size = s.forward_store_size[i]
        live = s.store_pending_live_mask[i]
        known = s.address_valid_table.dump_out[i]
        aligned = (concat(Bits(1, 0), addr[0:3]) & (size - 1)) == 0
        normal_ram = addr[ram_bits:addr_bits] == 0 and aligned
        s.forward_blockers[i].v = live and (
            not known or (s.older_store[i] and not normal_ram))
        s.forward_candidates[i].v = (live and known and s.older_store[i] and
            addr[3:ram_bits] == s.store_pending_addr[3:ram_bits])
        s.forward_age[i].v = s.store_seq[i] - s.rob_head
        s.forward_store_mask[i].v = ((Bits(8, 1) << size) - 1) << addr[0:3]
        s.forward_store_word[i].v = (
            s.store_data_table.dump_out[i] << concat(addr[0:3], Bits(3, 0)))

      @s.combinational
      def newer_stores(i=i):
        for j in range(slots):
          s.forward_newer[i][j].v = s.forward_age[j] > s.forward_age[i]

    for lane in range(8):
      @s.combinational
      def find_writers(lane=lane):
        for i in range(slots):
          s.forward_hits[lane][i].v = (
              s.forward_candidates[i] and s.forward_store_mask[i][lane])

      @s.combinational
      def select_byte(lane=lane, low=lane * 8, high=(lane + 1) * 8):
        # Select the youngest writer even if its data has yet to arrive.
        # An older ready store must not substitute a stale byte.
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
      size = s.store_pending_size
      s.forward_load_mask.v = ((Bits(8, 1) << size) - 1) << addr[0:3]
      s.store_pending_forward_valid.v = (
          s.forward_blockers == 0 and addr[ram_bits:addr_bits] == 0 and
          (concat(Bits(1, 0), addr[0:3]) & (size - 1)) == 0 and
          (s.forward_load_mask & s.forward_coverage) == s.forward_load_mask)
      s.store_pending_forward_data.v = s.forward_word >> concat(addr[0:3], Bits(3, 0))
