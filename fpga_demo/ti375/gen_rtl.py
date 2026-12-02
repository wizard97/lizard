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
        ALU_ISSUE_TIME_WAKEUP=True,
        BUFFERED_LOAD_FORWARDING=True,
        EARLY_LOAD_WAKEUP=args.early_load_wakeup,
        WRITEBACK_POLICY='oldest',
        DIV_NSTEPS=32,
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
        ('HISTORY_CAPTURE_BITS', args.history_capture_bits),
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, help='write the generated proc.sv to this path')
    parser.add_argument('--profile', choices=('baseline', 'doom32'), default='baseline')
    parser.add_argument('--early-load-wakeup', action='store_true')
    parser.add_argument('--mem-issue', type=int,
                        help='override the memory issue queue depth')
    parser.add_argument('--pregs', type=int)
    parser.add_argument('--direction-bits', type=int, choices=(8, 9, 10))
    parser.add_argument('--history-capture-bits', type=int, choices=(5, 7, 8))
    parser.add_argument('--ras-depth', type=int, choices=(4, 8))
    parser.add_argument('--ras-snapshot-bits', type=int, choices=(4, 8))
    args = parser.parse_args()
    if args.mem_issue is not None and args.mem_issue < 2:
        parser.error('At least two memory issue queue slots are required')
    if args.pregs is not None and args.pregs < 33:
        parser.error('At least one spare physical register is required')
    configure_core(args)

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

    cpu = Proc(ProcInterface(), bus.MemMsg)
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
    with open(args.out, 'w') as out:
        out.write(add_board_ports(rtl))


if __name__ == '__main__':
    main()
