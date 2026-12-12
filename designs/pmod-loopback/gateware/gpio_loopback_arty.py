#!/usr/bin/env python3
"""Pure GPIO loopback test for Digilent Arty A7.

Pmod pins 1 and 7-10 of PMOD A = input from the RPi PMOD HAT
The same pins of PMOD B        = output to the RPi PMOD HAT
Output = ~Input (bitwise inversion)

No CPU, no UART, no firmware. The RPi drives PMOD A pins via the
PMOD HAT and reads PMOD B pins to verify the connection.

Pins 2-4 are left alone: the HAT joins JA2-4 to JB2-4, so an output there
would drive its own input, and fight the Pi. The wiring test covers them.
"""

import sys
from pathlib import Path

# Add repo root so designs._shared is importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from litex.build.generic_platform import IOStandard, Pins
from litex_boards.platforms.digilent_arty import Platform
from migen import *

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.build_helpers import board_dir, flow_suffix
from designs._shared.platform_fixups import require_timing
from designs._shared.yosys_workarounds import YOSYS_TEMPLATE_STRIP_SCOPEINFO

# Pin extension: use PMOD A as input, PMOD B as output.
_loopback_io = [
    ("loopback_in", 0,
        Pins("pmoda:0 pmoda:4 pmoda:5 pmoda:6 pmoda:7"),
        IOStandard("LVCMOS33")),
    ("loopback_out", 0,
        Pins("pmodb:0 pmodb:4 pmodb:5 pmodb:6 pmodb:7"),
        IOStandard("LVCMOS33")),
]


class GPIOLoopback(Module):
    def __init__(self, platform):
        inp = platform.request("loopback_in")
        out = platform.request("loopback_out")
        self.comb += out.eq(~inp)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="GPIO Loopback for Arty A7")
    parser.add_argument("--variant", default="a7-35", choices=["a7-35", "a7-100"])
    parser.add_argument("--toolchain", default="openxc7", choices=["openxc7", "vivado"])
    parser.add_argument("--synth-mode", default=None, choices=["vivado", "yosys"],
                        help="Vivado synthesis mode (only honoured with "
                             "--toolchain=vivado; default vivado. Use 'yosys' "
                             "for the Yosys→Vivado hybrid flow).")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()

    platform = Platform(variant=args.variant, toolchain=args.toolchain)
    platform.add_extension(_loopback_io)

    module = GPIOLoopback(platform)

    # Apply yosys workaround for openxc7
    if args.toolchain == "openxc7" and hasattr(platform.toolchain, "_yosys_template"):
        platform.toolchain._yosys_template = list(YOSYS_TEMPLATE_STRIP_SCOPEINFO)

    require_timing(platform, {})  # no clock: strict mode only
    if args.build:
        # Write to build/<board>-<variant>-<flow>/gateware/<platform>.bit
        # so the path matches LiteX Builder's layout (what the other
        # designs in this repo use). platform.name is "digilent_arty"
        # here (the litex_boards module basename).
        build_dir = str(
            Path(__file__).resolve().parent.parent
            / "build"
            / f"{board_dir('arty', args.variant)}{flow_suffix(args.toolchain, args.synth_mode)}"
            / "gateware"
        )
        build_kwargs = {"build_dir": build_dir, "build_name": platform.name}
        if args.toolchain == "vivado":
            build_kwargs["synth_mode"] = args.synth_mode or "vivado"
        platform.build(module, **build_kwargs)


if __name__ == "__main__":
    main()
