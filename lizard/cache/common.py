"""MemoryBus fields and synchronous storage shared by the FPGA caches."""

from pymtl import *
from lizard.util.rtl.interface import Interface, UseInterface
from lizard.util.rtl.method import MethodSpec
from lizard.util.rtl.sync_ram import SynchronousRAM, SynchronousRAMInterface
from .interface import (
    Memory, WORD_BYTES, WORD_BITS, ADDR_BITS, OFFSET_BITS, LEN_BITS, STATUS_BITS,
    WRITE_BIT, LOAD_TAG_BIT, field_slice)


# Capacity is specified in 16-byte units, independently of the line size.
CAPACITY_UNIT_BITS = 4

# Lane masks start at byte zero and shift by the request's byte offset.
BYTE_MASK = (1 << 1) - 1
HALFWORD_MASK = (1 << 2) - 1
WORD32_MASK = (1 << 4) - 1
ALL_LANES = (1 << WORD_BYTES) - 1

# Metadata stores valid above dirty.
VALID_CLEAN = 0b10
VALID_DIRTY = 0b11

# PyMTL translates loop indices as 32-bit integers.
LOOP_BITS = 32
OFFSET_PAD = LOOP_BITS - OFFSET_BITS


def geometry(index_bits, line_bits, ways, address_bits):
  """Compute set, beat and tag widths in bits.

  A cache holds 16 << index_bits bytes in 1 << line_bits byte lines.
  Each set has ways lines. Only the low address_bits bits are cacheable.
  """
  assert ways in (1, 2, 4) and line_bits >= 4
  set_bits = index_bits + CAPACITY_UNIT_BITS - line_bits - (ways.bit_length() - 1)
  tag_bits = address_bits - set_bits - line_bits
  assert set_bits > 0 and tag_bits > 0 and address_bits < Memory.addr_nbits
  return set_bits, line_bits - OFFSET_BITS, tag_bits


class CacheArray(Model):
  """Adapt one synchronous read port and one write port to scalar methods.

  width gives the number of bits per word. index_bits selects the depth
  in words as 1 << index_bits. distributed requests distributed RAM.
  inspect adds an asynchronous simulation read. masked enables a write
  mask with one bit per byte. An idle lookup holds the previous result.
  """

  def __init__(s, width, index_bits, distributed=False, inspect=False, masked=False):
    ram = SynchronousRAMInterface(width, 1 << index_bits, 1, 1, read_enable=True,
                                  byte_enable=masked, inspect=inspect)
    methods = [MethodSpec('lookup', args={'index': index_bits}, rdy=False),
               MethodSpec('read', rets={'data': width}, call=False, rdy=False),
               MethodSpec('write', args=ram['write'].args, rdy=False)]
    if inspect:
      methods.append(ram['inspect'])
    UseInterface(s, Interface(methods))
    s.ram = SynchronousRAM(ram)
    if distributed:
      s.ram.vannotate_arrays = {'regs': '(* ram_style = "distributed" *)'}
    s.connect_m(s.ram.set_read_address[0], s.lookup, {'index': 'addr'})
    s.connect_m(s.read, s.ram.read_result[0])
    s.connect_m(s.ram.write[0], s.write)
    if inspect:
      s.connect_m(s.inspect, s.ram.inspect)


class Access(Model):
  """Decode the alignment, byte mask and shifted data of a request.

  decode shifts the data in req into the lanes selected by req.addr.
  address_bits sets the cacheable address range from zero through
  (1 << address_bits) - 1. A zero length denotes a full word.
  """

  def __init__(s, address_bits):
    UseInterface(s, Interface([MethodSpec(
        'decode', args={'req': Memory.req},
        rets={'aligned': 1, 'in_range': 1, 'mask': WORD_BYTES, 'data': WORD_BITS},
        call=False, rdy=False)]))
    addr = Memory.req.addr
    byte_offset = field_slice(addr, 0, OFFSET_BITS)
    high = field_slice(addr, address_bits, ADDR_BITS)
    half_offset = field_slice(addr, 0, 1)
    word_offset = field_slice(addr, 0, 2)
    s.lanes = Wire(WORD_BYTES)

    @s.combinational
    def decode():
      length = Bits(LEN_BITS, 0)
      length = s.decode_req.len_
      offset = Bits(OFFSET_BITS, 0)
      offset = s.decode_req[byte_offset]
      s.decode_in_range.v = s.decode_req[high] == 0
      s.decode_aligned.v = ((length == 0 and offset == 0) or length == 1 or
                            (length == 2 and not s.decode_req[half_offset]) or
                            (length == 4 and s.decode_req[word_offset] == 0))
      s.lanes.v = (BYTE_MASK if length == 1 else HALFWORD_MASK if length == 2 else
                   WORD32_MASK if length == 4 else ALL_LANES)

      # The mask moves in bytes. Shift the payload by eight times the offset to line
      # it up with the same lanes.
      s.decode_mask.v = s.lanes << offset
      s.decode_data.v = s.decode_req.data << concat(offset, Bits(OFFSET_BITS, 0))


class Reply(Model):
  """Format a response from the original request, status and aligned word.

  pack takes req for the byte offset, length and both tag bits, word
  for the aligned data, and status for the result code. Writes and
  failed reads return zero data.
  """

  def __init__(s):
    UseInterface(s, Interface([MethodSpec(
        'pack', args={'req': Memory.req, 'status': STATUS_BITS, 'word': WORD_BITS},
        rets={'msg': Memory.resp}, call=False, rdy=False)]))
    byte_offset = field_slice(Memory.req.addr, 0, OFFSET_BITS)
    s.result = Wire(WORD_BITS)
    byte_pad = WORD_BITS - 8
    half_pad = WORD_BITS - 16
    word_pad = WORD_BITS - 32

    @s.combinational
    def pack():
      length = Bits(LEN_BITS, 0)
      length = s.pack_req.len_
      shifted = Bits(WORD_BITS, 0)
      shifted = s.pack_word >> concat(s.pack_req[byte_offset], Bits(OFFSET_BITS, 0))
      s.result.v = shifted
      if s.pack_req[WRITE_BIT] or s.pack_status != 0:
        s.result.v = 0
      elif length == 1:
        s.result.v = concat(Bits(byte_pad, 0), shifted[0:8])
      elif length == 2:
        s.result.v = concat(Bits(half_pad, 0), shifted[0:16])
      elif length == 4:
        s.result.v = concat(Bits(word_pad, 0), shifted[0:32])

      # Loads use the otherwise unused request data bit 0 as a second tag bit. Echo
      # it in the response test field, alongside the opaque tag.
      s.pack_msg.type_.v = s.pack_req.type_
      s.pack_msg.opaque.v = s.pack_req.opaque
      s.pack_msg.test.v = concat(Bits(1, 0), ~s.pack_req[WRITE_BIT] & s.pack_req[LOAD_TAG_BIT])
      s.pack_msg.stat.v = s.pack_status
      s.pack_msg.len_.v = 0 if s.pack_req[WRITE_BIT] else length
      s.pack_msg.data.v = s.result


class Merge(Model):
  """Merge a store into an existing word.

  merge takes the prior word, aligned store data and a byte mask.
  Each set bit in mask selects the corresponding byte of data.
  """

  def __init__(s):
    UseInterface(s, Interface([MethodSpec(
        'merge', args={'prior': WORD_BITS, 'data': WORD_BITS, 'mask': WORD_BYTES},
        rets={'word': WORD_BITS}, call=False, rdy=False)]))

    @s.combinational
    def merge():
      for b in range(WORD_BYTES):
        s.merge_word[8*b:8*b+8].v = s.merge_data[8*b:8*b+8] if s.merge_mask[b] else s.merge_prior[8*b:8*b+8]
