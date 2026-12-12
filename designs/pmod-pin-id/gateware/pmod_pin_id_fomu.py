#!/usr/bin/env python3
"""Pin identification design for the Kosagi Fomu EVT, on the Pi's header.

The EVT plugs onto the Pi's 40-pin header. Each of the six DBG lines that join
the iCE40 to it (the platform's `dbg` connector) continuously transmits its
iCE40 package pin number (e.g. "20\\r\\n") as 1200-baud 8N1 UART, for
identify_pmod_pins.py --board fomu to read. The board's Pmod pads reach no Pi
pin, so they are not driven (#202).

No CPU, no firmware. Pure gateware.
"""

import sys
from pathlib import Path

# Add repo root so designs._shared is importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from litex.build.generic_platform import IOStandard, Pins
from litex_boards.platforms.kosagi_fomu_evt import Platform
from migen import *
from pmod_pin_id import UARTTxIdentifier

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.build_helpers import board_dir, flow_suffix
from designs._shared.platform_fixups import require_timing

CONNECTORS = ["dbg"]

BAUD_RATE = 1200
SYS_CLK_FREQ = 48e6


def build_pin_list(platform):
    """Build list of (resource_pin, label) using FPGA pin names from platform.

    Extracts pin names from the platform's connector table so the
    transmitted label is the actual iCE40 package pin number (e.g. "20").
    """
    pins = []
    for connector_name in CONNECTORS:
        connector_pins = platform.constraint_manager.connector_manager.connector_table[connector_name]
        for idx in range(len(connector_pins)):
            resource_pin = f"{connector_name}:{idx}"
            fpga_pin = connector_pins[idx]
            label = f"{fpga_pin}\r\n"
            pins.append((resource_pin, label))
    return pins


def build_io_extensions(pin_list):
    """Build IO extensions: one single-bit output per pin."""
    return [
        (f"pin_id_{i}", 0, Pins(resource_pin), IOStandard("LVCMOS33"))
        for i, (resource_pin, _label) in enumerate(pin_list)
    ]


class PMODPinIdentifier(Module):
    def __init__(self, platform, pin_list):
        # iCE40 needs an explicit clock domain — connect clk48 directly to sync.
        clk48 = platform.request("clk48")
        self.clock_domains.cd_sys = ClockDomain("sys")
        self.comb += self.cd_sys.clk.eq(clk48)

        for i, (_resource_pin, label) in enumerate(pin_list):
            pin = platform.request(f"pin_id_{i}")
            tx = UARTTxIdentifier(pin, label, int(SYS_CLK_FREQ), baud=BAUD_RATE)
            self.submodules += tx


def design(toolchain="icestorm"):
    """The platform with one output per DBG line, the pin list and the module: everything main() builds but the
    build. tests/test_pmod_pin_id_elaborate.py elaborates it without a toolchain."""
    platform = Platform(toolchain=toolchain)
    pin_list = build_pin_list(platform)
    platform.add_extension(build_io_extensions(pin_list))
    module = PMODPinIdentifier(platform, pin_list)
    require_timing(platform, {})  # runs on the board clock, which the platform constrains
    return platform, pin_list, module


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Pin Identification for the Fomu EVT")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()

    platform, pin_list, module = design()

    # Print the pin mapping for reference
    print(f"Pin ID: {len(pin_list)} pins")
    for resource_pin, label in pin_list:
        print(f"  {resource_pin:12s} -> {label.strip()!r}")

    if args.build:
        # Write to build/fomu-evt-yosys-nextpnr/gateware/<platform>.bin to
        # match LiteX Builder's layout used by the other designs.
        board = board_dir("fomu", "evt") + flow_suffix("icestorm")
        build_dir = str(
            Path(__file__).resolve().parent.parent / "build" / board / "gateware"
        )
        platform.build(module, build_dir=build_dir, build_name=platform.name)


if __name__ == "__main__":
    main()
