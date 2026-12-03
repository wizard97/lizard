#!/usr/bin/env python3
"""Build a timing-checked 160 MHz Ti375 P1 Doom JTAG image."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from load import read_payload

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from fpga_demo.ti375.build_efinity import stage_core, write_project

TOP = "ti375_doom_p1"
PERIOD_NS = 6.25
TWO_WAY_MAP_PERIOD_NS = 6.172840
TWO_WAY_ROUTE_PERIOD_NS = 6.060606
TWO_WAY_SEED = 59
BOARD_SOURCES = (f"{TOP}.sv", "ti375_axi_line.sv", "ti375_boot.sv", "ti375_uart.sv",
                 "pattern.sv", "ti375_game.sv", "ti375_doom_video.sv")
TIMING_ROW = re.compile(r"^\s*(\S+)\s+(\S+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+\([RF]-[RF]\)\s*$", re.M)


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
    parser.add_argument("--signoff-mhz", type=int, default=160)
    args = parser.parse_args()
    if args.writeback_queue and not args.stream_dcache:
        parser.error("--writeback-queue requires --stream-dcache")
    if args.second_miss_slot and not args.writeback_queue:
        parser.error("--second-miss-slot requires --writeback-queue")
    if args.route_period_ns is not None and not 0 < args.route_period_ns <= PERIOD_NS:
        parser.error("--route-period-ns must be positive and at most 6.25")
    if args.signoff_mhz < 160:
        parser.error("--signoff-mhz must be at least the 160 MHz board clock")
    signoff_period = 1000 / args.signoff_mhz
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
    route_period = TWO_WAY_ROUTE_PERIOD_NS if two_way else PERIOD_NS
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
    # The PLL remains at 160 MHz. Give the router a tighter setup target
    # for the two-way build to reproduce the qualified placement.
    sdc = HERE / f"{TOP}.sdc"
    map_period = TWO_WAY_MAP_PERIOD_NS if two_way else PERIOD_NS
    (target / sdc.name).write_text(core_constraints(sdc, map_period))
    top = (HERE / f"{TOP}.sv").read_text()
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
        (target / sdc.name).write_text(core_constraints(sdc, route_period))
    subprocess.run([*runner, "--flow", "interface"], cwd=target, check=True)
    route_and_export(runner, target, efinity, args.route_threads, manifest, route_period, signoff_period)


if __name__ == "__main__":
    main()
