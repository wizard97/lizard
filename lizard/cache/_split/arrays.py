"""Tag, replacement and banked data SRAMs for split-port probes."""

from pymtl import Model, Bits, Wire, concat
from lizard.util.rtl.interface import Interface, UseInterface
from .layout import BANK_ROW_BITS
from ..interface import DCacheInterface, WORD_BYTES, WORD_BITS, OFFSET_BITS
from ..common import CacheArray, ALL_LANES, VALID_CLEAN, VALID_DIRTY, OFFSET_PAD
from .methods import probe_methods, service_method


class CacheArrays(Model):
  """Arbitrate load, store and maintenance access to tags and data banks.

  layout supplies the way count, bank geometry and address slices.
  inspect adds a simulation-only byte lookup across all ways.
  mask_only_writes ties the bank enable high and gates writes per byte.
  """

  def __init__(s, layout, inspect, mask_only_writes=False):
    methods = probe_methods(layout) + [service_method(layout)]
    if inspect:
      methods.append(DCacheInterface(layout.address_bits, inspect=True)['inspect'])
    UseInterface(s, Interface(methods))
    build_tags(s, layout, inspect)
    build_data_banks(s, layout, inspect, int(mask_only_writes))


def build_tags(s, layout, inspect):
  """Build mirrored tags on s using layout. inspect adds a read on the load copy."""
  sb, tb = layout.set_bits, layout.tag_bits
  ways, other = layout.ways, layout.ways - 1
  s.ld_way = Wire(1)
  s.st_way = Wire(1)
  s.ld_victim = Wire(1)
  s.st_victim = Wire(1)

  # Mirrored metadata gives load and store probes independent read ports.
  s.ltags = [CacheArray(tb+2, sb, inspect=inspect) for _ in range(ways)]
  s.stags = [CacheArray(tb+2, sb) for _ in range(ways)]
  s.ltag = [Wire(tb+2) for _ in range(ways)]
  s.stag = [Wire(tb+2) for _ in range(ways)]
  s.lhits = Wire(ways)
  s.shits = Wire(ways)
  s.meta_index = Wire(sb)
  s.meta_data = Wire(tb+2)
  s.meta_en = Wire(1)
  s.meta_way = Wire(1)
  s.connect(s.compare_ld_way, s.ld_victim)
  s.connect(s.compare_st_way, s.st_victim)
  for w in range(ways):
    s.connect(s.ltag[w], s.ltags[w].read_data)
    s.connect(s.stag[w], s.stags[w].read_data)
    for ram in (s.ltags[w], s.stags[w]):
      s.connect(ram.write_addr, s.meta_index)
      s.connect(ram.write_data, s.meta_data)
    s.connect(s.stags[w].lookup_call, s.lookup_store_call)
    s.connect(s.stags[w].lookup_index, s.lookup_store_index)

    @s.combinational
    def metadata(w=w):
      s.ltags[w].lookup_call.v = s.lookup_load_call or s.service_scan_read
      s.ltags[w].lookup_index.v = s.service_scan if s.service_scan_read else s.lookup_load_index
      s.ltags[w].write_call.v = s.meta_en and (s.service_clear or s.meta_way == w)
      s.stags[w].write_call.v = s.meta_en and (s.service_clear or s.meta_way == w)
      s.lhits[w].v = s.ltag[w][tb+1] and s.ltag[w][0:tb] == s.compare_load_tag
      s.shits[w].v = s.stag[w][tb+1] and s.stag[w][0:tb] == s.compare_store_tag

  # Metadata packs valid and dirty above the tag. Clear the victim while filling and
  # publish the new tag only on the final beat.
  @s.combinational
  def tags():
    s.compare_ld_hit.v = s.compare_load_valid and s.lhits != 0
    s.compare_st_hit.v = s.compare_store_valid and s.shits != 0
    s.ld_way.v = ways == 2 and s.lhits[other]
    s.st_way.v = ways == 2 and s.shits[other]
    s.compare_dirty.v = s.stag[s.st_way][tb]
    s.service_scan_tag.v = s.ltag[s.service_scan_way]
    s.compare_ld_meta.v = s.ltag[s.ld_victim]
    s.compare_st_meta.v = s.stag[s.st_victim]
    s.meta_en.v = s.service_clear or s.service_fill or (s.update_call and not s.compare_dirty) or s.service_clean
    s.meta_index.v = (s.service_scan if s.service_clear or s.service_clean else
                      s.service_active if s.service_fill else s.update_index)
    s.meta_way.v = s.service_way if s.service_fill or s.service_clean else s.st_way
    s.meta_data.v = 0
    if s.service_clean:
      s.meta_data.v = concat(Bits(2, VALID_CLEAN), s.service_victim_tag)
    elif s.service_install:
      s.meta_data.v = concat(Bits(1, 1), s.service_dirty, s.service_tag)
    elif not s.service_clear and not s.service_fill:
      s.meta_data.v = concat(Bits(2, VALID_DIRTY), s.update_tag)

  if ways == 2:
    s.lnext = CacheArray(1, sb)
    s.snext = CacheArray(1, sb)
    s.connect(s.lnext.lookup_call, s.lookup_load_call)
    s.connect(s.lnext.lookup_index, s.lookup_load_index)
    s.connect(s.snext.lookup_call, s.lookup_store_call)
    s.connect(s.snext.lookup_index, s.lookup_store_index)

    # Prefer an invalid way. After installing a line, point both replacement RAMs at
    # the other way. Hits leave this choice unchanged.
    @s.combinational
    def replacement():
      s.lnext.write_call.v = s.service_clear or s.service_install
      s.lnext.write_addr.v = s.service_scan if s.service_clear else s.service_active
      s.lnext.write_data.v = not s.service_clear and not s.service_way
      s.snext.write_call.v = s.lnext.write_call
      s.snext.write_addr.v = s.lnext.write_addr
      s.snext.write_data.v = s.lnext.write_data
      s.ld_victim.v = s.ltag[0][tb+1] and (not s.ltag[1][tb+1] or s.lnext.read_data)
      s.st_victim.v = s.stag[0][tb+1] and (not s.stag[1][tb+1] or s.snext.read_data)
  else:
    s.connect(s.ld_victim, 0)
    s.connect(s.st_victim, 0)


def build_data_banks(s, layout, inspect, mask_only_writes):
  """Build the banks on s from layout, with an optional inspect port.

  mask_only_writes removes the redundant bank-wide write enable.
  Low set bits select a bank. Upper set bits and the beat select its row.
  """
  sb = layout.set_bits
  bank_bits, banks = layout.bank_bits, layout.banks
  ways, other = layout.ways, layout.ways - 1
  bank_mask, total_banks = banks - 1, ways * banks
  mux_bits = layout.mux_bits
  s.read_mux = Wire(mux_bits)
  s.victim_mux = Wire(mux_bits)
  line_bits, address_bits, tb = layout.line_bits, layout.address_bits, layout.tag_bits

  # A victim read steals only its own bank. Data and tags are registered
  # together, and a colliding probe replays instead of using undefined RAM data.
  s.banks = [CacheArray(WORD_BITS, BANK_ROW_BITS, inspect=inspect, masked=True)
             for _ in range(total_banks)]
  s.engine_row = Wire(BANK_ROW_BITS)
  s.store_row = Wire(BANK_ROW_BITS)
  s.bank_words = [Wire(WORD_BITS) for _ in range(total_banks)]
  for n in range(total_banks):
    s.connect(s.bank_words[n], s.banks[n].read_data)

    @s.combinational
    def bank(n=n, w=n//banks, b=n%banks):
      victim = s.service_victim_read and (s.service_active & bank_mask) == b
      load = s.lookup_load_call and (s.lookup_load_index & bank_mask) == b
      fill = s.service_fill and (s.service_active & bank_mask) == b
      store = s.update_call and (s.update_index & bank_mask) == b
      s.banks[n].lookup_call.v = (victim and s.service_way == w) or load
      s.banks[n].lookup_index.v = s.engine_row if victim else s.lookup_load_row
      s.banks[n].write_addr.v = s.engine_row if fill else s.store_row
      s.banks[n].write_data.v = s.service_data if fill else s.update_data
      # The mask is zero for every inactive bank and way, so a masked SRAM
      # can safely keep its bank-wide enable high even on idle cycles.
      s.banks[n].write_call.v = mask_only_writes or fill or store
      s.banks[n].write_mask.v = (ALL_LANES if fill and s.service_way == w else
                           s.update_mask if store and s.st_way == w else 0)

  # The simulator reads a byte without consuming a probe port. Omit this
  # asynchronous read from FPGA builds.
  if inspect:
    row_lo = line_bits + bank_bits
    row_hi = line_bits + sb
    s.inspect_hits = Wire(ways)
    s.inspect_words = [Wire(WORD_BITS) for _ in range(total_banks)]
    s.inspect_word = Wire(WORD_BITS)
    s.inspect_way = Wire(1)
    s.inspect_mux = Wire(mux_bits)
    s.inspect_row = Wire(BANK_ROW_BITS)
    for w in range(ways):
      s.connect(s.ltags[w].inspect_index, s.inspect_address[line_bits:line_bits+sb])
    for n in range(total_banks):
      s.connect(s.banks[n].inspect_index, s.inspect_row)
      s.connect(s.inspect_words[n], s.banks[n].inspect_word)

    @s.combinational
    def inspect_cache():
      for w in range(ways):
        s.inspect_hits[w].v = (s.ltags[w].inspect_word[tb+1] and
                               s.ltags[w].inspect_word[0:tb] == s.inspect_address[line_bits+sb:address_bits])
      s.inspect_way.v = ways == 2 and s.inspect_hits[other]
      s.inspect_row.v = concat(s.inspect_address[row_lo:row_hi],
                               s.inspect_address[OFFSET_BITS:line_bits])
      s.inspect_word.v = s.inspect_words[s.inspect_mux]
      s.inspect_byte[8].v = s.inspect_hits != 0
      for b in range(WORD_BYTES):
        if concat(Bits(OFFSET_PAD, 0), s.inspect_address[0:OFFSET_BITS]) == b:
          s.inspect_byte[0:8].v = s.inspect_word[b*8:b*8+8]

  @s.combinational
  def rows():
    s.engine_row.v = concat(s.service_active[bank_bits:sb], s.service_beat)
    s.store_row.v = concat(s.update_index[bank_bits:sb], s.update_beat)
    s.compare_word.v = s.bank_words[s.read_mux]
    s.service_victim.v = s.bank_words[s.victim_mux]

  # Bank count and associativity are powers of two. Avoid zero-width slices
  # in the smallest configurations, which have only one bank per way.
  if banks == 1:
    @s.combinational
    def one_bank():
      s.read_mux.v = s.ld_way
      s.victim_mux.v = s.service_way
    if inspect:
      @s.combinational
      def inspect_one_bank():
        s.inspect_mux.v = s.inspect_way
  elif ways == 1:
    @s.combinational
    def one_way():
      s.read_mux.v = s.compare_bank[0:bank_bits]
      s.victim_mux.v = s.service_active[0:bank_bits]
    if inspect:
      s.connect(s.inspect_mux, s.inspect_address[line_bits:row_lo])
  else:
    @s.combinational
    def select_bank():
      s.read_mux.v = concat(s.ld_way, s.compare_bank[0:bank_bits])
      s.victim_mux.v = concat(s.service_way, s.service_active[0:bank_bits])
    if inspect:
      @s.combinational
      def inspect_bank():
        s.inspect_mux.v = concat(s.inspect_way, s.inspect_address[line_bits:row_lo])
