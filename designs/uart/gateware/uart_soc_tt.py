#!/usr/bin/env python3
"""
LiteX SoC target for UART test on TinyTapeout FPGA Demo Board (iCE40UP5K).

Builds a minimal SoC with CPU + BIOS + UART.  The TT FPGA board's
RP2040 acts as a USB-to-UART bridge:
  UART RX = ui_in[3] (pin 21), TX = uo_out[4] (pin 45).

Memory layout:
  - Boot ROM: iCE40 EBR (block RAM), initialized via bitstream with BIOS.
  - SRAM + main RAM: 128 KB UP5K SPRAM (64 KB + 64 KB).

SPRAM cannot be initialized via bitstream, so a small block-RAM ROM is
required for the CPU to boot.  The iCE40UP5K has 30 EBR blocks (15 KB
total); we use ~12 KB for ROM, leaving the rest for peripheral FIFOs.

Clock: 50 MHz from RP2040 → 12 MHz system clock via PLL.

Build command (from repo root):
    uv run python designs/uart/gateware/uart_soc_tt.py --build

The bitstream is written to:
    designs/uart/build/tt-fpga-yosys-nextpnr/gateware/tt_fpga_platform.bin
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from litex.soc.integration.builder import Builder
from litex.soc.integration.soc import SoCRegion
from litex.soc.integration.soc_core import SoCCore
from migen import *

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer
from designs._shared.build_helpers import board_dir, default_build_dir, flow_suffix
from designs._shared.tt_fpga_crg import TtFpgaCRG
from designs._shared.tt_fpga_platform import Platform
from designs._shared.up5k_spram import Up5kSPRAM, check_aligned

kB = 1024


# BaseSoC -----------------------------------------------------------------------------------------

class BaseSoC(SoCCore):
    def __init__(self, sys_clk_freq=int(12e6), **kwargs):
        platform = Platform()

        # CRG ----------------------------------------------------------------------------------
        self.crg = TtFpgaCRG(platform, sys_clk_freq)

        # SoCCore ------------------------------------------------------------------------------
        # Use serial pins (UART via RP2040 USB bridge).
        kwargs["uart_name"] = "serial"
        # BIOS lives in EBR-based ROM (initialized via bitstream).
        # SPRAM is used for SRAM/main_ram only (cannot be initialized).
        kwargs["integrated_rom_size"]  = 1*kB   # ice40_firmware.py's firmware fits
        kwargs["integrated_sram_size"] = 0
        # Use VexRiscv "minimal" variant: smallest footprint for iCE40.
        kwargs.setdefault("cpu_variant", "minimal")
        SoCCore.__init__(self, platform, sys_clk_freq, **kwargs)

        # 128 KB SPRAM (64 KB SRAM + 64 KB main RAM) ------------------------------------------
        # Ours, not LiteX's Up5kSPRAM: LiteX's chooses its bank with one address bit too many, and at this SoC's
        # address (0x00020000) it chose none: nothing was written and every word read 0 (#343, on the board).
        self.spram = Up5kSPRAM(size=128*kB)
        self.bus.add_slave("psram", self.spram.bus, SoCRegion(size=128*kB))
        check_aligned(self.bus.regions["psram"].origin, 128*kB)
        self.bus.add_region("sram", SoCRegion(
            origin = self.bus.regions["psram"].origin + 0*kB,
            size   = 64*kB,
            linker = True)
        )
        if not self.integrated_main_ram_size:
            self.bus.add_region("main_ram", SoCRegion(
                origin = self.bus.regions["psram"].origin + 64*kB,
                size   = 64*kB,
                linker = True)
            )


# Build --------------------------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="UART Test SoC for TT FPGA")
    parser.add_argument("--build", action="store_true", help="Build bitstream.")
    args = parser.parse_args()

    ident = "fpgas-online UART Test SoC -- TT FPGA"

    soc = BaseSoC(
        sys_clk_freq           = int(12e6),
        ident                  = ident,
        uart_baudrate          = 115200,
        integrated_main_ram_size = 0,  # Provided by SPRAM above.
    )

    output_dir = default_build_dir(
        __file__, board_dir("tt", "fpga") + flow_suffix("icestorm"))
    # Skip BIOS compilation — LiteX BIOS (~24 KB) does not fit in iCE40 EBR (15 KB).
    # Instead, install minimal custom firmware (< 200 bytes) after SoC finalization.
    builder = Builder(soc, output_dir=output_dir, compile_software=False)

    from designs._shared.ice40_firmware import install_uart_firmware
    install_uart_firmware(soc, ident)

    builder.build(run=args.build)


if __name__ == "__main__":
    main()
