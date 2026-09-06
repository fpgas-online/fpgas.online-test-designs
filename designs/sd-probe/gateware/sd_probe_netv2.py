#!/usr/bin/env python3
"""SD-bus activity probe for the Kosagi NeTV2.

Watches the NeTV2's FPGA SD-card bus lines (from the litex-boards platform:
CLK K18, CMD L13, DAT0 L15, DAT1 L16, DAT2 K14, DAT3/CD M13) and reports the
per-line edge activity over the FPGA UART (E14) as 115200-baud frames. Used
to find which NeTV2 has an SD card (or an external device) cabled into its SD
slot: the board whose SD bus is being driven is the one that is not quiet.

No CPU, no DDR. Pure gateware. The RPi UART RX (E13) is unused.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from litex.build.generic_platform import IOStandard, Misc, Pins
from litex_boards.platforms.kosagi_netv2 import Platform
from migen import *
from sd_probe import SDActivityProbe

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.platform_fixups import ensure_chipdb_symlink, fix_openxc7_device_name
from designs._shared.yosys_workarounds import YOSYS_TEMPLATE_STRIP_SCOPEINFO

SYS_CLK_FREQ = 50e6
BAUD_RATE = 115200

# SD bus pins in frame order (name, FPGA ball). From litex_boards kosagi_netv2
# (spisdcard/sdcard resources). Kept as raw inputs with a weak pull-up (the
# platform pulls these up), so an empty slot reads idle-high and quiet.
SD_PINS = [
    ("clk", "K18"),
    ("cmd", "L13"),
    ("d0", "L15"),
    ("d1", "L16"),
    ("d2", "K14"),
    ("d3", "M13"),
]


def sd_io():
    io = []
    for i, (_name, ball) in enumerate(SD_PINS):
        io.append(("sd_line", i, Pins(ball), IOStandard("LVCMOS33"), Misc("PULLUP TRUE")))
    io.append(("report_tx", 0, Pins("E14"), IOStandard("LVCMOS33")))
    return io


class SDProbe(Module):
    def __init__(self, platform):
        sd_lines = []
        for i, (name, _ball) in enumerate(SD_PINS):
            pad = platform.request("sd_line", i)
            meta = Signal(name=f"{name}_meta", reset=1)
            sync = Signal(name=f"{name}_sync", reset=1)
            self.sync += [meta.eq(pad), sync.eq(meta)]
            sd_lines.append((name, sync))
        self.submodules.probe = SDActivityProbe(
            report_pin=platform.request("report_tx"),
            sd_lines=sd_lines,
            sys_clk_freq=int(SYS_CLK_FREQ),
            baud=BAUD_RATE,
        )


def main():
    import argparse

    parser = argparse.ArgumentParser(description="SD-bus activity probe for NeTV2")
    parser.add_argument("--variant", default="a7-35", choices=["a7-35", "a7-100"])
    parser.add_argument("--toolchain", default="openxc7", choices=["openxc7", "vivado"])
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()

    platform = Platform(variant=args.variant, toolchain=args.toolchain)
    if args.toolchain == "openxc7":
        fix_openxc7_device_name(platform)
        ensure_chipdb_symlink(platform)

    platform.add_extension(sd_io())
    print(f"SD probe: watching {len(SD_PINS)} SD lines -> UART E14 @ {BAUD_RATE}")
    for name, ball in SD_PINS:
        print(f"  {name:4s} {ball}")

    module = SDProbe(platform)
    if args.toolchain == "openxc7" and hasattr(platform.toolchain, "_yosys_template"):
        platform.toolchain._yosys_template = list(YOSYS_TEMPLATE_STRIP_SCOPEINFO)

    if args.build:
        build_dir = str(Path(__file__).resolve().parent.parent / "build" / "netv2")
        platform.build(module, build_dir=build_dir)


if __name__ == "__main__":
    main()
