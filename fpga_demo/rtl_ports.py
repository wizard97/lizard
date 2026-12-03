"""Split the generated core data interface for banked FPGA caches."""

import re


def replace_exact(rtl, before, after, count=1):
    found = rtl.count(before)
    if found != count:
        raise ValueError("Expected {} occurrences of {!r}, found {}".format(count, before, found))
    return rtl.replace(before, after)


def replace_line(rtl, pattern, replacement):
    result, count = re.subn(pattern, replacement, rtl, flags=re.M)
    if count != 1:
        raise ValueError("Expected one line matching {!r}, found {}".format(pattern, count))
    return result


def add_split_request_ports(rtl):
    # Reuse the existing LSU tag allocation and shared receive path. The board
    # supplies independent ready signals for loads and committed stores.
    ports = """    input wire split_data_enable, split_load_ready, split_store_ready,
    output wire split_load_call, split_store_call,
    output wire [135:0] split_load_request, split_store_request,
"""
    rtl = replace_exact(rtl, "module proc\n(\n", "module proc\n(\n" + ports)
    line = "  input  logic [   0:0] mb_send_rdy,\n"
    rtl = replace_exact(rtl, line, line + "  input wire split_data_enable, split_load_ready,\n", 2)
    for name in ("mflow", "memory_arbiter"):
        pattern = r"^    \.mb_send_rdy +\( " + name + r"\$mb_send_rdy \),$"
        rtl = replace_line(rtl, pattern, r"\g<0>" + "\n"
                           "    .split_data_enable(split_data_enable), .split_load_ready(split_load_ready),")
    rtl = replace_exact(rtl, "    send_load_rdy = (mb_send_rdy&&!send_store_call);",
                        "    send_load_rdy = split_data_enable ? split_load_ready : (mb_send_rdy&&!send_store_call);")
    rtl = replace_line(rtl, r"^  assign mflow\$mb_send_rdy += mb_send_1_rdy;$",
                        """  assign mflow$mb_send_rdy = split_data_enable ? split_store_ready : mb_send_1_rdy;
  assign split_load_call = split_data_enable && mem$send_load_call;
  assign split_store_call = split_data_enable && commit$send_store_call;
  assign split_load_request = {4'd0, mflow$send_load_tag[0], mem$send_load_addr,
                               mem$send_load_size[2:0], 63'd0, mflow$send_load_tag[1]};
  assign split_store_request = mflow$mb_send_msg;""")
    return replace_line(rtl, r"^  assign mb_send_1_call += mflow\$mb_send_call;$",
                        "  assign mb_send_1_call = !split_data_enable && mflow$mb_send_call;")


def add_board_ports(rtl, split_data_ports=False):
    # Replay instrumentation is tied off in the Efinity wrapper.
    ports = """  input wire oracle_enable,
  input wire [63:0] oracle_target,
  output wire [63:0] oracle_pc,
  output wire [31:0] oracle_inst,
  output wire oracle_accept, oracle_flush,
"""
    rtl = replace_exact(rtl, "module proc\n(\n", "module proc\n(\n" + ports)
    if not split_data_ports:
        rtl = add_split_request_ports(rtl)
    rtl = replace_exact(rtl, "= btb$read_valid;", "= oracle_enable || btb$read_valid;")
    return replace_exact(rtl, "= btb$read_value;", """= oracle_enable ? oracle_target : btb$read_value;
  assign oracle_pc = fetch$btb_read_key;
  assign oracle_inst = fetch$prediction_inst;
  assign oracle_accept = fetch$prediction_accept;
  assign oracle_flush = cflow$commit_flush;""")
