#!/usr/bin/env python3
"""PMOD pin identification design for Digilent Arty A7.

Each of the 32 PMOD data pins transmits its FPGA pin name
(e.g. "G13\\r\\n") as 1200-baud 8N1 UART. Connect any RPi GPIO to
any PMOD pin and decode the name to determine the cable mapping.

Pin names are extracted from the LiteX platform's connector definitions,
so the output matches the FPGA package ball names exactly.

The four Pmods take turns with their top rows (#272). The Digilent Pmod HAT joins its JA pins 2-4 and JB pins
2-4 on the same three Raspberry Pi GPIOs (10, 9, 11), so two Arty pins end on each of those, and two senders
there at once collide. Which two depends on the cabling, and the fleet's differs: so every Pmod has a turn of
its own, and no cabling puts two senders on one wire. In its turn a Pmod's top row sends for TURN_S while the
other three top rows are high impedance, then nobody does for GAP_S. The whole row takes turns, not only pins
2-4: the Arty's JC is measured with its pins 1 and 2 the other way round. The bottom rows have wires of their
own on any HAT connector, and send all the time.

No CPU, no firmware. Pure gateware.
"""

import sys
from pathlib import Path

# Add repo root so designs._shared is importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from litex.build.generic_platform import IOStandard, Pins
from litex_boards.platforms.digilent_arty import Platform
from migen import *
from pmod_pin_id import Turns, UARTTxIdentifier

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.build_helpers import board_dir, flow_suffix
from designs._shared.platform_fixups import require_timing
from designs._shared.yosys_workarounds import YOSYS_TEMPLATE_STRIP_SCOPEINFO

# Connector names to scan (all PMOD connectors on the Arty).
CONNECTORS = ["pmoda", "pmodb", "pmodc", "pmodd"]

BAUD_RATE = 1200
SYS_CLK_FREQ = 100e6

TOP_ROW = 4  # a Pmod's first four signals: pins 1-4
# A turn is at least five labels ("G13\r\n" is 5 characters, 46 ms at 1200 baud with the idle bit between
# characters). The gap is longer than a label, so the Pmod whose turn ended has finished its last label, and
# released its pins, before the next one starts.
TURN_S = 0.3
GAP_S = 0.1
CYCLE_S = len(CONNECTORS) * (TURN_S + GAP_S)


def build_pin_list(platform):
    """Build list of (resource_pin, label) using FPGA pin names from platform.

    Extracts pin names from the platform's connector table so the
    transmitted label is the actual FPGA ball name (e.g. "G13").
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


def turn_of(resource_pin):
    """Whose turn a top-row pin sends in (its Pmod's place in CONNECTORS); None for a pin that sends all the time."""
    connector, index = resource_pin.split(":")
    return CONNECTORS.index(connector) if int(index) < TOP_ROW else None


def build_io_extensions(pin_list):
    """Build IO extensions: one single-bit output per pin."""
    return [
        (f"pin_id_{i}", 0, Pins(resource_pin), IOStandard("LVCMOS33"))
        for i, (resource_pin, _label) in enumerate(pin_list)
    ]


class PMODPinIdentifier(Module):
    def __init__(self, platform, pin_list):
        self.submodules.turns = turns = Turns(int(SYS_CLK_FREQ // 1000), int(TURN_S * 1000), int(GAP_S * 1000),
                                              groups=len(CONNECTORS))  # fmt: skip
        for i, (resource_pin, label) in enumerate(pin_list):
            pin = platform.request(f"pin_id_{i}")
            group = turn_of(resource_pin)
            if group is None:
                self.submodules += UARTTxIdentifier(pin, label, int(SYS_CLK_FREQ), baud=BAUD_RATE)
                continue
            # Driven only while this pin sends a label, in its Pmod's turn.
            pad = TSTriple()
            self.specials += pad.get_tristate(pin)
            tx = UARTTxIdentifier(pad.o, label, int(SYS_CLK_FREQ), baud=BAUD_RATE, run=turns.run[group])
            self.submodules += tx
            self.comb += pad.oe.eq(tx.sending)


def design(variant="a7-35", toolchain="openxc7"):
    """The platform with one output per Pmod pin, the pin list and the module: everything main() builds but the
    toolchain's own fixes and the build. tests/test_pmod_pin_id_elaborate.py elaborates it without a toolchain."""
    platform = Platform(variant=variant, toolchain=toolchain)
    pin_list = build_pin_list(platform)
    platform.add_extension(build_io_extensions(pin_list))
    module = PMODPinIdentifier(platform, pin_list)
    require_timing(platform, {})  # runs on the board clock, which the platform constrains
    return platform, pin_list, module


def main():
    import argparse
    parser = argparse.ArgumentParser(description="PMOD Pin Identification for Arty A7")
    parser.add_argument("--variant", default="a7-35", choices=["a7-35", "a7-100"])
    parser.add_argument("--toolchain", default="openxc7", choices=["openxc7", "vivado"])
    parser.add_argument("--synth-mode", default=None, choices=["vivado", "yosys"],
                        help="Vivado synthesis mode (only honoured with "
                             "--toolchain=vivado; default vivado. Use 'yosys' "
                             "for the Yosys→Vivado hybrid flow).")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()

    platform, pin_list, module = design(args.variant, args.toolchain)

    # Print the pin list for reference during build.
    print(f"PMOD Pin ID: {len(pin_list)} pins")
    for resource_pin, label in pin_list:
        print(f"  {resource_pin:10s} -> {label.strip()!r}")

    # Apply yosys workaround for openxc7
    if args.toolchain == "openxc7" and hasattr(platform.toolchain, "_yosys_template"):
        platform.toolchain._yosys_template = list(YOSYS_TEMPLATE_STRIP_SCOPEINFO)

    if args.build:
        # Write to build/<board>-<variant>-<flow>/gateware/<platform>.bit
        # to match LiteX Builder's layout used by the other designs.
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
