#!/usr/bin/env python3
"""HDMI loopback tracing design for Kosagi NeTV2.

Every TMDS pair of the two HDMI outputs (``hdmi_out 0`` = HDMI-A source
J10H, ``hdmi_out 1`` = HDMI-D source P10H) continuously transmits the name
of its ``_p`` ball (e.g. ``"W19\\r\\n"``) as 1200-baud 8N1 UART through an
OBUFDS. Every TMDS pair of the two HDMI inputs (``hdmi_in 0`` = HDMI-A sink
J11H, ``hdmi_in 1`` = overlay HDMI-A sink J12H) is received through an
IBUFDS and forwarded, one pair and one polarity at a time, to the RPi UART
on E14 so the host can read which output (if any) each input is cabled to.
See ``hdmi_loopback.py`` for the wire format.

Pin names and pair polarities are taken from the LiteX platform file, so the
transmitted labels are the FPGA package ball names exactly as listed there.
The three HPD sense inputs (U17, U18, V17; not in the platform file, from
the NeTV2 schematic sheet 05io) are reported as raw levels.

No CPU, no firmware. Pure gateware. The RPi UART RX (E13) is unused.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from hdmi_loopback import HDMILoopbackCore
from litex.build.generic_platform import Inverted, IOStandard, Pins, Subsignal
from litex.build.io import DifferentialInput, DifferentialOutput
from litex_boards.platforms.kosagi_netv2 import Platform
from migen import *

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.build_helpers import board_dir, flow_suffix
from designs._shared.platform_fixups import ensure_chipdb_symlink, fix_openxc7_device_name, require_timing
from designs._shared.yosys_workarounds import YOSYS_TEMPLATE_STRIP_SCOPEINFO

SYS_CLK_FREQ = 50e6
BAUD_RATE = 1200
CHANNELS = ["clk", "data0", "data1", "data2"]

# HPD sense inputs: (ball, schematic net). All go through 74AHC14 inverters
# on the board, so 0 = a sink is plugged in (HPD asserted).
HPD_SENSE = [
    ("U17", "HDMI_HPD_LL_N, hdmi_out 0 <-> hdmi_in 0 pass-through"),
    ("U18", "TX1_HPD_LL, hdmi_out 1"),
    ("V17", "OV0_HDMI_HPD_LV, hdmi_in 1"),
]


def hdmi_pairs(platform, name, number):
    """Return [(channel, p_ball, n_ball, inverted)] for a platform HDMI resource.

    Read from the platform's ``_io`` table so the labels this design
    transmits are guaranteed to match the platform file.
    """
    for resource in platform.constraint_manager.available:
        if resource[0] == name and resource[1] == number:
            subsignals = {s.name: s for s in resource[2:] if isinstance(s, Subsignal)}
            pairs = []
            for channel in CHANNELS:
                p = subsignals[f"{channel}_p"]
                n = subsignals[f"{channel}_n"]
                (p_ball,) = next(c for c in p.constraints if isinstance(c, Pins)).identifiers
                (n_ball,) = next(c for c in n.constraints if isinstance(c, Pins)).identifiers
                inverted = any(isinstance(c, Inverted) for c in p.constraints)
                pairs.append((channel, p_ball, n_ball, inverted))
            return pairs
    raise KeyError(f"{name} {number} not in platform")


def build_pin_tables(platform):
    """Collect the output and input pair lists: [(label, connector, channel, p, n, inverted)]."""
    outputs, inputs = [], []
    for number in (0, 1):
        for channel, p, n, inv in hdmi_pairs(platform, "hdmi_out", number):
            outputs.append((p, f"hdmi_out {number}", channel, p, n, inv))
        for channel, p, n, inv in hdmi_pairs(platform, "hdmi_in", number):
            inputs.append((p, f"hdmi_in {number}", channel, p, n, inv))
    return outputs, inputs


def build_io_extensions(outputs, inputs):
    """Raw TMDS pair resources (no Inverted() flag: the host applies the flags)."""
    io = []
    for i, (_label, _conn, _ch, p, n, _inv) in enumerate(outputs):
        io.append(("hdmi_tx_pair", i, Subsignal("p", Pins(p)), Subsignal("n", Pins(n)), IOStandard("TMDS_33")))
    for i, (_label, _conn, _ch, p, n, _inv) in enumerate(inputs):
        io.append(("hdmi_rx_pair", i, Subsignal("p", Pins(p)), Subsignal("n", Pins(n)), IOStandard("TMDS_33")))
    for i, (ball, _net) in enumerate(HPD_SENSE):
        io.append(("hpd_sense", i, Pins(ball), IOStandard("LVCMOS33")))
    # RPi UART: FPGA TX (E14) -> RPi GPIO15. Same ball as the platform's serial:tx.
    io.append(("report_tx", 0, Pins("E14"), IOStandard("LVCMOS33")))
    return io


class HDMILoopback(Module):
    def __init__(self, platform, outputs, inputs):
        tx_pairs = []
        for i, (label, _conn, _ch, _p, _n, _inv) in enumerate(outputs):
            pads = platform.request("hdmi_tx_pair", i)
            sig = Signal(name=f"tx_{label}", reset=1)
            self.specials += DifferentialOutput(sig, pads.p, pads.n)
            tx_pairs.append((label, sig))

        rx_pairs = []
        for i, (label, _conn, _ch, _p, _n, _inv) in enumerate(inputs):
            pads = platform.request("hdmi_rx_pair", i)
            sig = Signal(name=f"rx_{label}")
            self.specials += DifferentialInput(pads.p, pads.n, sig)
            rx_pairs.append((label, sig))

        hpd_pins = [(ball, platform.request("hpd_sense", i)) for i, (ball, _net) in enumerate(HPD_SENSE)]

        self.submodules.core = HDMILoopbackCore(
            report_pin=platform.request("report_tx"),
            tx_pairs=tx_pairs,
            rx_pairs=rx_pairs,
            hpd_pins=hpd_pins,
            sys_clk_freq=int(SYS_CLK_FREQ),
            baud=BAUD_RATE,
            board="netv2",
        )


def design(variant="a7-35", toolchain="openxc7"):
    """The platform, the output and input pair tables and the module: everything main() builds but the toolchain's
    own fixes and the build."""
    platform = Platform(variant=variant, toolchain=toolchain)
    outputs, inputs = build_pin_tables(platform)
    platform.add_extension(build_io_extensions(outputs, inputs))
    module = HDMILoopback(platform, outputs, inputs)
    require_timing(platform, {})  # runs on the board clock, which the platform constrains
    return platform, outputs, inputs, module


def main():
    import argparse

    parser = argparse.ArgumentParser(description="HDMI loopback tracing for NeTV2")
    parser.add_argument("--variant", default="a7-35", choices=["a7-35", "a7-100"])
    parser.add_argument("--toolchain", default="openxc7", choices=["openxc7", "vivado"])
    parser.add_argument("--synth-mode", default=None, choices=["vivado", "yosys"],
                        help="Vivado synthesis mode (only honoured with --toolchain=vivado; default vivado)")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()

    platform, outputs, inputs, module = design(args.variant, args.toolchain)

    if args.toolchain == "openxc7":
        fix_openxc7_device_name(platform)
        ensure_chipdb_symlink(platform)

    print(f"HDMI loopback: {len(outputs)} output pairs transmit, {len(inputs)} input pairs forwarded")
    for kind, table in (("TX", outputs), ("RX", inputs)):
        for label, conn, ch, p, n, inv in table:
            print(f"  {kind} {conn:10s} {ch:5s} p={p:<4s} n={n:<4s} {'inverted' if inv else '':8s} -> label {label!r}")
    for ball, net in HPD_SENSE:
        print(f"  HPD {ball:4s} {net}")

    if args.toolchain == "openxc7" and hasattr(platform.toolchain, "_yosys_template"):
        platform.toolchain._yosys_template = list(YOSYS_TEMPLATE_STRIP_SCOPEINFO)

    if args.build:
        # build/<board>-<variant>-<flow>/gateware/<platform>.bit, as the other designs
        flow = f"{board_dir('netv2', args.variant)}{flow_suffix(args.toolchain, args.synth_mode)}"
        build_dir = str(Path(__file__).resolve().parent.parent / "build" / flow / "gateware")
        build_kwargs = {"build_dir": build_dir, "build_name": platform.name}
        if args.toolchain == "vivado":
            build_kwargs["synth_mode"] = args.synth_mode or "vivado"
        platform.build(module, **build_kwargs)


if __name__ == "__main__":
    main()
