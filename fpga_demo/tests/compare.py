"""Cycle-by-cycle comparisons with the original FPGA demo Verilog. Python 2.7."""

from __future__ import print_function
import argparse
import os
import re
import shutil
import subprocess
import tempfile

from lizard.cache import DirectMappedDCache, ICache, SplitPortDCache
from fpga_demo.gen_cache import board_module, board_ports, demo_caches, translate

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = '5cafd162a6b44913cdfed3ad4b2647b51a713e4e'
DOOM = '8e2dc6f9fe323003535907e08107c3915581e81f'
# Unspecified payloads are irrelevant when the corresponding port is idle.
ENABLE = dict(response='response_ready', refill_request='refill_call',
              memory_request='memory_call', line_write_data='line_write_valid',
              line_write_address='line_write_valid', line_read_address='line_read_valid',
              load_hint_tag='load_hint_valid')


def checker(cache, index_bits):
  """Generate a checker for cache and a reference of the same index_bits width."""
  ports, declarations, connections, checks = [], [], [], []
  for direction, port, name in board_ports(cache):
    ports.append('%s wire [%d:0] %s' % (direction, port.nbits-1, name))
    if direction == 'input':
      continue
    declarations.append('wire [%d:0] ref_%s;' % (port.nbits-1, name))
    connections.append('.%s(ref_%s)' % (name, name))
    enable = ENABLE.get(name, "1'b1")
    difference = '%s !== ref_%s' % (name, name)
    if name == 'inspect_byte':
      difference = '(inspect_byte[8] !== ref_inspect_byte[8] || (inspect_byte[8] && %s))' % difference
    checks.append('if (%s && %s) $fatal(1, "cycle %%0d %s expected %%h got %%h", cycle, ref_%s, %s);'
                  % (enable, difference, name, name, name))
  parameters = '.INDEX_BITS(%d)' % index_bits
  if isinstance(cache, SplitPortDCache):
    parameters += ', .ADDRESS_BITS(%d)' % cache.take_read_address.nbits
  return '\n'.join([
      'module checked_cache('+', '.join(ports)+');',
      'integer cycle = 0;', '\n'.join(declarations),
      'lizard_dut candidate(.*);',
      'golden #(%s) reference(%s, .*);' % (parameters, ', '.join(connections)),
      'always @(posedge clk) begin cycle <= cycle+1; if (!reset) begin',
      '\n'.join(checks), 'end end', 'endmodule'])


def compare(args, profile, kind):
  """Run the cache kind for profile using the seed and RAM options in args."""
  board = profile.split('-')[0]
  ti = board == 'ti375'
  direct = profile.endswith('-direct')
  queued = ti and kind == 'dcache'
  index_bits = 9 if profile.endswith('-small') else 11 if ti else 10
  revision = DOOM if profile == 'ti375-doom' else DEMO
  folder = 'ti375' if ti else 'ecp5'
  defines = []
  sources = []
  if direct:
    model = ICache(index_bits=index_bits, ways=1)
  elif profile == 'i9-small':
    model = DirectMappedDCache(index_bits=index_bits, inspect=True)
  elif profile in ('ti375-cached', 'ti375-wide'):
    address_bits = 25 if profile == 'ti375-wide' else 23
    model = demo_caches('ti375', inspect=True, hints=False, data_address_bits=address_bits)[1]
    defines.append('TEST_LINE_BITS=%d' % address_bits)
  elif profile == 'ti375-small':
    model = SplitPortDCache(index_bits=index_bits, inspect=True)
  else:
    model = demo_caches(profile, inspect=True)[int(kind == 'dcache')]
  path = folder + '/lizard_' + kind + '.sv'
  if kind == 'icache' and not direct:
    path = 'common/lizard_icache_associative.sv'
    defines.append('LIZARD_ICACHE_LINE_BITS=%d' % (6 if ti else 4))
  if queued:
    defines.extend(['QUEUED', 'LIZARD_DCACHE_WAYS=2', 'LIZARD_DCACHE_LINE_BITS=6',
                    'LIZARD_DCACHE_WB_QUEUE', 'LIZARD_DCACHE_MISS_SLOT',
                    'LIZARD_DCACHE_STREAM', 'LIZARD_SPLIT_DATA_PORTS'])
    if profile in ('ti375', 'ti375-small'):
      defines.append('LIZARD_SPECULATIVE_LOAD_WAKEUP')
    if args.efx_ram10:
      sources.append(os.path.abspath(args.efx_ram10))
      defines.append('LIZARD_EFX_BANKS')
  print('Checking', profile, kind, 'against', revision[:7], path)
  reference = subprocess.check_output(['git', 'show', revision+':fpga_demo/'+path], cwd=HERE)
  reference = reference.replace('module lizard_'+kind, 'module golden')
  if direct and ti:
    # Some Verilator releases require lookup_valid to precede its first use.
    reference = reference.replace('    wire lookup_valid;\n', '').replace(
        '    wire hit =', '    wire lookup_valid;\n    wire hit =')
  work = tempfile.mkdtemp(prefix='lizard-cache-')
  try:
    with open(os.path.join(work, 'ref.sv'), 'w') as f:
      f.write(reference)
    with open(os.path.join(work, 'pair.sv'), 'w') as f:
      rtl = translate([('dut', model)])
      # A slice of a BitStruct field can produce two consecutive part-selects.
      # Verilator accepts them, but Yosys can use the wrong base for the second.
      for line in rtl.splitlines():
        if re.search(r'\[[^\[\]]+:[^\[\]]+\]\s*\[', line):
          raise AssertionError('Use field_slice for this chained select: ' + line.strip())
      f.write(rtl)
      f.write(board_module('dut', model))
      f.write(checker(model, index_bits))
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)  # Verilator's build helpers use Python 3.
    cmd = ['verilator', '--binary', '--timing', '-j', '4', '--assert', '--top', 'tb',
           '-I' + HERE]
    if sources:
      # Efinity 2026.2 compares differently sized WRITE_MODE strings.
      cmd.append("-Wno-WIDTHEXPAND")
    cmd += ['-D'+flag for flag in defines]
    cmd += sources + ['pair.sv', 'ref.sv', os.path.join(HERE, kind+'_tb.sv')]
    with open(os.devnull, 'w') as quiet:
      subprocess.check_call(cmd, cwd=work, env=env, stdout=quiet)
    subprocess.check_call(['obj_dir/Vtb', '+verilator+seed+%d' % args.seed], cwd=work)
  finally:
    shutil.rmtree(work)


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--efx-ram10', help='path to the vendor efx_ram10.v simulation model')
  parser.add_argument('--seed', type=int, default=1)
  parser.add_argument('profiles', nargs='*', default=['i9', 'ti375', 'ti375-doom',
                                                     'ti375-cached', 'ti375-wide',
                                                     'i9-direct', 'ti375-direct',
                                                     'i9-small', 'ti375-small'])
  args = parser.parse_args()
  for profile in args.profiles:
    if profile not in parser.get_default('profiles'):
      parser.error('unknown comparison profile: ' + profile)
    if profile in ('i9', 'ti375', 'i9-direct', 'ti375-direct'):
      compare(args, profile, 'icache')
    if not profile.endswith('-direct'):
      compare(args, profile, 'dcache')
