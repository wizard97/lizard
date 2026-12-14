#!/usr/bin/env python2
"""Generate Lizard RTL without the PyMTL Verilator simulation wrapper."""
from __future__ import print_function

import argparse
import json
import re
from StringIO import StringIO

import attr

from pymtl.tools.translation import verilog

from lizard.config import general
from lizard.core.rtl.frontend.branch_predictor.config import DirectionPredictorMode, PredictorMode
from lizard.core.rtl.memoryflow import StoreForwardingMode
from lizard.util.rtl.sync_ram import SynchronousRAMLayout


def stabilize_module_names(model, aliases, preserve_legacy_names,
                           selected=None, used=None):
    """Name generated modules deterministically without merging different models."""
    if selected is None:
        selected, used = {}, set()
    old_hash = model.to_hash
    stable_hash = re.sub(r"(?<= at )0x[0-9a-f]+(?=>)", "<address>", old_hash)
    # Layout objects specialize PyMTL modules. Retain the established names in
    # the single-core FPGA flows, with distinct suffixes for collisions.
    module, serialized = stable_hash.split(' ', 1)
    constructor_args = json.loads(serialized)
    constructor_args.pop('types', None)
    # An unspecified RAM layout keeps the original processor module names.
    if constructor_args.get('ram_layout') is None:
        constructor_args.pop('ram_layout', None)
    if 'kwargs' in constructor_args:
        constructor_args['kwargs'].pop('types', None)
    if not constructor_args.get('prioritize_oldest_memory_slot'):
        constructor_args.pop('prioritize_oldest_memory_slot', None)
    if not constructor_args.get('prioritize_oldest_slot'):
        constructor_args.pop('prioritize_oldest_slot', None)
    if type(model).__name__ == 'MPipe':
        constructor_args.pop('config', None)
    if (type(model).__name__ in ('LsuMemPipe', 'MemRequestStage') and
            not constructor_args.get('store_forwarding')):
        # The opt-out path elaborates the original request and result logic.
        constructor_args.pop('store_forwarding', None)
    if type(model).__name__ == 'MemoryFlowManager':
        # Raw PyMTL names distinguish the implementations. Keep the FPGA
        # base name, with distinct suffixes if two implementations coexist.
        constructor_args.pop('forward_ram_bits', None)
        constructor_args.pop('forwarding_mode', None)
        constructor_args.pop('age_ordered_hazards', None)
    # Keep the fixed-priority module name used by the qualified i9 route.
    if (type(model).__name__ == 'PipelineArbiter' and
            not constructor_args.get('oldest_ready')):
        constructor_args.pop('oldest_ready', None)
    if type(model).__name__ == 'Div':
        constructor_args.pop('radix16_divider', None)
        constructor_args.pop('divide_steps', None)
    stable_hash = '{} {}'.format(module, json.dumps(constructor_args, sort_keys=True))
    if preserve_legacy_names:
        stable_hash = re.sub(
            r', "(?:prioritize_ordered|prioritize_store_addresses|seq_nbits)": (?:false|0)(?=[,}])',
            '', stable_hash)
    raw_name = model.class_name
    if raw_name not in selected:
        if raw_name in aliases:
            base = aliases[raw_name]
        elif stable_hash != old_hash and not hasattr(model, 'explicit_modulename'):
            base = '{}_{}'.format(type(model).__name__, hex(abs(hash(stable_hash))))
        else:
            base = raw_name
        name = base
        suffix = 0
        while name in used:
            suffix += 1
            name = '{}_{}'.format(base, suffix)
        selected[raw_name] = name
        used.add(name)
    model.class_name = selected[raw_name]
    model.to_hash = stable_hash
    for child in sorted(model.get_submodules(), key=lambda child: child.name):
        stabilize_module_names(child, aliases, preserve_legacy_names, selected, used)


PROFILES = {
    'fpga-small': general.CoreProfile.FPGA_SMALL,
    'fpga-large': general.CoreProfile.FPGA_LARGE,
    'asic-large': general.CoreProfile.ASIC_LARGE,
}

parser = argparse.ArgumentParser(argument_default=argparse.SUPPRESS)
parser.add_argument('--profile', choices=sorted(PROFILES), default='asic-large')
parser.add_argument('--issue', dest='integer_issue_slots', type=int)
parser.add_argument('--mem-issue', dest='memory_issue_slots', type=int)
parser.add_argument('--pregs', dest='physical_registers', type=int)
parser.add_argument('--rob', dest='rob_size', type=int)
parser.add_argument('--no-btb', dest='enable_btb', action='store_const', const=0)
parser.add_argument('--i9-128-layout', action='store_true', default=False,
                    help='use the module names from the 128-entry i9 timing runs')
store_priority = parser.add_mutually_exclusive_group()
store_priority.add_argument('--prioritize-store-addresses', action='store_true')
store_priority.add_argument('--no-prioritize-store-addresses',
                            dest='prioritize_store_addresses', action='store_false')
oldest_slot = parser.add_mutually_exclusive_group()
oldest_slot.add_argument('--prioritize-oldest-memory-slot', action='store_true',
                         help='let a ready head issue before younger store addresses')
oldest_slot.add_argument('--no-prioritize-oldest-memory-slot',
                         dest='prioritize_oldest_memory_slot', action='store_false')
parser.add_argument('--store-forward-ram-bits', type=int, choices=[0] + list(range(3, 64)),
                    help='forward loads below this address width in cacheable RAM')
parser.add_argument('--store-forwarding', dest='store_forwarding_mode',
                    choices=[mode.value for mode in StoreForwardingMode])
writeback_policy = parser.add_mutually_exclusive_group()
writeback_policy.add_argument('--oldest-ready-writeback', action='store_true')
writeback_policy.add_argument('--fixed-priority-writeback',
                            dest='oldest_ready_writeback', action='store_false')
alu_wakeup = parser.add_mutually_exclusive_group()
alu_wakeup.add_argument('--alu-issue-time-wakeup', action='store_true')
alu_wakeup.add_argument('--no-alu-issue-time-wakeup', dest='alu_issue_time_wakeup',
                        action='store_false')
load_forwarding = parser.add_mutually_exclusive_group()
load_forwarding.add_argument('--buffered-load-forwarding', action='store_true')
load_forwarding.add_argument('--no-buffered-load-forwarding',
                             dest='buffered_load_forwarding',
                             action='store_false')
parser.add_argument('--predictor', dest='predictor_mode',
                    choices=[mode.value for mode in PredictorMode],
                    help='select the frontend prediction and correction policy')
parser.add_argument('--direction-predictor',
                    choices=[mode.value for mode in DirectionPredictorMode],
                    help='select the algorithm for pipelined direction prediction')
parser.add_argument('--predictor-lane-bits', type=int, default=1,
                    help='round synchronous predictor words up to this lane width')
parser.add_argument('--predictor-narrow-bits', type=int, default=0,
                    help='keep predictor words up to this width unpadded')
parser.add_argument('--gate-predictor-forward-data', action='store_true', default=False,
                    help='enable predictor bypass data registers only on writes')
parser.add_argument('--predictor-block-ram', action='store_true', default=False,
                    help='prefer block RAM for fast BTB and perceptron tables')
parser.add_argument('--perceptron-lookahead', action='store_true')
parser.add_argument('--perceptron-index-bits', type=int, choices=range(1, 13))
parser.add_argument('--perceptron-weight-bits', type=int, choices=range(2, 17))
parser.add_argument('--perceptron-histories',
                    type=lambda value: tuple(int(length) for length in value.split(',')))
parser.add_argument('--perceptron-threshold', type=int)
parser.add_argument('--fast-btb-bits', dest='fast_btb_index_bits', type=int, choices=range(1, 11))
parser.add_argument('--fast-btb-raw-index', action='store_true')
parser.add_argument('--jump-target-bits', dest='jump_target_index_bits', type=int, choices=range(0, 11))
parser.add_argument('--ras-bram', action='store_true')
parser.add_argument('--parallel-btb', action='store_true',
                    help='start a synchronous fast BTB lookup with each I-cache request')
parser.add_argument('--split-branch-resolution', action='store_true')
parser.add_argument('--btb-bits', dest='btb_index_bits', type=int)
parser.add_argument('--direction-bits', dest='direction_index_bits', type=int)
parser.add_argument('--history-bits', type=int)
parser.add_argument('--history-capture-bits', type=int)
parser.add_argument('--ras-depth', type=int, choices=(0, 2, 4, 8))
parser.add_argument('--ras-snapshot-bits', type=int)
parser.add_argument('--stores', dest='store_queue_size', type=int)
parser.add_argument('--store-credits', type=int)
parser.add_argument('--load-slots', type=int, choices=(1, 2, 4))
parser.add_argument('--spec', dest='speculation_depth', type=int)
parser.add_argument('--multiply-stages', type=int, choices=(1, 2, 4))

overrides = vars(parser.parse_args())
if 'predictor_mode' in overrides:
    overrides['predictor_mode'] = PredictorMode(overrides['predictor_mode'])
if 'direction_predictor' in overrides:
    overrides['direction_predictor'] = DirectionPredictorMode(overrides['direction_predictor'])
if 'store_forwarding_mode' in overrides:
    overrides['store_forwarding_mode'] = StoreForwardingMode(
        overrides['store_forwarding_mode'])
profile = PROFILES[overrides.pop('profile')]
i9_128_layout = overrides.pop('i9_128_layout')
predictor_block_ram = overrides.pop('predictor_block_ram')
try:
    ram_layout = SynchronousRAMLayout(
        lane_bits=overrides.pop('predictor_lane_bits'),
        narrow_bits=overrides.pop('predictor_narrow_bits'),
        gate_forward_data=overrides.pop('gate_predictor_forward_data'))
except ValueError as error:
    parser.error(str(error))
if ram_layout == SynchronousRAMLayout():
    ram_layout = None
config = attr.evolve(general.DefaultConfig(profile), **overrides)
if (config.integer_issue_slots < 2 or config.memory_issue_slots < 2 or
        config.rob_size < 2 or config.rob_size & (config.rob_size - 1)):
    parser.error('Use at least two slots per queue and a power-of-two ROB.')
if config.parallel_btb and config.predictor_mode is PredictorMode.SINGLE_CYCLE:
    parser.error('The parallel BTB requires a pipelined predictor mode.')
if config.direction_predictor is DirectionPredictorMode.HASHED_PERCEPTRON:
    if (config.predictor_mode in (PredictorMode.SINGLE_CYCLE, PredictorMode.FAST_BTB) or
            not config.direction_index_bits):
        parser.error('The hashed perceptron requires a pipelined direction predictor.')
    if (len(config.perceptron_histories) < 2 or min(config.perceptron_histories) < 0 or
            max(config.perceptron_histories) < 2 or config.perceptron_threshold < 0):
        parser.error('Use at least two perceptron history lengths and a nonnegative threshold.')
if predictor_block_ram and not (config.enable_btb and config.perceptron_lookahead):
    parser.error('Predictor block RAM requires the BTB and perceptron lookahead.')
if config.perceptron_lookahead and (
        not config.parallel_btb or
        config.direction_predictor is not DirectionPredictorMode.HASHED_PERCEPTRON):
    parser.error('Perceptron lookahead requires the hashed predictor and the parallel BTB.')
if config.prioritize_oldest_memory_slot and not config.prioritize_store_addresses:
    parser.error('Oldest-slot priority requires --prioritize-store-addresses.')
if config.physical_registers < 33:
    parser.error('At least one spare physical register is required.')
if not (1 <= config.btb_index_bits <= 12 and 0 <= config.direction_index_bits <= 12 and
        0 <= config.history_bits <= config.direction_index_bits and
        0 <= config.history_capture_bits <= config.direction_index_bits and
        int(bool(config.ras_depth)) <= config.ras_snapshot_bits <= 10):
    parser.error('Invalid branch predictor widths.')
if (config.predictor_mode not in (PredictorMode.SINGLE_CYCLE, PredictorMode.FAST_BTB) and
        config.direction_index_bits > 10):
    parser.error('The pipelined direction predictor supports at most 10 index bits.')
if not (1 <= config.store_credits <= config.store_queue_size and
        config.store_queue_size >= 2 and
        not config.store_queue_size & (config.store_queue_size - 1) and
        config.speculation_depth >= 2 and
        not config.speculation_depth & (config.speculation_depth - 1)):
    parser.error('Use power-of-two store tracking and speculation depths.')

from lizard.core.rtl.proc import Proc, ProcInterface
from lizard.mem.rtl.memory_bus import MemMsg

messages = MemMsg(1, 2, 64, 8)
req = messages.req()
resp = messages.resp()

# These are the packed interfaces expected by the board wrapper.
assert req.nbits == 136 and resp.nbits == 76
for msg, layout in (
    (req, {'data': (0, 64), 'len_': (64, 67), 'addr': (67, 131),
           'opaque': (131, 132), 'type_': (132, 136)}),
    (resp, {'data': (0, 64), 'len_': (64, 67), 'stat': (67, 69),
            'test': (69, 71), 'opaque': (71, 72), 'type_': (72, 76)}),
):
    assert {name: (field.start, field.stop) for name, field in msg.bitfields.items()} == layout

cpu = Proc(ProcInterface(), messages, config, ram_layout=ram_layout)
cpu.explicit_modulename = 'proc'
cpu.elaborate()
# PyMTL hashes the address of callable constructor arguments into module names.
# Pin those names to the names used for synthesis and routing.
if i9_128_layout:
    aliases = {
        cpu.alu.class_name: 'ForwardingPipelineStage_0x440c0812293ca5e',
        cpu.m_pipe.mult.class_name: 'PipelineWrapper_0x208f06f0f43b8631',
        cpu.commit.rob.class_name: 'ReorderBuffer_0x52b5b9e0f44408ef',
    }
else:
    aliases = {
        cpu.alu.class_name: 'ForwardingPipelineStage_0x41c449c7e12624d1',
        cpu.m_pipe.mult.class_name: 'PipelineWrapper_0x24ce8a7c43067f06',
        cpu.commit.rob.class_name: 'ReorderBuffer_0x5fa481b1e0a307be',
    }
# Keep the Fetch module name used by the routed FPGA profiles.
if config.enable_btb:
    aliases[cpu.fetch.class_name] = 'Fetch_0x6047cd6b0e985b9d'
stabilize_module_names(cpu, aliases, not config.prioritize_store_addresses)

if predictor_block_ram:
    # Yosys otherwise builds the small predictor tables from distributed RAM.
    tables = [cpu.btb.btb.fetch_targets, cpu.btb.btb.fetch_counters]
    for bank in cpu.btb.direction.banks:
        tables.extend((bank.predict_ram, bank.train_ram))
    for ram in tables:
        ram.vannotate_arrays = {'regs': '(* ram_style = "block" *)'}

source = StringIO()
verilog.translate(cpu, source)
# Match upstream gen_verilog.py's SystemVerilog conversion.
rtl = re.sub(r'\b(?:wire|reg)\b', 'logic', source.getvalue())
rtl = re.sub(r'^`default_nettype[^\n]*\n', '', rtl, flags=re.M)
with open('proc.sv', 'w') as output:
    output.write(rtl)
