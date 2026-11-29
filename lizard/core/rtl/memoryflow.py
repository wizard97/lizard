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


def StorePendingSpec(nslots, addr_type, size_type, seq_nbits=0):
  args = {'live_mask': Bits(nslots), 'addr': addr_type, 'size': size_type}
  if seq_nbits:
    args['seq'] = Bits(seq_nbits)
  return MethodSpec('store_pending', args=args, rets={'pending': Bits(1)},
                    call=False, rdy=False)


def EnterStoreAddressSpec(store_id_type, addr_type, size_type, seq_nbits=0):
  args = {'id_': store_id_type, 'addr': addr_type, 'size': size_type}
  if seq_nbits:
    args['seq'] = Bits(seq_nbits)
  return MethodSpec('enter_store_address', args=args, rets=None,
                    call=True, rdy=False)


class MemoryFlowManagerInterface(Interface):

  def __init__(s, addr_len, max_size, nslots, seq_nbits=0):
    s.nslots = nslots
    s.SeqNbits = seq_nbits
    s.max_size = max_size
    s.StoreID = canonicalize_type(clog2nz(nslots))
    s.Addr = canonicalize_type(addr_len)
    s.Size = canonicalize_type(clog2nz(max_size + 1))
    # size is in bytes
    s.Data = Bits(max_size * 8)

    super(MemoryFlowManagerInterface, s).__init__([
        StorePendingSpec(nslots, s.Addr, s.Size, seq_nbits),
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


class MemoryFlowManager(Model):
  """Track pending store addresses and data and arbitrate memory requests.

  When the interface carries ROB sequences, only stores older than the
  querying load participate in the overlap check.
  """

  def __init__(s, interface, MemMsg, store_credits):
    UseInterface(s, interface)

    s.store_address_table = RegisterFile(
        AddrSizePair(s.interface.Addr.nbits, s.interface.Size.nbits),
        s.interface.nslots, 1, 1, False, False, reset_data=False)
    s.address_valid_table = RegisterFile(
        Bits(1), s.interface.nslots, 0, 2, False, False,
        [0] * s.interface.nslots)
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
