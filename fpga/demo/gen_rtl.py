#!/usr/bin/env python2
"""Generate Lizard RTL without the PyMTL Verilator simulation wrapper."""
from __future__ import print_function

import argparse
import re
from StringIO import StringIO

from pymtl.tools.translation import verilog

from lizard.bitutil import clog2
from lizard.config import general

parser = argparse.ArgumentParser()
parser.add_argument('--issue', type=int, default=16)
parser.add_argument('--mem-issue', type=int, default=8)
parser.add_argument('--pregs', type=int, default=64)
parser.add_argument('--rob', type=int, default=32)
parser.add_argument('--no-btb', action='store_true')
parser.add_argument('--div-cycles', type=int, choices=(32, 64), default=32)
args = parser.parse_args()
if args.issue < 2 or args.mem_issue < 2 or args.rob < 2 or args.rob & (args.rob - 1):
    parser.error('Use at least two slots per queue and a power-of-two ROB.')
if args.pregs < 33:
    parser.error('At least one spare physical register is required.')
general.NUM_ISSUE_SLOTS = args.issue
general.NUM_MEM_ISSUE_SLOTS = args.mem_issue
general.ROB_SIZE = args.rob
general.PREG_COUNT = args.pregs
general.PREG_IDX_NBITS = clog2(args.pregs)
general.ROB_IDX_NBITS = general.INST_IDX_NBITS = clog2(args.rob)
general.ENABLE_BTB = int(not args.no_btb)
general.DIV_NSTEPS = args.div_cycles

# These modules capture the configured widths when imported.
from lizard.core.rtl.proc import Proc, ProcInterface
from lizard.mem.rtl.memory_bus import MemoryBusInterface

bus = MemoryBusInterface(2, 1, 2, 64, 8)
req = bus.MemMsg.req()
resp = bus.MemMsg.resp()

# These are the packed interfaces expected by the board wrapper.
assert req.nbits == 136 and resp.nbits == 76
for msg, layout in (
    (req, {'data': (0, 64), 'len_': (64, 67), 'addr': (67, 131),
           'opaque': (131, 132), 'type_': (132, 136)}),
    (resp, {'data': (0, 64), 'len_': (64, 67), 'stat': (67, 69),
            'test': (69, 71), 'opaque': (71, 72), 'type_': (72, 76)}),
):
    assert {name: (field.start, field.stop) for name, field in msg.bitfields.items()} == layout

cpu = Proc(ProcInterface(), bus.MemMsg)
cpu.explicit_modulename = 'proc'
cpu.elaborate()
source = StringIO()
verilog.translate(cpu, source)
# Match upstream gen_verilog.py's SystemVerilog conversion.
rtl = re.sub(r'\b(?:wire|reg)\b', 'logic', source.getvalue())
rtl = re.sub(r'^`default_nettype[^\n]*\n', '', rtl, flags=re.M)
with open('proc.sv', 'w') as output:
    output.write(rtl)
