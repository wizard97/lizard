#!/usr/bin/env python3
"""Build a timing-checked Ti375 P1 Doom JTAG image."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from tempfile import TemporaryDirectory

from load import read_payload

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from fpga_demo.ti375.build_efinity import stage_core, write_project

TOP = "ti375_doom_p1"
PT = "http://www.efinixinc.com/peri_design_db"
PERIOD_NS = 6.25
TWO_WAY_MAP_PERIOD_NS = 6.172840
TWO_WAY_ROUTE_PERIOD_NS = 6.060606
TWO_WAY_SEED = 59
BOARD_SOURCES = (f"{TOP}.sv", "ti375_axi_line.sv", "ti375_boot.sv", "ti375_uart.sv",
                 "pattern.sv", "ti375_game.sv", "ti375_doom_video.sv")
TIMING_ROW = re.compile(r"^\s*(\S+)\s+(\S+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+\([RF]-[RF]\)\s*$", re.M)


# BL0 uses a 2400 MHz VCO for the DDR PHY and the divided BL2 reference.
# Each tuple contains the BL0 reference divider and the BL2 feedback and output dividers.
AXI_PLL_DIVIDERS = {163: (61, 87, 21), 165: (60, 66, 16)}


def configure_axi_pll(periphery, mhz):
    def block(parent, tag, name):
        return parent.find(f"{{{PT}}}{tag}[@name='{name}']")

    tree = ET.parse(periphery)
    plls = tree.getroot().find(f"{{{PT}}}pll_info")
    ddr = block(plls, "pll", "pll_inst2")
    reference = block(ddr, "comp_output_clock", "axi0_ACLK")
    axi_clock = deepcopy(reference)
    reference.set("name", "axi_ref_clk")
    ref_divider, feedback_divider, output_divider = AXI_PLL_DIVIDERS[mhz]
    reference.set("out_divider", str(ref_divider))
    ddr.remove(reference)
    ddr.insert(list(ddr).index(ddr.find(f"{{{PT}}}comp_prop")), reference)

    axi_pll = deepcopy(ddr)
    for output in axi_pll.findall(f"{{{PT}}}comp_output_clock"):
        axi_pll.remove(output)
    axi_pll.attrib.update(name="axi_pll", pll_def="PLL_BL2", ref_clock_name="axi_pll_refclk",
                          ref_clock_freq=f"{2400 / ref_divider:.4f}", pre_divider="1", post_divider="1",
                          reset_name="axi_pll_resetn", locked_name="axi_pll_lock")
    axi_pll.find(f"{{{PT}}}adv_prop").attrib.update(
        ref_clock_mode="core", feedback_clock_name="axi_pll_feedback")
    params = axi_pll.find(f"{{{PT}}}gen_param")
    params.remove(block(params, "param", "REFCLK"))
    axi_clock.attrib.update(number="0", out_divider=str(output_divider))
    feedback = deepcopy(axi_clock)
    feedback.attrib.update(name="axi_pll_feedback", number="1", out_divider=str(feedback_divider))
    insert_at = list(axi_pll).index(axi_pll.find(f"{{{PT}}}comp_prop"))
    axi_pll.insert(insert_at, axi_clock)
    axi_pll.insert(insert_at + 1, feedback)
    plls.append(axi_pll)
    ET.register_namespace("efxpt", PT)
    ET.indent(tree, space="    ")
    tree.write(periphery, encoding="utf-8", xml_declaration=True)


def check_board_frequency(report, mhz):
    frequency = re.search(
        r"^Clock Pin Name[ \t]*:[ \t]*axi0_ACLK\n"
        r"(?:[^\n]+\n)*?^Output Frequency[ \t]*:[ \t]*([\d.]+) MHz$",
        report.read_text(), re.M)
    expected = mhz
    if mhz in AXI_PLL_DIVIDERS:
        ref_divider, feedback_divider, output_divider = AXI_PLL_DIVIDERS[mhz]
        expected = 2400 * feedback_divider / (ref_divider * output_divider)
    if frequency is None or abs(float(frequency[1]) - expected) > 0.001:
        raise RuntimeError(f"Expected the PLL to drive AXI at {mhz} MHz. See {report}")


def check_timing(report, period_ns=PERIOD_NS):
    text = report.read_text()
    summary = text.split("Clock Relationship Summary (begin)", 1)[1]
    setup, hold = summary.split("Hold (Min) Clock Relationship", 1)
    hold = hold.split("Clock Relationship Summary (end)", 1)[0]
    for label, section in (("setup", setup), ("hold", hold)):
        rows = TIMING_ROW.findall(section)
        core = [row for row in rows if row[0] == row[1] == "axi0_ACLK"]
        video = [row for row in rows if row[1] == "hdmi_tx"]
        if not core or not video or any(float(row[3]) < 0 for row in rows):
            raise RuntimeError(f"Core or HDMI {label} timing did not pass. See {report}")
        if label == "setup" and any(float(row[2]) != round(period_ns, 3) for row in core):
            raise RuntimeError(f"Expected a {period_ns} ns core constraint in {report}")
        print(f"Worst {label} slack: core {min(float(r[3]) for r in core):+.3f} ns, "
              f"HDMI output {min(float(r[3]) for r in video):+.3f} ns", flush=True)



def core_constraints(path, period_ns):
    constraints, count = re.subn(
        r"(?m)^(create_clock -period )[\d.]+( -name axi0_ACLK\b)",
        rf"\g<1>{period_ns:.6f}\2", path.read_text(),
    )
    if count != 1:
        raise RuntimeError("Expected one core clock constraint")
    return constraints


def check_clock(target, efinity, period_ns):
    reports = target / "outflow"
    label = "board-clock" if period_ns == PERIOD_NS else "signoff"
    report = reports / f"{TOP}.{label}.timing.rpt"
    # Detail STA reads the routed database from its working directory.
    with TemporaryDirectory(prefix="board-clock-", dir=target) as directory:
        analysis = Path(directory)
        sources = {path.name: path for folder in (reports, target)
                   for path in folder.glob(f"{TOP}.*")}
        for name, path in sources.items():
            (analysis / name).symlink_to(path)
        constraints = core_constraints(target / f"{TOP}.sdc", period_ns)
        (analysis / "verify.sdc").write_text(constraints)
        (analysis / "verify.tcl").write_text("read_sdc verify.sdc\nreport_clocks -stdout\n")
        with report.open("w") as log:
            subprocess.run([str(efinity / "bin/efx_detail_sta"), "--prj", f"{TOP}.xml",
                            "-t", "verify.tcl"], cwd=analysis, stdout=log,
                           stderr=subprocess.STDOUT, check=True)
    check_timing(report, period_ns)


def check_signoff(target, efinity, route_period_ns, signoff_period_ns):
    if route_period_ns <= signoff_period_ns:
        try:
            check_timing(target / "outflow" / f"{TOP}.timing.rpt", route_period_ns)
            return
        except RuntimeError:
            if route_period_ns == signoff_period_ns:
                raise
    print(f"Checking the routed design at {1000 / signoff_period_ns:g} MHz.", flush=True)
    check_clock(target, efinity, signoff_period_ns)


def route_and_export(runner, target, efinity, threads, manifest, route_period_ns, signoff_period_ns):
    reports = target / "outflow"
    route = [*runner, "--flow", "pnr", "--pnr_opts", f"max_threads={threads}",
             "optimization_level=TIMING_3"]
    try:
        subprocess.run(route, cwd=target, check=True)
    except subprocess.CalledProcessError:
        log = reports / f"{TOP}.log"
        if not log.is_file() or "Caught SIGSEGV" not in log.read_text(errors="replace"):
            raise
        print("Efinity router crashed. Retrying from the mapped netlist.", flush=True)
        subprocess.run(route, cwd=target, check=True)

    check_signoff(target, efinity, route_period_ns, signoff_period_ns)
    routed = target / f"{TOP}.lbf"
    bitstream = reports / f"{TOP}.bit"
    hex_file = bitstream.with_suffix(".hex")
    subprocess.run([*runner, "--flow", "pgm", "--pgm_opts", f"source={routed}", f"dest={hex_file}"],
                   cwd=target, check=True)
    if not bitstream.is_file() or not bitstream.stat().st_size:
        raise RuntimeError("Efinity did not export the JTAG image")
    (reports / "doom-payload.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(bitstream, flush=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proc", type=Path, required=True)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--wad", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--dcache-ways", type=int, choices=(1, 2), default=2)
    parser.add_argument("--map-threads", type=int)
    parser.add_argument("--route-threads", type=int, default=5)
    parser.add_argument("--stream-dcache", action="store_true")
    parser.add_argument("--writeback-queue", action="store_true")
    parser.add_argument("--second-miss-slot", action="store_true")
    parser.add_argument("--route-period-ns", type=float)
    parser.add_argument("--board-mhz", type=int, choices=(160, *AXI_PLL_DIVIDERS), default=160)
    parser.add_argument("--signoff-mhz", type=int)
    args = parser.parse_args()
    if args.writeback_queue and not args.stream_dcache:
        parser.error("--writeback-queue requires --stream-dcache")
    if args.second_miss_slot and not args.writeback_queue:
        parser.error("--second-miss-slot requires --writeback-queue")
    if args.route_period_ns is not None and not 0 < args.route_period_ns <= PERIOD_NS:
        parser.error("--route-period-ns must be positive and at most 6.25")
    signoff_mhz = args.board_mhz if args.signoff_mhz is None else args.signoff_mhz
    if signoff_mhz < args.board_mhz:
        parser.error("--signoff-mhz must be at least the board clock")
    board_period = 1000 / args.board_mhz
    signoff_period = 1000 / signoff_mhz
    separate_axi_pll = args.board_mhz in AXI_PLL_DIVIDERS
    two_way = args.dcache_ways == 2
    map_threads = args.map_threads if args.map_threads is not None else (4 if two_way else 6)
    if min(map_threads, args.route_threads) < 1:
        parser.error("thread counts must be positive")
    if not os.environ.get("EFINITY_HOME"):
        parser.error("Source Efinity's bin/setup.sh before building")
    efinity = Path(os.environ["EFINITY_HOME"]).resolve()
    version = (efinity / "scripts/sw_version.txt").read_text().splitlines()[0]
    try:
        manifest, _ = read_payload(args.game, args.wad)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    target = args.out.resolve()
    if target == HERE:
        parser.error("--out must be separate from the source directory")
    target.mkdir(parents=True, exist_ok=True)
    reports = target / "outflow"
    bitstream = reports / f"{TOP}.bit"
    manifest_path = reports / "doom-payload.json"
    hex_file = bitstream.with_suffix(".hex")
    for stale in (bitstream, hex_file, manifest_path):
        stale.unlink(missing_ok=True)

    seed = args.seed if args.seed is not None else (TWO_WAY_SEED if two_way else 23)
    route_period = TWO_WAY_ROUTE_PERIOD_NS if two_way else board_period
    if args.route_period_ns is not None:
        route_period = args.route_period_ns
    stage_core(args.proc.resolve(), target, 4, 6, True, dcache_ways=args.dcache_ways)
    for name in (*BOARD_SOURCES[1:], "ti375_board.svh", f"{TOP}.peri.xml"):
        shutil.copyfile(HERE / name, target / name)
    if args.stream_dcache:
        for name in ("lizard_dcache.sv", "ti375_game.sv"):
            source = target / name
            source.write_text("`define LIZARD_DCACHE_STREAM\n" + source.read_text())
    top_flags = ""
    if args.writeback_queue:
        top_flags += "`define LIZARD_DCACHE_WB_QUEUE\n"
    if args.second_miss_slot:
        top_flags += "`define LIZARD_DCACHE_MISS_SLOT\n"
    if top_flags:
        for name in ("lizard_cached.sv", "lizard_dcache.sv", "ti375_game.sv", "ti375_axi_line.sv"):
            source = target / name
            source.write_text(top_flags + source.read_text())
    sdc = HERE / f"{TOP}.sdc"
    map_period = TWO_WAY_MAP_PERIOD_NS if two_way and not separate_axi_pll else board_period
    map_constraints = core_constraints(sdc, map_period)
    route_constraints = core_constraints(sdc, route_period)
    top = (HERE / f"{TOP}.sv").read_text()
    if separate_axi_pll:
        configure_axi_pll(target / f"{TOP}.peri.xml", args.board_mhz)
        top = "`define LIZARD_TI375_AXI_PLL\n" + top
        map_constraints = map_constraints.replace("cfg_done ddr_pll_lock uart_rx",
                                                  "cfg_done ddr_pll_lock axi_pll_lock uart_rx")
        route_constraints = route_constraints.replace("cfg_done ddr_pll_lock uart_rx",
                                                      "cfg_done ddr_pll_lock axi_pll_lock uart_rx")
    (target / sdc.name).write_text(map_constraints)
    top = top.replace("CPU_MHZ=160", f"CPU_MHZ={args.board_mhz}")
    game_lines = (manifest["game_bytes"] + 63) // 64
    top, count = re.subn(r"\bGAME_LINES=\d+", f"GAME_LINES={game_lines}", top)
    if count != 1:
        raise RuntimeError("Expected one game line-count parameter")
    (target / f"{TOP}.sv").write_text(top_flags + top)
    core_sources = ("proc.sv", "lizard_cached.sv", "lizard_icache.sv", "lizard_dcache.sv", "lizard_line_port.sv")
    write_project(target / f"{TOP}.xml", version, seed, (*BOARD_SOURCES, *core_sources), top=TOP)

    runner = [sys.executable, str(efinity / "scripts/efx_run.py"), f"{TOP}.xml"]
    subprocess.run([*runner, "--flow", "map", "--map_opts", f"max_threads={map_threads}"],
                   cwd=target, check=True)
    if route_period != map_period:
        (target / sdc.name).write_text(route_constraints)
    subprocess.run([*runner, "--flow", "interface"], cwd=target, check=True)
    check_board_frequency(reports / f"{TOP}.pt.rpt", args.board_mhz)
    route_and_export(runner, target, efinity, args.route_threads, manifest, route_period, signoff_period)


if __name__ == "__main__":
    main()
