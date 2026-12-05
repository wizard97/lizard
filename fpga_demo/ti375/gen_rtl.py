#!/usr/bin/env python2
"""Generate the single-issue core and split request ports for the Ti375."""
from __future__ import print_function

import argparse
import re
from StringIO import StringIO

from pymtl.tools.translation import verilog

from fpga_demo.rtl_ports import add_board_ports
from lizard.bitutil import clog2
from lizard.config import general
from lizard.config.performance import profile_settings
from fpga_demo.predictor_ram import map_predictor_memories


def configure_core(args):
    settings = profile_settings(35)
    settings.update(
        ROB_SIZE=16,
        PREG_COUNT=45,
        MAX_SPEC_DEPTH=4,
        BTB_INDEX_BITS=9,
        DIRECTION_INDEX_BITS=8,
        HISTORY_CAPTURE_BITS=5,
        RAS_DEPTH=4,
        RAS_SNAPSHOT_BITS=4,
        PRIORITIZE_STORE_ADDRESSES=True,
        OLDEST_READY_MEMORY_SLOT=args.oldest_ready_memory_slot,
        DUAL_RETIRE=args.dual_retire,
        ALU_ISSUE_TIME_WAKEUP=True,
        BUFFERED_LOAD_FORWARDING=True,
        EARLY_LOAD_WAKEUP=args.early_load_wakeup,
        SPECULATIVE_LOAD_WAKEUP=args.speculative_load_wakeup,
        EQUAL_LOAD_WAKEUP_PRIORITY=args.equal_load_wakeup_priority,
        STORE_FORWARD_RAM_BITS=23 if args.store_load_forwarding else 0,
        WRITEBACK_POLICY='oldest',
        DIV_NSTEPS=32,
        PREDICTOR_MODE=args.predictor,
        LATE_DIRECTION_PREDICTOR=args.direction_predictor,
        PERCEPTRON_LOOKAHEAD=args.perceptron_lookahead,
        SPLIT_BRANCH_RESOLUTION=args.split_branch_resolution or args.predictor != 'baseline',
        RAS_BRAM=args.ras_mode != 'registers',
        FAST_BTB_INDEX_BITS=args.fast_btb_bits,
        FAST_BTB_RAW_INDEX=args.fast_btb_raw_index,
        FAST_BTB_BRAM=args.fast_btb_bram,
        LATE_BTB_INDEX_BITS=args.late_btb_bits,
    )
    if args.profile == 'doom32':
        settings.update(
            NUM_ISSUE_SLOTS=16,
            NUM_MEM_ISSUE_SLOTS=9,
            ROB_SIZE=64,
            PREG_COUNT=96,
            MAX_SPEC_DEPTH=8,
            STORE_QUEUE_SIZE=32,
            STORE_CREDITS=8,
            LOAD_SLOTS=4,
            BTB_INDEX_BITS=10,
            DIRECTION_INDEX_BITS=10,
            HISTORY_CAPTURE_BITS=8,
            RAS_DEPTH=8,
            RAS_SNAPSHOT_BITS=8,
        )
    for name, value in (
        ('NUM_MEM_ISSUE_SLOTS', args.mem_issue),
        ('PREG_COUNT', args.pregs),
        ('DIRECTION_INDEX_BITS', args.direction_bits),
        ('HISTORY_BITS', args.history_bits),
        ('HISTORY_CAPTURE_BITS', args.history_capture_bits),
        ('PERCEPTRON_INDEX_BITS', args.perceptron_index_bits),
        ('PERCEPTRON_WEIGHT_BITS', args.perceptron_weight_bits),
        ('PERCEPTRON_HISTORIES', args.perceptron_histories),
        ('PERCEPTRON_THRESHOLD', args.perceptron_threshold),
        ('RAS_DEPTH', args.ras_depth),
        ('RAS_SNAPSHOT_BITS', args.ras_snapshot_bits),
    ):
        if value is not None:
            settings[name] = value
    for name, value in settings.items():
        setattr(general, name, value)
    general.PREG_IDX_NBITS = clog2(general.PREG_COUNT)
    general.ROB_IDX_NBITS = general.INST_IDX_NBITS = clog2(general.ROB_SIZE)
    general.STORE_IDX_NBITS = clog2(general.STORE_QUEUE_SIZE)
    general.SPEC_IDX_NBITS = clog2(general.MAX_SPEC_DEPTH)
    general.SPEC_MASK_NBITS = general.MAX_SPEC_DEPTH


def stabilize_module_names(model, aliases):
    """Preserve the module names used by the qualified FPGA build."""
    if model.class_name in aliases:
        model.class_name = aliases[model.class_name]
    model.to_hash = re.sub(r"(?<= at )0x[0-9a-f]+(?=>)", "<address>", model.to_hash)
    for child in model.get_submodules():
        stabilize_module_names(child, aliases)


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, help='write the generated proc.sv to this path')
    parser.add_argument('--profile', choices=('baseline', 'doom32'), default='baseline')
    parser.add_argument('--early-load-wakeup', action='store_true')
    parser.add_argument('--speculative-load-wakeup', action='store_true')
    parser.add_argument('--equal-load-wakeup-priority', action='store_true')
    parser.add_argument('--oldest-ready-memory-slot', action='store_true')
    parser.add_argument('--dual-retire', action='store_true')
    parser.add_argument('--store-load-forwarding', action='store_true')
    parser.add_argument('--split-data-ports', action='store_true')
    parser.add_argument('--split-branch-resolution', action='store_true')
    parser.add_argument('--mem-issue', type=int,
                        help='override the memory issue queue depth')
    parser.add_argument('--pregs', type=int)
    parser.add_argument('--direction-bits', type=int, choices=range(8, 13))
    parser.add_argument('--history-bits', type=int, choices=range(1, 13))
    parser.add_argument('--history-capture-bits', type=int, choices=(5, 7, 8))
    parser.add_argument('--ras-mode', choices=('registers', 'early-bram'))
    parser.add_argument('--ras-depth', type=int, choices=(4, 8))
    parser.add_argument('--ras-snapshot-bits', type=int, choices=(4, 8))
    parser.add_argument('--predictor', choices=('baseline', 'fast', 'gshare',
                        'gshare-btb', 'gshare-direct', 'gshare-precompute'), default='baseline')
    parser.add_argument('--direction-predictor', choices=('gshare', 'hashed-perceptron'),
                        default='gshare')
    parser.add_argument('--perceptron-index-bits', type=int, choices=range(4, 13))
    parser.add_argument('--perceptron-weight-bits', type=int, choices=range(3, 13))
    parser.add_argument('--perceptron-histories', type=perceptron_histories)
    parser.add_argument('--perceptron-threshold', type=int)
    parser.add_argument('--perceptron-lookahead', choices=('off', 'decode', 'response'),
                        default='off')
    parser.add_argument('--fast-btb-bits', type=int, choices=range(5, 11), default=7)
    parser.add_argument('--fast-btb-raw-index', action='store_true')
    parser.add_argument('--fast-btb-bram', action='store_true',
                        help='Read the fast BTB in parallel with the I-cache')
    parser.add_argument('--late-btb-bits', type=int, choices=(0, 8, 9, 10, 11, 12), default=10)
    args = parser.parse_args()
    if args.perceptron_lookahead != 'off' and not (
            args.fast_btb_bram and args.predictor == 'gshare-precompute' and
            args.direction_predictor == 'hashed-perceptron'):
        parser.error('Perceptron lookahead requires the parallel BTB and precomputed targets')
    if args.fast_btb_bram and args.predictor == 'baseline':
        parser.error('--fast-btb-bram requires a pipelined predictor')
    if args.ras_mode is None:
        args.ras_mode = 'early-bram' if args.predictor == 'gshare-precompute' else 'registers'
    if args.ras_mode != 'registers' and args.predictor == 'baseline':
        parser.error('BRAM RAS mode requires a pipelined predictor')
    if args.mem_issue is not None and args.mem_issue < 2:
        parser.error('At least two memory issue queue slots are required')
    if args.pregs is not None and args.pregs < 33:
        parser.error('At least one spare physical register is required')
    if args.direction_predictor == 'hashed-perceptron' and args.predictor in ('baseline', 'fast'):
        parser.error('The hashed perceptron needs a pipelined late direction predictor')
    configure_core(args)
    if args.direction_predictor == 'hashed-perceptron':
        score_bits = general.PERCEPTRON_WEIGHT_BITS + clog2(len(general.PERCEPTRON_HISTORIES)) + 1
        if not 0 <= general.PERCEPTRON_THRESHOLD < 1 << (score_bits - 1):
            parser.error('The perceptron training threshold must fit its signed score')
    if not (general.HISTORY_BITS <= general.DIRECTION_INDEX_BITS and
            general.HISTORY_CAPTURE_BITS <= general.DIRECTION_INDEX_BITS):
        parser.error('History and capture widths must fit the direction index')

    # Import after configuring the parameters captured by these modules.
    from lizard.core.rtl.proc import Proc, ProcInterface
    from lizard.mem.rtl.memory_bus import MemoryBusInterface

    bus = MemoryBusInterface(2, 1, 2, 64, 8)
    req, resp = bus.MemMsg.req(), bus.MemMsg.resp()
    if (req.nbits, resp.nbits) != (136, 76):
        raise ValueError("The FPGA wrapper expects 136-bit requests and 76-bit replies")
    for msg, expected in (
        (req, {'data': (0, 64), 'len_': (64, 67), 'addr': (67, 131),
               'opaque': (131, 132), 'type_': (132, 136)}),
        (resp, {'data': (0, 64), 'len_': (64, 67), 'stat': (67, 69),
                'test': (69, 71), 'opaque': (71, 72), 'type_': (72, 76)}),
    ):
        layout = {name: (field.start, field.stop) for name, field in msg.bitfields.items()}
        if layout != expected:
            raise ValueError("Unexpected packed memory bus layout")

    cpu = Proc(ProcInterface(), bus.MemMsg, split_data_ports=args.split_data_ports)
    cpu.explicit_modulename = 'proc'
    cpu.elaborate()
    stabilize_module_names(cpu, {
        cpu.m_pipe.mult.class_name: 'PipelineWrapper_0x208f06f0f43b8631',
        cpu.commit.rob.class_name: 'ReorderBuffer_0x52b5b9e0f44408ef',
    })
    text = StringIO()
    verilog.translate(cpu, text)
    rtl = re.sub(r'\b(?:wire|reg)\b', 'logic', text.getvalue())
    rtl = re.sub(r'^`default_nettype[^\n]*\n', '', rtl, flags=re.M)
    if args.predictor != 'baseline':
        rtl = map_predictor_memories(rtl, cpu.btb)
    with open(args.out, 'w') as out:
        out.write(add_board_ports(rtl, split_data_ports=args.split_data_ports))


if __name__ == '__main__':
    main()
