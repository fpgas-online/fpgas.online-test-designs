# DDR Memory Test

## Purpose

Verify that DDR3 or SDRAM memory connected to the FPGA is functional and reliable. This test exercises the memory controller, PHY calibration, and data integrity using LiteX BIOS built-in memory tests.

## Target Boards

| Board | Memory Type | Size | Data Width | Status |
|-------|------------|------|------------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | DDR3 | 256 MiB | 16-bit | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | DDR3 | 512 MiB | 32-bit | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | DDR3 | 1 GiB | 16-bit | Active |
| [LiteFury](../hardware/acorn.md) | DDR3 | 512 MiB | 16-bit | Active |

## Prerequisites

- The FPGA runs the DDR test design ([designs/ddr-memory](../../designs/ddr-memory/README.md))
- The board's UART reaches the host

## How It Works

The design's LiteX BIOS calibrates the DRAM and tests it once as it starts. The host script does not use that output, which may be gone, or old, when the port is opened. It finds the BIOS prompt and asks again:

1. **`ident`:** the design answering is the DDR test design for this board.
2. **`mem_list`:** the design was built for as much DRAM as the board has. The BIOS does not detect the size; the design declares it.
3. **`sdram_init`:** the DRAM is initialised and calibrated again (read leveling), and the BIOS tests the first 2 MiB and measures its speed.
4. **`sdram_test`:** a memory test over 1/32 of the DRAM.
5. **Address test:** a different word goes to the base and to each address bit. The caches are flushed and the words read back.

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| Calibration | Every byte lane of the board has a read window | A lane has none, or the number of lanes is not the board's |
| Memory size | The design's DRAM is the board's size | Any other size |
| Memory tests | `Memtest OK`, over the size the command should cover | `Memtest KO`, with the bus, address and data error counts, or too little tested |
| Address test | Every word reads back | An address holds another address's word, or a wrong one |

The BIOS's memory tests cover a small range at the bottom of the DRAM. Only the size check and the address test reach the rest. They do not find a fault that needs several address bits set at once.

## LiteX DRAM Details

### LiteDRAM Library

LiteDRAM handles all aspects of DRAM interfacing:

| Component | Function |
|-----------|----------|
| PHY | Technology-specific I/O interface (Xilinx 7-Series, ECP5, iCE40, etc.) |
| Controller | Manages DRAM protocol (activate, read, write, precharge, refresh) |
| Calibration | Read/write leveling, DQS centering |
| Crossbar | Arbitrates multiple master access to DRAM |
| Bandwidth | Reports DRAM bandwidth via CSR registers |

Source: [LiteDRAM library](https://github.com/enjoy-digital/litedram)

### Build Configuration

| Flag | Purpose |
|------|---------|
| `--with-sdram` | Enable SDRAM controller (default for boards with DRAM) |
| `--sdram-module` | Specify DRAM chip model (e.g., `MT41K128M16`) |
| `--sdram-rate` | Data rate: `1:1`, `1:2`, or `1:4` |
| `--sdram-size` | Use less memory than the module has |

### BIOS Memtest Output Format

A memory test that passes ends with `Memtest OK`. One that fails gives its error counts first:

```
  bus errors:  256/256
  addr errors: 0/8192
  data errors: 524288/524288
Memtest KO
```

## Board-Specific Details

### Arty A7 — DDR3 (256 MB, 16-bit)

| Parameter | Value |
|-----------|-------|
| DRAM chip | Micron MT41K128M16JT-125 (or equivalent) |
| Capacity | 256 MB (2 Gbit) |
| Data width | 16-bit |
| Clock frequency | 100 MHz (DDR3-800) with Vivado; 75 MHz (DDR3 at 600 MT/s) with openXC7 |
| LiteX target | `digilent_arty` |

Source: [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)

### NeTV2 — DDR3 (512 MB, 32-bit)

| Parameter | Value |
|-----------|-------|
| Capacity | 512 MB |
| Data width | 32-bit (2x 16-bit chips) |
| Clock frequency | 50 MHz (DDR3 at 400 MT/s) |
| IO standard | SSTL15_R (Vivado); SSTL15 plus a FASM drive fix with openXC7, see [designs/ddr-memory/README.md](../../designs/ddr-memory/README.md) |
| LiteX target | `kosagi_netv2` |

Source: [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)

### ULX3S — SDR SDRAM (32 MB, 16-bit)

| Parameter | Value |
|-----------|-------|
| DRAM type | SDR SDRAM (not DDR) |
| Capacity | 32 MB |
| Data width | 16-bit |
| LiteX target | `radiona_ulx3s` |

Note: SDR SDRAM is simpler than DDR3 — no read/write leveling required.

Source: [ULX3S documentation](https://github.com/emard/ulx3s)

## Host-Side Test Script

[`test_ddr.py`](../../designs/ddr-memory/host/test_ddr.py). How to run it and what it prints: [DDR3 Memory Test: testing](../../designs/ddr-memory/README.md#testing).

## References

- [LiteDRAM library](https://github.com/enjoy-digital/litedram) — DRAM controller, PHY, and calibration
- [LiteX BIOS memtest source](https://github.com/enjoy-digital/litex/blob/master/litex/soc/software/bios/cmds/cmd_mem.c)
- [LiteX SoC builder](https://github.com/enjoy-digital/litex)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
- [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)
- [ULX3S documentation](https://github.com/emard/ulx3s)
- [Micron DDR3 SDRAM datasheet](https://www.micron.com/products/dram/ddr3-sdram)
