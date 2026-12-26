#!/usr/bin/env python3
"""
LiteX SoC target for UART test on Sqrl Acorn CLE-215+ / NiteFury / LiteFury.

Same approach as the NeTV2 target: minimal SoC with CPU + BIOS + UART.
The Acorn UART connects to the RPi via the P2 header (FPGA TX=K2, RX=J2).
Serial port on the RPi is /dev/ttyAMA0 (GPIO14/15).

Build command (from repo root; CHIPDB defaults to chipdb/ there, see designs/README.md "Building"):
    GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_acorn.py \\
        --no-ident-version --toolchain openxc7 --build

Variants:
    cle-215+ : Acorn CLE-215+ (XC7A200T-3)
    cle-215  : Acorn CLE-215 / NiteFury (XC7A200T-2)
    cle-101  : LiteFury (XC7A100T-2)
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from litex.gen import *
from litex.soc.cores.clock import S7PLL
from litex.soc.integration.soc_core import SoCCore
from litex_boards.platforms import sqrl_acorn
from migen import *

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.acorn_p2 import fleet_platform
from designs._shared.build_helpers import board_dir, build_soc, default_soc_kwargs
from designs._shared.platform_fixups import ensure_chipdb_symlink, fix_openxc7_device_name, require_timing
from designs._shared.yosys_workarounds import patch_yosys_template

# nextpnr-xilinx places this SoC at 76-81 MHz on the CLE-215 (NiteFury), short of 100 MHz on every seed;
# Vivado makes 100 MHz.
SYS_CLK_FREQ = {"openxc7": 75e6}

# CRG (Clock Reset Generator) ---------------------------------------------------------------------


class _CRG(LiteXModule):
    """CRG for Acorn — based on official sqrl_acorn CRG, without IDELAYCTRL (no DDR)."""

    def __init__(self, platform, sys_clk_freq):
        self.rst    = Signal()
        self.cd_sys = ClockDomain()

        # Clk/Rst.
        clk200 = platform.request("clk200")

        # PLL.
        self.pll = pll = S7PLL()
        self.comb += pll.reset.eq(self.rst)
        pll.register_clkin(clk200, 200e6)
        pll.create_clkout(self.cd_sys, sys_clk_freq)
        platform.add_false_path_constraints(self.cd_sys.clk, pll.clkin)
        require_timing(platform, {self.cd_sys: sys_clk_freq})


# BaseSoC -----------------------------------------------------------------------------------------


class BaseSoC(SoCCore):
    def __init__(self, variant="cle-215+", toolchain="openxc7", sys_clk_freq=100e6, **kwargs):
        platform = fleet_platform(variant, toolchain)

        # Fix dashed device name for openXC7 compatibility.
        if toolchain == "openxc7":
            fix_openxc7_device_name(platform)

        # CRG ----------------------------------------------------------------------------------
        self.crg = _CRG(platform, sys_clk_freq)

        # SoCCore ------------------------------------------------------------------------------
        SoCCore.__init__(self, platform, sys_clk_freq, **kwargs)


# Build --------------------------------------------------------------------------------------------


def main():
    from litex.build.parser import LiteXArgumentParser

    parser = LiteXArgumentParser(platform=sqrl_acorn.Platform, description="UART Test SoC for Acorn/LiteFury")
    parser.add_target_argument(
        "--variant",
        default="cle-215+",
        choices=["cle-215+", "cle-215", "cle-101"],
        help="Board variant: cle-215+ (Acorn), cle-215 (NiteFury), cle-101 (LiteFury).",
    )
    parser.add_target_argument("--sys-clk-freq", default=None, type=float,
        help="System clock frequency (default: 75 MHz with openXC7, 100 MHz with Vivado).")
    args = parser.parse_args()

    soc_kwargs = default_soc_kwargs(parser, ident="fpgas-online UART Test SoC -- Acorn/LiteFury")

    soc = BaseSoC(
        variant=args.variant,
        toolchain=args.toolchain,
        sys_clk_freq=int(args.sys_clk_freq or SYS_CLK_FREQ.get(args.toolchain, 100e6)),
        **soc_kwargs,
    )

    ensure_chipdb_symlink(soc.platform)
    patch_yosys_template(soc)
    build_soc(soc, parser, board_name=board_dir("acorn", args.variant),
              gateware_file=__file__, args=args)


if __name__ == "__main__":
    main()
