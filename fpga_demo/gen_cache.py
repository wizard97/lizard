"""Emit SystemVerilog for the two elaborated PyMTL caches, sharing RAM modules."""

from __future__ import print_function
import argparse
import re
from StringIO import StringIO

from pymtl.tools.translation import verilog

from lizard.cache import DirectMappedDCache, ICache, SplitPortDCache


def demo_caches(profile, inspect=False, hints=True, data_address_bits=23):
  """Build the instruction and data caches for one board profile.

  profile selects i9, ti375-doom or ti375. inspect adds an asynchronous
  D-cache byte read for the simulator. Leave it disabled for synthesis.
  hints=False suppresses the ti375 wakeup interface while retaining overlap.
  data_address_bits selects the Ti375 cacheable RAM range, not its capacity.
  """
  if profile == 'i9':
    if data_address_bits != 23:
      raise ValueError('Wider data addresses require Ti375')
    return (ICache(index_bits=10, line_bits=4, address_bits=23, ways=4),
            DirectMappedDCache(index_bits=10, line_bits=4, address_bits=23,
                               distributed=True, inspect=inspect))
  if profile in ('ti375', 'ti375-doom'):
    overlap = profile == 'ti375'
    # The 8 MiB cached SoC routes better with only the RAM10 byte enables.
    # Keep the bank enable on the wider map and the archived profiles.
    mask_only = overlap and not hints and data_address_bits == 23
    return (ICache(index_bits=11, line_bits=6, address_bits=23, ways=4),
            SplitPortDCache(index_bits=11, line_bits=6, address_bits=data_address_bits, ways=2,
                            overlap=overlap, hints=overlap and hints, inspect=inspect,
                            mask_only_writes=mask_only))
  raise ValueError('Unknown cache profile: {}'.format(profile))


def translate(models):
  """Emit RTL for the (top name, model) pairs in models, sharing child modules."""
  source = StringIO()
  emitted = set()

  # The separately generated processor may define the same Register/RAM names.
  def namespace_children(model):
    for child in model.get_submodules():
      child.class_name = "cache_" + child.class_name
      namespace_children(child)

  def emit(model):
    if model.class_name not in emitted:
      emitted.add(model.class_name)
      verilog.translate_module(model, source)
      for child in model.get_submodules():
        emit(child)

  for name, model in models:
    model.explicit_modulename = name
    model.elaborate()
    namespace_children(model)
    emit(model)
  # Normalize PyMTL output for the SystemVerilog board wrappers.
  rtl = re.sub(r'\b(?:wire|reg)\b', 'logic', source.getvalue())
  return re.sub(r'^`default_nettype[^\n]*\n', '', rtl, flags=re.M)


def board_ports(cache):
  """Yield the direction, port and board signal name for each port on cache."""
  fetch = isinstance(cache, ICache)
  bus = 'refill' if fetch else 'memory'
  names = dict(invalidate_instructions_call='invalidate', data_fence_request='fence_request',
               data_fence_done='fence_done', read_buffer_data='line_read_data',
               mem_send_msg=bus+'_request', mem_recv_msg=bus+'_response')
  for op in ('read', 'write'):
    names['take_'+op+'_rdy'] = 'line_'+op+'_valid'
    names['take_'+op+'_call'] = 'line_'+op+'_ready'
    names['take_'+op+'_address'] = 'line_'+op+'_address'
    names['finish_'+op+'_call'] = 'line_'+op+'_done'
    names['finish_'+op+'_failed'] = 'line_'+op+'_failed'
  names['take_write_data'] = 'line_write_data'
  for field in cache.events.spec.rets:
    prefix = '' if field.startswith(('hit_under_', 'writeback_')) else 'cache_'
    names['events_'+field] = prefix+field

  channels = dict(mem_send=bus, mem_recv=bus+'_response',
                  mb_send_0='request', mb_recv_0='response',
                  mb_send_1='request', mb_recv_1='response',
                  mb_send_load='load', mb_recv_load='response',
                  mb_send_store='store', mb_recv_store='store_ack')
  for method, channel in channels.items():
    names[method+'_call'] = channel+'_call'
    names[method+'_rdy'] = channel+'_ready'
    if method.startswith('mb_'):
      names[method+'_msg'] = channel+'_request' if channel in ('load', 'store') else channel

  for direction, signals in [('input', cache.get_inports()), ('output', cache.get_outports())]:
    for port in sorted(signals, key=lambda p: p.name):
      yield direction, port, names.get(port.name, port.name)


def board_module(name, cache):
  """Emit a combinational SystemVerilog wrapper for an elaborated cache.

  name supplies the suffix of the lizard_ module name. cache supplies
  the translated class name, ports and fixed index width.
  """
  ports, connections = [], []
  for direction, port, signal in board_ports(cache):
    ports.append('    %s wire [%d:0] %s' % (direction, port.nbits-1, signal))
    if port.name in ('take_read_call', 'take_write_call'):
      signal += ' && ' + signal.replace('_ready', '_valid')
    connections.append('    .%s(%s)' % (port.name, signal))
  return """module lizard_{name} #(parameter integer INDEX_BITS = {bits}) (
{ports}
);
  if (INDEX_BITS != {bits}) begin : wrong_size
`ifdef YOSYS
    cache_size_mismatch_regenerate_{name} invalid_size();
`else
    initial $error("Regenerate {name} for the requested capacity");
`endif
  end
  {rtl} cache (
{connections}
  );
endmodule
""".format(name=name, bits=cache.index_bits, rtl=cache.class_name,
           ports=',\n'.join(ports), connections=',\n'.join(connections))


def main():
  """Generate the selected board profile and its two cache adapters."""
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('profile', choices=['i9', 'ti375', 'ti375-doom'])
  parser.add_argument('--inspect', action='store_true', help='add simulator-only D-cache byte probe')
  parser.add_argument('--no-hints', dest='hints', action='store_false',
                      help='omit speculative load hints on the overlapping Ti375 cache')
  parser.add_argument('--data-address-bits', type=int, choices=(23, 25), default=23)
  args = parser.parse_args()
  icache, dcache = demo_caches(args.profile, inspect=args.inspect, hints=args.hints,
                                  data_address_bits=args.data_address_bits)
  print(translate([('lizard_icache_rtl', icache), ('lizard_dcache_rtl', dcache)]))
  print(board_module('icache', icache))
  print(board_module('dcache', dcache))


if __name__ == '__main__':
  main()
