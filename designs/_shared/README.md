# Shared Modules

Reusable Python modules imported by the design gateware scripts. These
provide common SoC configuration, platform fixups, and toolchain workarounds.

## Build Infrastructure

| Module | Purpose |
|--------|---------|
| `build_helpers.py` | Common SoC kwargs, build directory calculation, and `build_soc()` helper |
| `platform_fixups.py` | Fix openXC7 device name format (remove dash between part and package) and chipdb symlinks |
| `yosys_workarounds.py` | Patch Yosys template to strip `$scopeinfo` cells that nextpnr-xilinx cannot place |
| `migen_compat.py` | Monkey-patch migen's bytecode tracer for Python 3.11+ compatibility |
| `fasm_io_fixups.py` | Rewrite an openXC7 FASM so its SSTL IO banks get the VREF and drive that Vivado gives them |
| `pin_check.py` | Check that every port of a Vivado build ended up on the package pin its constraint asked for |
| `vivado_timing.py` | Read whether a Vivado build met timing, from the report LiteX has Vivado write after routing |

## iCE40 Support

| Module | Purpose |
|--------|---------|
| `ice40_firmware.py` | Minimal RV32I firmware generator for iCE40UP5K (bypasses LiteX BIOS for memory-constrained targets) |
| `ice40_spi_flash.py` | Minimal SPI Flash bitbang peripheral for iCE40 |
| `fomu_crg.py` | Clock/Reset generator for Fomu EVT (48 MHz oscillator to 12 MHz system clock) |
| `tt_fpga_crg.py` | Clock/Reset generator for TT FPGA Demo Board |
| `tt_fpga_platform.py` | Platform definition for TT FPGA Demo Board |
| `up5k_spram.py` | The iCE40UP5K's 128 KB of SPRAM as one 32-bit Wishbone slave, with the bank chosen by the address within it |

## Series 7 Support

| Module | Purpose |
|--------|---------|
| `s7_spi_flash.py` | Bitbang SPI Flash peripheral for Xilinx 7-series, with the SPI clock through STARTUPE2 (the CSR layout of `ice40_spi_flash.py`) |
| `dna_reader.py` | 7-series device DNA, read slowly and sampled mid-bit, with a manual mode for the host |
| `s7pcie_clocking.py` | Feed litepcie S7PCIEPHY's PIPE clock mux straight from its MMCM, and constrain it |
| `acorn_p2.py` | The Acorn's P2 header as the fleet wires it, and the serial/GPIO switch on its two serial pins |
| `uart_break.py` | UART break detector: one pulse when RX has been held low for `break_s` seconds |
| `uartbone_break.py` | UARTBone for a link that starts slow: long command timeout, dynamic baud rate, and a break that resets it all |

## openXC7 GTP Workarounds

These scripts fix bugs in the `regymm/openxc7` Docker image that prevent
PCIe bitstream generation. See the [PCIe enumeration design](../pcie-enumeration/)
for details.

| Module | Purpose |
|--------|---------|
| `patch_fasm_gtp.py` | Rewrite FASM to prepend GTP_COMMON tile names to bare IBUFDS_GTE2 references |
| `patch_gtp_sitetype.py` | Add bracket-form port aliases to GTP site type JSONs for chipdb generation |
| `fasm2frames_wrapper.py` | Drop-in fasm2frames replacement that patches FASM before forwarding to the real tool |
