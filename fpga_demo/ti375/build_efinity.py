#!/usr/bin/env python3
"""Build the uncached Lizard and hard LPDDR4 interface for Ti375C529."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET


TOP = "lizard_ti375_dram"
DEVICE = "Ti375C529"
NS = "http://www.efinixinc.com/enf_proj"
SOURCES = ("proc.sv", "lizard_uncached.sv", "lizard_ti375_word_port.sv", f"{TOP}.sv")


def write_project(path, version, seed):
    ET.register_namespace("efx", NS)
    project = ET.Element(f"{{{NS}}}project", name=TOP, sw_version=version)

    def add(parent, tag, **attributes):
        return ET.SubElement(parent, f"{{{NS}}}{tag}", attributes)

    device = add(project, "device_info")
    add(device, "family", name="Titanium")
    add(device, "device", name=DEVICE)
    add(device, "timing_model", name="C4")
    design = add(project, "design_info", def_veri_version="verilog_2k", def_vhdl_version="vhdl_2008")
    add(design, "top_module", name=TOP)
    for source in SOURCES:
        add(design, "design_file", name=source, version="default", library="default")
    constraints = add(project, "constraint_info")
    add(constraints, "sdc_file", name=f"{TOP}.sdc")
    add(project, "misc_info")
    add(project, "ip_info")
    add(project, "synthesis", tool_name="efx_map")
    route = add(project, "place_and_route", tool_name="efx_pnr")
    add(route, "param", name="seed", value=str(seed), value_type="e_integer")
    add(route, "param", name="placer_effort_level", value="2", value_type="e_option")
    program = add(project, "bitstream_generation", tool_name="efx_pgm")
    add(program, "param", name="mode", value="active", value_type="e_option")
    add(program, "param", name="width", value="1", value_type="e_option")
    ET.ElementTree(project).write(path, encoding="utf-8", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=23)
    parser.add_argument("--proc", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--out", type=Path, default=Path("efinity"))
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")

    efinity_home = os.environ.get("EFINITY_HOME")
    if not efinity_home:
        parser.error("Source Efinity's bin/setup.sh before running this script")
    efinity = Path(efinity_home).resolve()
    version_path = efinity / "scripts" / "sw_version.txt"
    run_script = efinity / "scripts" / "efx_run.py"
    if not version_path.is_file() or not run_script.is_file():
        parser.error("EFINITY_HOME does not point to a complete Efinity installation")
    version = version_path.read_text().splitlines()[0]

    source_dir = Path(__file__).resolve().parent
    out_dir = args.out.resolve()
    if out_dir == source_dir:
        parser.error("--out must be a separate build directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = args.proc.resolve()
    os.chdir(out_dir)
    for name in SOURCES:
        if name == "proc.sv":
            # Efinity rejects bit-selects applied to a packed vector slice.
            # Select the same bit directly for the two generated load-tag fields.
            rtl = proc.read_text()
            rtl = rtl.replace("mb_recv_msg[(71)-1:69][0]", "mb_recv_msg[69]")
            rtl = rtl.replace("mb_send_msg[(64)-1:0][0]", "mb_send_msg[0]")
            Path(name).write_text(rtl)
        else:
            source = (source_dir.parent / "common" if name == "lizard_uncached.sv"
                      else source_dir)
            shutil.copyfile(source / name, name)
    for suffix in ("peri.xml", "sdc"):
        name = f"{TOP}.{suffix}"
        shutil.copyfile(source_dir / name, name)
    write_project(Path(f"{TOP}.xml"), version, args.seed)
    tool_state = out_dir / "tool-state"
    tool_state.mkdir(exist_ok=True)
    user_state = tool_state / "user"
    user_state.mkdir(exist_ok=True)
    settings = tool_state / "user_dir.ini"
    settings.write_text(f"[General]\nEFINITY_USER_DIR={user_state}\n")
    tool_env = dict(os.environ, XDG_CONFIG_HOME=str(tool_state),
                    EFINITY_USER_DIR_INI=str(settings))
    subprocess.run(
        [sys.executable, "-u", str(run_script), f"{TOP}.xml", "--flow", "compile",
         "--pnr_opts", f"max_threads={args.threads}", "optimization_level=TIMING_3"],
        check=True, env=tool_env)


if __name__ == "__main__":
    main()
