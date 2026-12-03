from pymtl import *
from lizard.bitutil import clog2
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.mux import Mux
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.async_ram import AsynchronousRAM, AsynchronousRAMInterface
from lizard.util.rtl.pipeline_stage import gen_valid_value_manager
from lizard.util.rtl.onehot import OneHotEncoder


class ReorderBufferInterface(Interface):

  def __init__(s, entry_type, num_entries, KillOpaqueType, KillArgType):
    s.EntryType = entry_type
    s.EntryIdx = clog2(num_entries)
    s.NumEntries = num_entries
    s.KillOpaqueType = KillOpaqueType
    s.KillArgType = KillArgType

    super(ReorderBufferInterface, s).__init__([
        MethodSpec(
            'add',
            args={
                'idx': s.EntryIdx,
                'value': s.EntryType,
                'kill_opaque': s.KillOpaqueType,
            },
            rets=None,
            call=True,
            rdy=False,
        ),
        MethodSpec(
            'check_done',
            args={
                'idx': s.EntryIdx,
            },
            rets={
                'is_rdy': Bits(1),
            },
            call=False,
            rdy=False,
        ),
        MethodSpec(
            'peek',
            args={
                'idx': s.EntryIdx,
            },
            rets={
                'value': s.EntryType,
            },
            call=False,
            rdy=False,
        ),
        MethodSpec(
            'free',
            args=None,
            rets=None,
            call=True,
            rdy=False,
        ),
        MethodSpec(
            'kill_notify',
            args={
                'msg': s.KillArgType,
            },
            rets=None,
            call=False,
            rdy=False),
    ])


class ReorderBuffer(Model):

  def __init__(s, interface, make_kill, dual_retire=False):
    UseInterface(s, interface)

    num_entries = s.interface.NumEntries
    entry_type = s.interface.EntryType
    # All the finished instructions are stored here:
    #s.entries_ = RegisterFile(entry_type, num_entries, 1, 1, False, False)
    if dual_retire:
      assert num_entries >= 4 and num_entries & (num_entries - 1) == 0
      s.even_entries = AsynchronousRAM(
          AsynchronousRAMInterface(entry_type, num_entries // 2, 1, 1))
      s.odd_entries = AsynchronousRAM(
          AsynchronousRAMInterface(entry_type, num_entries // 2, 1, 1))
    else:
      s.entries_ = AsynchronousRAM(
          AsynchronousRAMInterface(entry_type, num_entries, 1, 1))
    s.valids_ = [
        gen_valid_value_manager(make_kill)() for _ in range(num_entries)
    ]
    s.mux_done_ = Mux(Bits(1), num_entries)

    s.add_encoder_ = OneHotEncoder(num_entries, enable=True)
    s.free_encoder_ = OneHotEncoder(num_entries, enable=True)

    if dual_retire:
      s.free_second = InPort(1)
      s.next_value = OutPort(entry_type)
      s.next_done = OutPort(1)
      s.next_idx = Wire(s.interface.EntryIdx)
      s.next_encoder = OneHotEncoder(num_entries, enable=True)
      s.next_done_mux = Mux(Bits(1), num_entries)
      s.taking_entry = [Wire(1) for _ in range(num_entries)]
      s.connect(s.next_encoder.encode_number, s.next_idx)
      s.connect(s.next_encoder.encode_call, s.free_second)
      s.connect(s.next_done_mux.mux_select, s.next_idx)
      s.connect(s.next_done, s.next_done_mux.mux_out)

      @s.combinational
      def next_slot():
        s.next_idx.v = s.peek_idx + 1

      # Adjacent retire slots always use different banks, including wrap.
      addr_end = s.interface.EntryIdx
      for bank in (s.even_entries, s.odd_entries):
        s.connect(bank.write_addr[0], s.add_idx[1:addr_end])
        s.connect(bank.write_data[0], s.add_value)

      @s.combinational
      def bank_access(addr_end=addr_end):
        s.even_entries.write_call[0].v = s.add_call and not s.add_idx[0]
        s.odd_entries.write_call[0].v = s.add_call and s.add_idx[0]
        s.odd_entries.read_addr[0].v = s.peek_idx[1:addr_end]
        s.even_entries.read_addr[0].v = (s.next_idx[1:addr_end] if s.peek_idx[0]
                                        else s.peek_idx[1:addr_end])
        s.peek_value.v = (s.odd_entries.read_data[0] if s.peek_idx[0]
                          else s.even_entries.read_data[0])
        s.next_value.v = (s.even_entries.read_data[0] if s.peek_idx[0]
                          else s.odd_entries.read_data[0])

    # Connect enable to add encode
    s.connect(s.add_encoder_.encode_call, s.add_call)
    s.connect(s.add_encoder_.encode_number, s.add_idx)
    s.connect(s.free_encoder_.encode_call, s.free_call)
    s.connect(s.free_encoder_.encode_number, s.peek_idx)

    # Check done
    # Connect up the mux for check done method
    for i in range(num_entries):
      # Connect peek
      s.connect(s.mux_done_.mux_in_[i], s.valids_[i].peek_rdy)
      # Connect up add method
      s.connect(s.valids_[i].add_msg, s.add_kill_opaque)
      s.connect(s.valids_[i].add_call, s.add_encoder_.encode_onehot[i])
      # Connect up take method
      if dual_retire:
        s.connect(s.next_done_mux.mux_in_[i], s.valids_[i].peek_rdy)
        s.connect(s.valids_[i].take_call, s.taking_entry[i])

        @s.combinational
        def take_entry(i=i):
          s.taking_entry[i].v = (s.free_encoder_.encode_onehot[i] or
                                 s.next_encoder.encode_onehot[i])
      else:
        s.connect(s.valids_[i].take_call, s.free_encoder_.encode_onehot[i])
      # Connect kill_notify
      s.connect_m(s.valids_[i].kill_notify, s.kill_notify)

    s.connect(s.mux_done_.mux_select, s.check_done_idx)
    s.connect(s.check_done_is_rdy, s.mux_done_.mux_out)

    if not dual_retire:
      s.connect(s.entries_.write_call[0], s.add_call)
      s.connect(s.entries_.write_addr[0], s.add_idx)
      s.connect(s.entries_.write_data[0], s.add_value)
      s.connect(s.entries_.read_addr[0], s.peek_idx)
      s.connect(s.peek_value, s.entries_.read_data[0])

  def line_trace(s):
    return str(s.valids_.read_data)
