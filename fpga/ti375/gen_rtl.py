#!/usr/bin/env python2
"""Generate the single-issue core and split request ports for the Ti375."""
from __future__ import print_function

import argparse
import re
from StringIO import StringIO

from pymtl.tools.translation import verilog

from lizard.bitutil import clog2
from lizard.config import general
from lizard.config.performance import profile_settings


def configure_core():
    settings = profile_settings(35)
    settings.update(
        ROB_SIZE=16,
        PREG_COUNT=45,
        MAX_SPEC_DEPTH=4,
        BTB_INDEX_BITS=9,
        PRIORITIZE_STORE_ADDRESSES=True,
        ALU_ISSUE_TIME_WAKEUP=True,
        BUFFERED_LOAD_FORWARDING=True,
        WRITEBACK_POLICY='oldest',
        DIV_NSTEPS=32,
    )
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


def replace_exact(rtl, before, after, count=1):
    found = rtl.count(before)
    if found != count:
        raise ValueError("Expected {} occurrences of {!r}, found {}".format(count, before, found))
    return rtl.replace(before, after)


def add_board_ports(rtl):
    # Reuse the existing LSU tag allocation and shared receive path. The board
    # supplies independent ready signals for loads and committed stores.
    ports = """    input wire split_data_enable, split_load_ready, split_store_ready,
    output wire split_load_call, split_store_call,
    output wire [135:0] split_load_request, split_store_request,
  input wire oracle_enable,
  input wire [63:0] oracle_target,
  output wire [63:0] oracle_pc,
  output wire [31:0] oracle_inst,
  output wire oracle_accept, oracle_flush,
"""
    rtl = replace_exact(rtl, "module proc\n(\n", "module proc\n(\n" + ports)
    line = "  input  logic [   0:0] mb_send_rdy,\n"
    rtl = replace_exact(rtl, line, line + "  input wire split_data_enable, split_load_ready,\n", 2)
    for name in ("mflow", "memory_arbiter"):
        line = "    .mb_send_rdy                ( " + name + "$mb_send_rdy ),\n"
        rtl = replace_exact(rtl, line, line +
                            "    .split_data_enable(split_data_enable), .split_load_ready(split_load_ready),\n")
    rtl = replace_exact(rtl, "    send_load_rdy = (mb_send_rdy&&!send_store_call);",
                        "    send_load_rdy = split_data_enable ? split_load_ready : (mb_send_rdy&&!send_store_call);")
    rtl = replace_exact(rtl, "  assign mflow$mb_send_rdy                         = mb_send_1_rdy;",
                        """  assign mflow$mb_send_rdy = split_data_enable ? split_store_ready : mb_send_1_rdy;
  assign split_load_call = split_data_enable && mem$send_load_call;
  assign split_store_call = split_data_enable && commit$send_store_call;
  assign split_load_request = {4'd0, mflow$send_load_tag[0], mem$send_load_addr,
                               mem$send_load_size[2:0], 63'd0, mflow$send_load_tag[1]};
  assign split_store_request = mflow$mb_send_msg;""")
    rtl = replace_exact(rtl, "  assign mb_send_1_call                            = mflow$mb_send_call;",
                        "  assign mb_send_1_call = !split_data_enable && mflow$mb_send_call;")

    # Replay instrumentation is tied off in the Efinity wrapper.
    rtl = replace_exact(rtl, "= btb$read_valid;", "= oracle_enable || btb$read_valid;")
    return replace_exact(rtl, "= btb$read_value;", """= oracle_enable ? oracle_target : btb$read_value;
  assign oracle_pc = fetch$btb_read_key;
  assign oracle_inst = fetch$prediction_inst;
  assign oracle_accept = fetch$prediction_accept;
  assign oracle_flush = cflow$commit_flush;""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, help='write the generated proc.sv to this path')
    args = parser.parse_args()
    configure_core()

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
