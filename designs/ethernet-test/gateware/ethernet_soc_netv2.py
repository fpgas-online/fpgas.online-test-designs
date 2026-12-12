#!/usr/bin/env python3
# designs/ethernet-test/gateware/ethernet_soc_netv2.py
"""LiteX SoC with LiteEth (RMII) for NeTV2 Ethernet testing.

The NeTV2 has an independent RMII 100Base-T Ethernet PHY with:
  - RMII reference clock on pin D17 (50 MHz)
  - Separate RJ45 jack (not shared with the RPi's Ethernet)

This builds a standard LiteX SoC using the kosagi_netv2 target with
--with-ethernet enabled.

Note on yosys+nextpnr toolchain:
  DDR3 should be disabled and the clock frequency lowered when using the
  open-source toolchain.  This script therefore uses
  --integrated-main-ram-size=8192 and --sys-clk-freq=50e6 by default.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from litex.soc.integration.builder import Builder
from litex_boards.platforms import kosagi_netv2
from litex_boards.targets.kosagi_netv2 import BaseSoC

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer for Python >= 3.11
from designs._shared.build_helpers import board_dir, default_build_dir, flow_suffix
from designs._shared.platform_fixups import (
    ensure_chipdb_symlink,
    fix_openxc7_device_name,
    require_litex_boards_timing,
)
from designs._shared.yosys_workarounds import apply_nodram_workaround, patch_yosys_template

IDENT = "fpgas-online Ethernet Test SoC -- NeTV2"


class EthernetTestSoC(BaseSoC):
    """litex_boards' SoC with this design's ident.

    The target gives SoCCore its own ident ("LiteX SoC on NeTV2"), which says nothing of the design:
    the host test asks the BIOS for its ident to know the Ethernet test design is the one answering.
    """

    def add_identifier(self, name="identifier", identifier=IDENT, with_build_time=True):
        BaseSoC.add_identifier(self, name, identifier=IDENT, with_build_time=True)


def main():
    from litex.build.parser import LiteXArgumentParser
    parser = LiteXArgumentParser(platform=kosagi_netv2.Platform, description="Ethernet Test SoC for NeTV2")
    parser.add_target_argument("--variant", default="a7-100",
        choices=["a7-35", "a7-100"],
        help="NeTV2 FPGA variant: a7-35 (developer) or a7-100 (production)")
    parser.add_target_argument("--sys-clk-freq", default=50e6,  type=float, help="System clock frequency.")
    args = parser.parse_args()

    soc_kwargs = parser.soc_argdict
    soc_kwargs.pop("ident", None)
    soc_kwargs.pop("ident_version", None)
    soc_kwargs["uart_baudrate"] = 115200

    # The upstream NeTV2 BaseSoC doesn't pass toolchain to Platform, so we
    # monkey-patch the Platform default to match the requested toolchain.
    _orig_init = kosagi_netv2.Platform.__init__
    _toolchain = args.toolchain
    _variant = args.variant
    def _patched_platform_init(self, variant="a7-35", toolchain="vivado"):
        _orig_init(self, variant=_variant, toolchain=_toolchain)
    kosagi_netv2.Platform.__init__ = _patched_platform_init

    soc = EthernetTestSoC(
        sys_clk_freq  = int(args.sys_clk_freq),
        with_ethernet = True,
        **soc_kwargs,
    )

    # Restore original init
    kosagi_netv2.Platform.__init__ = _orig_init

    fix_openxc7_device_name(soc.platform)
    ensure_chipdb_symlink(soc.platform)

    require_litex_boards_timing(soc, args.sys_clk_freq)
    patch_yosys_template(soc)
    apply_nodram_workaround(soc)

    board_name = board_dir("netv2", args.variant) + flow_suffix(
        parser._toolchain, parser.toolchain_argdict.get("synth_mode"))
    builder_kwargs = parser.builder_argdict
    builder_kwargs["output_dir"] = default_build_dir(__file__, board_name)
    builder = Builder(soc, **builder_kwargs)
    if args.build:
        builder.build(**parser.toolchain_argdict)

    if args.load:
        prog = soc.platform.create_programmer()
        prog.load_bitstream(builder.get_bitstream_filename(mode="sram"))


if __name__ == "__main__":
    main()
