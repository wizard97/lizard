#!/usr/bin/env python3
"""Build the single-clock Lizard timing harness for the Efinix Ti375 C529 kit."""

import argparse
import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET


TOP = "lizard_ti375_timing"
DEVICE = "Ti375C529"
NS = "http://www.efinixinc.com/enf_proj"
CORE_SOURCES = ("proc.sv", "lizard_icache.sv", "lizard_dcache.sv", "lizard_cached.sv")


def write_project(path, version, seed, sources, top=TOP):
    ET.register_namespace("efx", NS)
    project = ET.Element(f"{{{NS}}}project", name=top, sw_version=version)

    def add(parent, tag, **attributes):
        return ET.SubElement(parent, f"{{{NS}}}{tag}", attributes)

    device = add(project, "device_info")
    add(device, "family", name="Titanium")
    add(device, "device", name=DEVICE)
    add(device, "timing_model", name="C4")
    design = add(project, "design_info", def_veri_version="verilog_2k", def_vhdl_version="vhdl_2008")
    add(design, "top_module", name=top)
    for source in sources:
        add(design, "design_file", name=source, version="default", library="default")
    constraints = add(project, "constraint_info")
    add(constraints, "sdc_file", name=f"{top}.sdc")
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


def configure_board(efinity):
    pt_home = Path(os.environ.setdefault("EFXPT_HOME", str(efinity / "pt")))
    sys.path.insert(0, str(pt_home / "bin"))
    from api_service.design import DesignAPI

    design = DesignAPI(True)
    design.create(TOP, DEVICE, "./", overwrite=True)
    design.create_input_clock_gpio("clk")
    design.create_input_gpio("reset_n")
    design.create_input_gpio("stimulus")
    design.create_output_gpio("monitor")
    design.set_iobank_voltage("2C", "1.8")
    design.set_iobank_voltage("TL1_TL5", "3.3")
    design.set_iobank_voltage("2B", "1.2")
    design.set_iobank_voltage("BL2_BL3", "3.3")

    # Development kit oscillator OSC3, pushbuttons SW3/SW4, and LED9.
    for signal, resource, standard in (
        ("clk", "GPIOT_P_36", "1.8_V_LVCMOS"),
        ("reset_n", "GPIOL_52", "3.3_V_LVCMOS"),
        ("stimulus", "GPIOT_P_19", "1.2_V_LVCMOS"),
        ("monitor", "GPIOL_23", "3.3_V_LVCMOS"),
    ):
        design.assign_resource(signal, resource)
        design.set_property(signal, "IO_STANDARD", standard)
    design.set_property("clk", "IN_PIN", "clk")
    design.set_property("reset_n", "PULL_OPTION", "WEAK_PULLUP")
    design.set_property("stimulus", "PULL_OPTION", "WEAK_PULLUP")
    if not design.check_design():
        raise RuntimeError("Efinity rejected the board interface configuration")
    design.generate(enable_bitstream=True)
    design.save()


def stage_core(proc, out_dir, icache_ways, icache_line_bits, line_transfers, dcache_ways=1):
    """Prepare the generated core and caches for Efinity mapping."""
    source_dir = Path(__file__).resolve().parent
    sources = CORE_SOURCES + ("lizard_line_port.sv",) if line_transfers else CORE_SOURCES
    rtl = proc.read_text()
    dual_retire = re.search(r"(?m)^\s*input\s+logic\b[^,\n]*\benable_dual_retire,", rtl)
    split_data_ports = 'mb_recv_store_rdy' in rtl
    split_flag = "`define LIZARD_SPLIT_DATA_PORTS\n" if split_data_ports else ""
    if 'cache_load_hint_admit' in rtl:
        split_flag += "`define LIZARD_SPECULATIVE_LOAD_WAKEUP\n"
    for name in sources:
        if name == "proc.sv":
            # Efinity rejects bit-selects applied to a packed vector slice.
            # Select the same bit directly for the two generated load-tag fields.
            for port in ("mb_recv_msg", "mb_recv_load_msg"):
                rtl = rtl.replace(f"{port}[(71)-1:69][0]", f"{port}[69]")
            for port in ("mb_send_msg", "mb_send_load_msg"):
                rtl = rtl.replace(f"{port}[(64)-1:0][0]", f"{port}[0]")
            # PyMTL emits a backwards bridge for the two statically
            # driven entries of the mixed combinational next_crossed array.
            for index in re.findall(r"^  assign next_crossed\$(\d+) = (?!next_crossed\[).+;$", rtl, re.M):
                going_backwards = rf"^  assign next_crossed\${index} = next_crossed\[\s*{int(index)}\];$"
                rtl, count = re.subn(going_backwards,
                    f"  assign next_crossed[{int(index)}] = next_crossed${index};", rtl, flags=re.M)
                if count != 1:
                    raise RuntimeError(f"Unexpected next_crossed bridge for index {index}")
            if '`ifdef LIZARD_EFX_PREDICTOR_RAM' in rtl:
                rtl = '`define LIZARD_EFX_PREDICTOR_RAM\n' + rtl
            (out_dir / name).write_text(rtl)
        elif name == "lizard_dcache.sv":
            config = "`define LIZARD_EFX_BANKS\n" + split_flag
            if line_transfers:
                config += "`define LIZARD_DCACHE_LINE_BITS 6\n"
            if dcache_ways != 1:
                config += f"`define LIZARD_DCACHE_WAYS {dcache_ways}\n"
            (out_dir / name).write_text(config + (source_dir / name).read_text())
        elif name == "lizard_line_port.sv":
            shutil.copyfile(source_dir.parent / "common" / name, out_dir / name)
        elif name == "lizard_cached.sv":
            config = "`define LIZARD_NATIVE\n" + split_flag
            if dual_retire:
                config += "`define LIZARD_DUAL_RETIRE\n"
            (out_dir / name).write_text(config + (source_dir / name).read_text())
        elif name == "lizard_icache.sv" and icache_ways == 4:
            cache = source_dir.parent / "common/lizard_icache_associative.sv"
            (out_dir / name).write_text(f"`define LIZARD_ICACHE_LINE_BITS {icache_line_bits}\n" + cache.read_text())
        else:
            shutil.copyfile(source_dir / name, out_dir / name)
    return sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proc", type=Path, required=True, help="Generated proc.sv")
    parser.add_argument("--period-ns", type=float, default=20 / 3)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--icache-index", type=int, default=10)
    parser.add_argument("--icache-ways", type=int, choices=(1, 4), default=1)
    parser.add_argument("--icache-line-bits", type=int, choices=(4, 5, 6), default=4)
    parser.add_argument("--line-transfers", action="store_true")
    parser.add_argument("--dcache-index", type=int, default=11)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not math.isfinite(args.period_ns) or args.period_ns <= 0:
        parser.error("--period-ns must be finite and positive")
    if args.threads < 1:
        parser.error("--threads must be positive")
    if not 1 <= args.icache_index <= 18 or not 9 <= args.dcache_index <= 18:
        parser.error("cache indices must leave a nonempty tag and at least two D-cache banks")
    if args.icache_ways == 4 and args.icache_index + 4 <= args.icache_line_bits + 2:
        parser.error("the associative I-cache needs at least two sets")

    if args.line_transfers and (args.icache_ways != 4 or args.icache_line_bits != 6):
        parser.error("line transfers require a four-way 64-byte instruction cache")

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
    proc = args.proc.resolve()
    if not proc.is_file():
        parser.error("--proc must point to generated RTL")
    if out_dir == source_dir:
        parser.error("--out must be a separate build directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chdir(out_dir)
    sources = stage_core(proc, out_dir, args.icache_ways, args.icache_line_bits, args.line_transfers)
    top_source = f"{TOP}.sv"
    config = (
        f"`define LIZARD_TI375_ICACHE_INDEX {args.icache_index}\n"
        f"`define LIZARD_TI375_DCACHE_INDEX {args.dcache_index}\n"
    )
    if args.line_transfers:
        config += "`define LIZARD_LINE_TRANSFERS\n"
    Path(top_source).write_text(config + (source_dir / top_source).read_text())

    write_project(Path(f"{TOP}.xml"), version, args.seed, (*CORE_SOURCES, top_source, *sources[len(CORE_SOURCES):]))
    configure_board(efinity)
    Path(f"{TOP}.sdc").write_text(
        f"create_clock -name core -period {args.period_ns:.12g} [get_ports {{clk}}]\n"
        "set_false_path -from [get_ports {reset_n stimulus}]\n"
        "set_false_path -to [get_ports {monitor}]\n"
    )
    flow = [sys.executable, str(run_script), f"{TOP}.xml"]
    subprocess.run(
        [*flow, "--flow", "compile", "--map_opts", f"max_threads={args.threads}",
         "--pnr_opts", f"max_threads={args.threads}", "optimization_level=TIMING_3"],
        check=True,
    )
    report = Path("outflow") / f"{TOP}.timing.rpt"
    slacks = re.findall(r"^\s+core\s+core\s+[\d.]+\s+(-?[\d.]+)", report.read_text(), re.M)
    if len(slacks) != 2 or any(float(slack) < 0 for slack in slacks):
        raise RuntimeError("Core setup or hold timing failed. Check " + str(report))

    image = out_dir / "outflow" / f"{TOP}.hex"
    if not image.is_file():
        # The routed LBF is written at the project root, while the default
        # programmer stage searches its own work directory.
        routed = out_dir / f"{TOP}.lbf"
        subprocess.run(
            [*flow, "--flow", "pgm", "--pgm_opts", f"source={routed}", f"dest={image}"],
            check=True,
        )
    if not image.is_file() or not image.stat().st_size:
        raise RuntimeError("Efinity did not export the programming image")
    print(image)


if __name__ == "__main__":
    main()
