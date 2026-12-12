#!/usr/bin/env python3
"""
LiteX SoC target for DDR memory test on Kosagi NeTV2.

NeTV2 DRAM: 512 MiB, 32-bit DDR3 (4 byte lanes): two 2 Gbit, 16-bit chips with 14 row address bits
(the board routes A[13:0]). The module is K4B2G1646F, as in litex-boards' kosagi_netv2 target.
Clock: 50 MHz system clock (pin J19).
UART: GPIO to RPi (FPGA TX=E14, RX=E13) -> /dev/ttyAMA0.

Build command:
    uv run python designs/ddr-memory/gateware/ddr_soc_netv2.py --toolchain openxc7 --build

The bitstream is written to:
    designs/ddr-memory/build/netv2-<variant>-<flow>/gateware/kosagi_netv2.bit
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from litedram.modules import K4B2G1646F
from litedram.phy import s7ddrphy
from litex.gen import *
from litex.soc.cores.clock import *
from litex.soc.integration.builder import Builder
from litex.soc.integration.soc_core import *
from litex_boards.platforms import kosagi_netv2
from migen import *

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.platform_fixups import constrain_openxc7_clocks

# CRG ----------------------------------------------------------------------------------------------

class _CRG(LiteXModule):
    def __init__(self, platform, sys_clk_freq):
        self.rst          = Signal()
        self.cd_sys       = ClockDomain("sys")
        self.cd_sys4x     = ClockDomain("sys4x")
        self.cd_sys4x_dqs = ClockDomain("sys4x_dqs")
        self.cd_idelay    = ClockDomain("idelay")

        # Clk/Rst.
        clk50 = platform.request("clk50")

        # PLL.
        self.pll = pll = S7PLL(speedgrade=-1)
        self.comb += pll.reset.eq(self.rst)
        pll.register_clkin(clk50, 50e6)
        pll.create_clkout(self.cd_sys,       sys_clk_freq)
        pll.create_clkout(self.cd_sys4x,     4*sys_clk_freq)
        pll.create_clkout(self.cd_sys4x_dqs, 4*sys_clk_freq, phase=90)
        pll.create_clkout(self.cd_idelay,    200e6)
        platform.add_false_path_constraints(self.cd_sys.clk, pll.clkin)
        constrain_openxc7_clocks(platform, {
            self.cd_sys:       sys_clk_freq,
            self.cd_sys4x:     4*sys_clk_freq,
            self.cd_sys4x_dqs: 4*sys_clk_freq,
            self.cd_idelay:    200e6,
        })

        # IdelayCtrl.
        self.idelayctrl = S7IDELAYCTRL(self.cd_idelay)

# BaseSoC ------------------------------------------------------------------------------------------

class BaseSoC(SoCCore):
    def __init__(self, variant="a7-35", toolchain="vivado", sys_clk_freq=50e6, **kwargs):
        platform = kosagi_netv2.Platform(variant=variant, toolchain=toolchain)

        # Fix device name for openxc7/nextpnr-xilinx: remove the dash
        # between part and package (e.g. "xc7a35t-fgg484-2" -> "xc7a35tfgg484-2").
        from designs._shared.platform_fixups import fix_openxc7_device_name, fix_openxc7_reduced_drive_iostandards
        fix_openxc7_device_name(platform)
        if toolchain == "openxc7":
            # Its DDR3 pins are SSTL15_R, which nextpnr-xilinx builds with no input buffer: ask for SSTL15,
            # then give the bank Vivado's VREF (0.75 V) and the outputs SSTL15_R's drive.
            from designs._shared.fasm_io_fixups import add_openxc7_fasm_io_fixups
            fix_openxc7_reduced_drive_iostandards(platform)
            add_openxc7_fasm_io_fixups(platform, vref_mv=750, sstl15_reduced_drive=True)

        # CRG --------------------------------------------------------------------------------------
        self.crg = _CRG(platform, sys_clk_freq)

        # SoCCore ----------------------------------------------------------------------------------
        SoCCore.__init__(self, platform, sys_clk_freq,
            ident = "fpgas-online DDR Test SoC -- NeTV2",
            **kwargs,
        )

        # DDR3 SDRAM -------------------------------------------------------------------------------
        # NeTV2 has 32-bit wide DDR3 (4 byte lanes, 512 MiB total). A module with 15 row bits (MT41K256M16)
        # makes a 1 GiB MAIN_RAM whose top half is the bottom half again: the board has no A14.
        if not self.integrated_main_ram_size:
            self.ddrphy = s7ddrphy.A7DDRPHY(
                platform.request("ddram"),
                memtype      = "DDR3",
                nphases      = 4,
                sys_clk_freq = sys_clk_freq,
            )
            self.add_sdram("sdram",
                phy           = self.ddrphy,
                module        = K4B2G1646F(sys_clk_freq, "1:4"),
                l2_cache_size = kwargs.get("l2_size", 8192),
            )

# Build --------------------------------------------------------------------------------------------

def main():
    from litex.build.parser import LiteXArgumentParser
    parser = LiteXArgumentParser(platform=kosagi_netv2.Platform, description="DDR Memory Test SoC for NeTV2")
    parser.add_target_argument("--variant", default="a7-100",
        choices=["a7-35", "a7-100"],
        help="NeTV2 FPGA variant: a7-35 (developer) or a7-100 (production)")
    parser.add_target_argument("--sys-clk-freq",  default=50e6, type=float, help="System clock frequency.")
    args = parser.parse_args()

    soc = BaseSoC(
        variant      = args.variant,
        toolchain    = args.toolchain,
        sys_clk_freq = int(args.sys_clk_freq),
        **parser.soc_argdict,
    )

    from designs._shared.build_helpers import board_dir, default_build_dir, flow_suffix
    from designs._shared.platform_fixups import ensure_chipdb_symlink
    from designs._shared.yosys_workarounds import apply_nodram_workaround, patch_yosys_template

    ensure_chipdb_symlink(soc.platform)
    patch_yosys_template(soc)
    apply_nodram_workaround(soc)

    board_name = board_dir("netv2", args.variant) + flow_suffix(
        parser._toolchain, parser.toolchain_argdict.get("synth_mode"))
    builder_kwargs = parser.builder_argdict
    builder_kwargs["output_dir"] = default_build_dir(__file__, board_name)
    builder = Builder(soc, **builder_kwargs)
    if args.build:
        builder.build(**parser.toolchain_argdict)


if __name__ == "__main__":
    main()
