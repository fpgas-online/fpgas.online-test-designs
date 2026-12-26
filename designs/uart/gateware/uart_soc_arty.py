#!/usr/bin/env python3
"""
LiteX SoC target for UART test on Digilent Arty A7.

Builds a minimal SoC with CPU + BIOS + UART. The BIOS automatically prints
an identification banner on boot and provides an interactive serial console
that echoes characters -- this is all we need for the UART test.

Build command (from repo root):
    GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_arty.py \\
        --no-ident-version --toolchain openxc7 --build

With openXC7, CHIPDB defaults to chipdb/ at the repository's top (designs/README.md "Building"), and LiteX
finds the prjxray database in the openXC7 snap. The bitstream is written to:
    designs/uart/build/arty-<variant>-<flow>/gateware/digilent_arty.bit
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from litex.gen import *
from litex.soc.cores.clock import S7PLL
from litex.soc.integration.soc_core import SoCCore
from litex_boards.platforms import digilent_arty
from migen import *

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.build_helpers import board_dir, build_soc, default_soc_kwargs
from designs._shared.platform_fixups import require_timing
from designs._shared.yosys_workarounds import patch_yosys_template

# nextpnr-xilinx places this SoC at 66-93 MHz depending on the seed, so 100 MHz misses timing under openXC7;
# Vivado makes 100 MHz.
SYS_CLK_FREQ = {"openxc7": 75e6}

# CRG (Clock Reset Generator) ---------------------------------------------------------------------

class _CRG(LiteXModule):
    """Minimal CRG for Arty A7: generates sys clock from the 100 MHz on-board oscillator."""
    def __init__(self, platform, sys_clk_freq, with_rst=True):
        self.rst    = Signal()
        self.cd_sys = ClockDomain("sys")

        # Clk/Rst.
        clk100 = platform.request("clk100")
        rst    = ~platform.request("cpu_reset") if with_rst else 0

        # PLL.
        self.pll = pll = S7PLL(speedgrade=-1)
        self.comb += pll.reset.eq(rst | self.rst)
        pll.register_clkin(clk100, 100e6)
        pll.create_clkout(self.cd_sys, sys_clk_freq)
        platform.add_false_path_constraints(self.cd_sys.clk, pll.clkin)
        require_timing(platform, {self.cd_sys: sys_clk_freq})


# BaseSoC -----------------------------------------------------------------------------------------

class BaseSoC(SoCCore):
    def __init__(self, variant="a7-35", toolchain="vivado", sys_clk_freq=100e6, **kwargs):
        platform = digilent_arty.Platform(variant=variant, toolchain=toolchain)

        # CRG ----------------------------------------------------------------------------------
        self.crg = _CRG(platform, sys_clk_freq)

        # SoCCore ------------------------------------------------------------------------------
        SoCCore.__init__(self, platform, sys_clk_freq, **kwargs)


# Build --------------------------------------------------------------------------------------------

def main():
    from litex.build.parser import LiteXArgumentParser
    parser = LiteXArgumentParser(platform=digilent_arty.Platform, description="UART Test SoC for Arty A7")
    parser.add_target_argument("--variant",      default="a7-35",     help="Board variant (a7-35 or a7-100).")
    parser.add_target_argument("--sys-clk-freq", default=None, type=float,
        help="System clock frequency (default: 75 MHz with openXC7, 100 MHz with Vivado).")
    args = parser.parse_args()

    soc_kwargs = default_soc_kwargs(parser, ident="fpgas-online UART Test SoC -- Arty A7")

    soc = BaseSoC(
        variant      = args.variant,
        toolchain    = args.toolchain,
        sys_clk_freq = int(args.sys_clk_freq or SYS_CLK_FREQ.get(args.toolchain, 100e6)),
        **soc_kwargs,
    )

    patch_yosys_template(soc)
    build_soc(soc, parser, board_name=board_dir("arty", args.variant),
              gateware_file=__file__, args=args)


if __name__ == "__main__":
    main()
