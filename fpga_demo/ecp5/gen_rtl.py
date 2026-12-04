#!/usr/bin/env python2
"""Generate Lizard RTL without the PyMTL Verilator simulation wrapper."""
from __future__ import print_function

import argparse
import re
from StringIO import StringIO

from pymtl.tools.translation import verilog

from lizard.bitutil import clog2
from lizard.config import general
from lizard.config.performance import profile_settings


def stabilize_module_names(model, aliases, preserve_legacy_names):
    """Remove process-specific PyMTL names before passing RTL to synthesis."""
    # Preserve module names from the routed profiles when the optional store
    # scheduler is disabled. PyMTL includes default constructor args in names.
    old_hash = model.to_hash
    stable_hash = old_hash
    if preserve_legacy_names:
        stable_hash = re.sub(
            r', "(?:prioritize_ordered|prioritize_store_addresses|seq_nbits)": (?:false|0)(?=[,}])',
            '', old_hash)
    if model.class_name in aliases:
        model.class_name = aliases[model.class_name]
    elif stable_hash != old_hash:
        model.class_name = '{}_{}'.format(type(model).__name__, hex(abs(hash(stable_hash))))
    model.to_hash = stable_hash
    model.to_hash = re.sub(r"(?<= at )0x[0-9a-f]+(?=>)", "<address>", model.to_hash)
    for child in model.get_submodules():
        stabilize_module_names(child, aliases, preserve_legacy_names)


def perceptron_histories(value):
    try:
        histories = tuple(int(item) for item in value.split(','))
    except ValueError:
        raise argparse.ArgumentTypeError('Expected comma-separated integer history lengths')
    if not 2 <= len(histories) <= 8 or tuple(sorted(set(histories))) != histories:
        raise argparse.ArgumentTypeError('Expected two to eight increasing history lengths')
    if histories[0] != 0 or not 2 <= histories[-1] <= 64:
        raise argparse.ArgumentTypeError('Start with a zero-history bank and use 2 to 64 history bits')
    return histories


parser = argparse.ArgumentParser()
parser.add_argument('--issue', type=int, default=16)
parser.add_argument('--mem-issue', type=int, default=8)
parser.add_argument('--pregs', type=int, default=64)
parser.add_argument('--rob', type=int, default=32)
parser.add_argument('--no-btb', action='store_true')
parser.add_argument('--native', action='store_true')
parser.add_argument('--profile', type=int, choices=(33, 35),
                    help='use the single-issue core profile for this clock')
parser.add_argument('--prioritize-store-addresses', action='store_true',
                    help='prefer ready store addresses in the compact memory queue')
parser.add_argument('--i9-128-layout', action='store_true',
                    help='use the module names from the 128-entry i9 timing runs')
parser.add_argument('--alu-issue-time-wakeup', action='store_true')
parser.add_argument('--split-ports', action='store_true')
parser.add_argument('--buffered-load-forwarding', action='store_true')
parser.add_argument('--early-load-wakeup', action='store_true')
parser.add_argument('--store-load-forwarding', action='store_true')
parser.add_argument('--writeback', choices=('fixed', 'oldest', 'round-robin'),
                    default='fixed')
parser.add_argument('--compact-issue', action='store_true')
parser.add_argument('--late-issue-kill', action='store_true')
parser.add_argument('--address-pipe', action='store_true')
parser.add_argument('--btb-bits', type=int, default=6)
parser.add_argument('--direction-bits', type=int, default=8)
parser.add_argument('--history-bits', type=int, default=2)
parser.add_argument('--history-capture-bits', type=int, default=0)
parser.add_argument('--ras-depth', type=int, choices=(0, 2, 4, 8), default=4)
parser.add_argument('--ras-snapshot-bits', type=int, default=5)
parser.add_argument('--predictor', choices=('baseline', 'fast', 'gshare',
                    'gshare-btb', 'gshare-direct', 'gshare-precompute'), default='baseline')
parser.add_argument('--fast-btb-bits', type=int, choices=range(5, 11), default=7)
parser.add_argument('--fast-btb-raw-index', action='store_true')
parser.add_argument('--fast-btb-bram', action='store_true',
                    help='read the fast BTB in parallel with the I-cache')
parser.add_argument('--force-predictor-ebr', action='store_true',
                    help='map the fast BTB and perceptron weights to ECP5 block RAM')
parser.add_argument('--direction-predictor', choices=('gshare', 'hashed-perceptron'),
                    default='gshare')
parser.add_argument('--perceptron-index-bits', type=int, choices=range(4, 13))
parser.add_argument('--perceptron-weight-bits', type=int, choices=range(3, 13))
parser.add_argument('--perceptron-histories', type=perceptron_histories)
parser.add_argument('--perceptron-threshold', type=int)
parser.add_argument('--perceptron-lookahead', choices=('off', 'decode', 'response'),
                    default='off')
parser.add_argument('--late-btb-bits', type=int, choices=range(0, 13), default=8)
parser.add_argument('--ras-mode', choices=('registers', 'early-bram'), default='registers')
parser.add_argument('--split-branch-resolution', action='store_true')
parser.add_argument('--stores', type=int, default=4)
parser.add_argument('--store-credits', type=int, default=2)
parser.add_argument('--load-slots', type=int, choices=(1, 2, 4), default=2)
parser.add_argument('--spec', type=int, default=2)
parser.add_argument('--multiply-stages', type=int, choices=(1, 2, 4), default=1)
parser.add_argument('--div-cycles', type=int, choices=(32, 64), default=32)
# Set profile defaults before the full parse so explicit values can override
# individual sizes during a sweep.
profile_parser = argparse.ArgumentParser(add_help=False)
profile_parser.add_argument('--profile', type=int, choices=(33, 35))
profile_args, _ = profile_parser.parse_known_args()
if profile_args.profile:
    settings = profile_settings(profile_args.profile)
    options = {
        'native': 'NATIVE_CORE', 'compact_issue': 'COMPACT_ISSUE',
        'late_issue_kill': 'LATE_ISSUE_KILL', 'address_pipe': 'ADDRESS_PIPE',
        'issue': 'NUM_ISSUE_SLOTS', 'mem_issue': 'NUM_MEM_ISSUE_SLOTS',
        'rob': 'ROB_SIZE', 'pregs': 'PREG_COUNT', 'spec': 'MAX_SPEC_DEPTH',
        'stores': 'STORE_QUEUE_SIZE', 'store_credits': 'STORE_CREDITS',
        'load_slots': 'LOAD_SLOTS', 'multiply_stages': 'MUL_NSTAGES',
        'btb_bits': 'BTB_INDEX_BITS', 'direction_bits': 'DIRECTION_INDEX_BITS',
        'history_bits': 'HISTORY_BITS', 'history_capture_bits': 'HISTORY_CAPTURE_BITS',
        'ras_depth': 'RAS_DEPTH', 'ras_snapshot_bits': 'RAS_SNAPSHOT_BITS',
    }
    parser.set_defaults(**{option: settings[name] for option, name in options.items()})
args = parser.parse_args()
if args.predictor != 'baseline' and (not args.native or args.no_btb):
    parser.error('Pipelined prediction requires the native core and BTB.')
if args.fast_btb_bram and args.predictor == 'baseline':
    parser.error('Parallel BRAM lookup requires a pipelined predictor.')
if args.force_predictor_ebr and not args.fast_btb_bram:
    parser.error('Forced predictor EBRs require the parallel BTB.')
if args.direction_predictor == 'hashed-perceptron' and args.predictor in ('baseline', 'fast'):
    parser.error('The hashed perceptron needs a pipelined late direction predictor.')
if args.perceptron_lookahead != 'off' and not (
        args.fast_btb_bram and args.predictor == 'gshare-precompute' and
        args.direction_predictor == 'hashed-perceptron'):
    parser.error('Perceptron lookahead requires the parallel BTB and precomputed targets.')
if args.ras_mode == 'early-bram' and args.predictor == 'baseline':
    parser.error('BRAM RAS mode requires a pipelined predictor.')
if args.predictor not in ('baseline', 'fast') and not (
        args.history_bits and args.history_capture_bits):
    parser.error('Pipelined direction prediction requires history and capture bits.')
if args.prioritize_store_addresses and not (args.native and args.compact_issue):
    parser.error('Store address prioritization requires the native compact queue.')
if args.store_load_forwarding and not args.prioritize_store_addresses:
    parser.error('Store queue forwarding requires age-ordered store tracking.')
if args.early_load_wakeup and not (args.native and args.compact_issue and
                                 args.alu_issue_time_wakeup and args.buffered_load_forwarding):
    parser.error('Early load wakeup requires native compact issue, ALU wakeup, and buffered load forwarding.')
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
general.WRITEBACK_POLICY = args.writeback
general.DIV_NSTEPS = args.div_cycles
if args.native:
    if not (1 <= args.btb_bits <= 12 and 0 <= args.direction_bits <= 12 and
            0 <= args.history_bits <= args.direction_bits and
            0 <= args.history_capture_bits <= args.direction_bits and
            1 <= args.ras_snapshot_bits <= 10):
        parser.error('Invalid branch predictor widths.')
    if not (1 <= args.store_credits <= args.stores and
            args.stores >= 2 and not args.stores & (args.stores - 1) and
            args.spec >= 2 and not args.spec & (args.spec - 1)):
        parser.error('Use power-of-two store tracking and speculation depths.')
    general.NATIVE_CORE = True
    if args.late_issue_kill and not args.compact_issue:
        parser.error('Late issue squash handling requires the compact issue queues.')
    general.COMPACT_ISSUE = args.compact_issue
    general.LATE_ISSUE_KILL = args.late_issue_kill
    general.ADDRESS_PIPE = args.address_pipe
    general.PRIORITIZE_STORE_ADDRESSES = args.prioritize_store_addresses
    general.ALU_ISSUE_TIME_WAKEUP = args.alu_issue_time_wakeup
    general.BUFFERED_LOAD_FORWARDING = args.buffered_load_forwarding
    general.EARLY_LOAD_WAKEUP = args.early_load_wakeup
    general.STORE_FORWARD_RAM_BITS = 23 if args.store_load_forwarding else 0
    general.PREDICTOR_MODE = args.predictor
    general.SPLIT_BRANCH_RESOLUTION = args.split_branch_resolution or args.predictor != 'baseline'
    general.FAST_BTB_INDEX_BITS = args.fast_btb_bits
    general.FAST_BTB_RAW_INDEX = args.fast_btb_raw_index
    general.FAST_BTB_BRAM = args.fast_btb_bram
    general.LATE_DIRECTION_PREDICTOR = args.direction_predictor
    general.PERCEPTRON_LOOKAHEAD = args.perceptron_lookahead
    if args.direction_predictor == 'hashed-perceptron':
        for name, value in (
            ('PERCEPTRON_INDEX_BITS', args.perceptron_index_bits),
            ('PERCEPTRON_WEIGHT_BITS', args.perceptron_weight_bits),
            ('PERCEPTRON_HISTORIES', args.perceptron_histories),
            ('PERCEPTRON_THRESHOLD', args.perceptron_threshold),
        ):
            if value is not None:
                setattr(general, name, value)
        score_bits = general.PERCEPTRON_WEIGHT_BITS + clog2(len(general.PERCEPTRON_HISTORIES)) + 1
        if not 0 <= general.PERCEPTRON_THRESHOLD < 1 << (score_bits - 1):
            parser.error('The perceptron training threshold must fit its signed score.')
    general.LATE_BTB_INDEX_BITS = args.late_btb_bits
    general.RAS_BRAM = args.ras_mode == 'early-bram'
    general.MUL_NSTAGES = args.multiply_stages
    general.BTB_INDEX_BITS = args.btb_bits
    general.DIRECTION_INDEX_BITS = args.direction_bits
    general.HISTORY_BITS = args.history_bits
    general.HISTORY_CAPTURE_BITS = args.history_capture_bits
    general.RAS_DEPTH = args.ras_depth
    general.RAS_SNAPSHOT_BITS = args.ras_snapshot_bits
    general.STORE_QUEUE_SIZE = args.stores
    general.STORE_IDX_NBITS = clog2(args.stores)
    general.STORE_CREDITS = args.store_credits
    general.LOAD_SLOTS = args.load_slots
    general.MAX_SPEC_DEPTH = general.SPEC_MASK_NBITS = args.spec
    general.SPEC_IDX_NBITS = clog2(args.spec)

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
# PyMTL hashes the address of callable constructor arguments into module names.
# Pin those names to the names used for synthesis and routing.
if args.native and (args.i9_128_layout or args.profile == 35):
    aliases = {
        cpu.alu.class_name: 'ForwardingPipelineStage_0x440c0812293ca5e',
        cpu.m_pipe.mult.class_name: 'PipelineWrapper_0x208f06f0f43b8631',
        cpu.commit.rob.class_name: 'ReorderBuffer_0x52b5b9e0f44408ef',
    }
elif args.native:
    aliases = {
        cpu.alu.class_name: 'ForwardingPipelineStage_0x41c449c7e12624d1',
        cpu.m_pipe.mult.class_name: 'PipelineWrapper_0x24ce8a7c43067f06',
        cpu.commit.rob.class_name: 'ReorderBuffer_0x5fa481b1e0a307be',
    }
else:
    aliases = {
        cpu.alu.class_name: 'ForwardingPipelineStage_0x3bdff727d5a46551',
        cpu.m_pipe.mult.class_name: 'PipelineWrapper_0x65963fdc5e433f04',
        cpu.io_issue.iq.class_name: 'CompactingIssueQueue_0x5432e55168c8a13e',
        cpu.io_issue.iq.slots_[0].class_name: 'GenericIssueSlot_0x39c0659d8da1491b',
        cpu.mem.class_name: 'PipelineWrapper_0x36e71933db16ed45',
        cpu.commit.rob.class_name: 'ReorderBuffer_0x4492a7f4fb154f35',
        cpu.oo_issue.iq.class_name: 'CompactingIssueQueue_0x17399ea35d5e509',
        cpu.oo_issue.iq.slots_[0].class_name: 'GenericIssueSlot_0x69651f5df44550c',
    }
if args.alu_issue_time_wakeup:
    aliases.pop(cpu.alu.class_name)
stabilize_module_names(cpu, aliases, not args.prioritize_store_addresses)
source = StringIO()
verilog.translate(cpu, source)
# Match upstream gen_verilog.py's SystemVerilog conversion.
rtl = re.sub(r'\b(?:wire|reg)\b', 'logic', source.getvalue())
rtl = re.sub(r'^`default_nettype[^\n]*\n', '', rtl, flags=re.M)
if args.predictor != 'baseline':
    from fpga_demo.predictor_ram import map_predictor_memories
    rtl = map_predictor_memories(rtl, cpu.btb, force_frontend_block=args.force_predictor_ebr)
if args.split_ports:
    from fpga_demo.rtl_ports import add_board_ports
    rtl = add_board_ports(rtl)
with open('proc.sv', 'w') as output:
    output.write(rtl)
