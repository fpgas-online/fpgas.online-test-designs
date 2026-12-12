# SPI Flash ID Test

## Purpose

Verify that the FPGA can communicate with its SPI configuration flash memory by reading the JEDEC manufacturer and device ID. This is the most universal test — it applies to every board that has SPI flash, and validates a fundamental interface required for persistent bitstream storage.

## Target Boards

| Board | SPI Flash | Expected JEDEC ID | Status |
|-------|-----------|-------------------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | differs between board revisions | not fixed | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | Macronix | `c22017` (not required) | Active |
| [Fomu EVT](../hardware/fomu-evt.md) | Winbond W25Q128JV | `ef7018` (required) | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | Spansion S25FL256S | 0x010219 | Active |
| [LiteFury](../hardware/acorn.md) | Spansion S25FL256S | 0x010219 | Active |

**Note:** The test requires a known ID only on the Fomu EVT. On the other boards any ID that a flash can have passes. `--expected-jedec` requires one by hand.

## Prerequisites

- FPGA programmed with SPI flash test bitstream (LiteX SoC with SPI flash access)
- UART connection for reading test results

## How It Works

### Step 1: FPGA Design with SPI Flash Access

The design's firmware drives the flash's SPI pins itself, one bit at a time.

### Step 2: JEDEC ID Read

1. The firmware sends the JEDEC ID read command (`0x9F`) to the SPI flash.
2. The flash responds with 3 bytes:

| Byte | Field | Description |
|------|-------|-------------|
| 1 | Manufacturer ID | Identifies the flash vendor (e.g., `0x20` = Micron, `0x01` = Spansion/Cypress, `0xEF` = Winbond) |
| 2 | Device Type | Memory type code |
| 3 | Capacity | Encoded capacity (e.g., `0x18` = 2^24 = 16 MB) |

3. The firmware prints the JEDEC ID over UART, once as it starts and again each time it gets a newline. The host script asks for two fresh readings, which must agree.

### Step 3: Comparison

The host script compares its two readings with each other. On the Fomu EVT, or with `--expected-jedec`, it also compares them with the expected ID.

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| Design | The SPI flash test design for this board answers | Another design, or nothing |
| SPI communication | The manufacturer byte is one a flash can have | It is `0x00` or `0xFF` (no device, or the bus is stuck) |
| Two readings | The same | They differ |
| Expected ID (Fomu EVT, or `--expected-jedec`) | The ID read is the expected one | Any other |

### Common Failure Modes

| Symptom | Likely Cause |
|---------|-------------|
| Returns `0xFFFFFF` | SPI bus not connected, flash not powered, or wrong CS pin |
| Returns `0x000000` | SPI MISO line stuck low, or flash in reset |
| Not the expected ID | Another flash chip is fitted, or the path to it is unreliable |

## JEDEC ID Reference

### Common SPI Flash Manufacturer IDs

| Manufacturer ID | Vendor |
|----------------|--------|
| `0x01` | Spansion / Cypress / Infineon |
| `0x20` | Micron / Numonyx / ST |
| `0xC2` | Macronix (MXIC) |
| `0xEF` | Winbond |
| `0x1F` | Adesto / Atmel |
| `0xBF` | SST / Microchip |

### Capacity Encoding

| Capacity Byte | Flash Size |
|--------------|------------|
| `0x14` | 1 MB (8 Mbit) |
| `0x15` | 2 MB (16 Mbit) |
| `0x16` | 4 MB (32 Mbit) |
| `0x17` | 8 MB (64 Mbit) |
| `0x18` | 16 MB (128 Mbit) |
| `0x19` | 32 MB (256 Mbit) |

Source: [JEDEC JEP106 manufacturer ID standard](https://www.jedec.org/standards-documents/docs/jep-106ab)

### IDs Read From Each Board

| Board | Vendor | JEDEC ID | Notes |
|-------|----------------|-------------------|-------|
| Arty A7 | differs between board revisions | — | The marking on the flash chip names it |
| NeTV2 | Macronix | `c22017` | Read on the five NeTV2s at welland, 3 October 2026 |
| Fomu EVT | Winbond (W25Q128JV) | `ef7018` | Read over the Pi's header and by the test design. The test requires it |

## LiteX SPI Flash Details

### LiteSPI Architecture

```
┌──────────────┐
│   LiteX CPU  │
│   (BIOS)     │
│      │       │
│   Wishbone   │
│      │       │
│  ┌───┴─────┐ │
│  │ LiteSPI │ │
│  │         │ │
│  │ ┌─────┐ │ │
│  │ │ PHY │ │ │
│  │ └──┬──┘ │ │
│  └────┼────┘ │
└───────┼──────┘
        │ SPI bus
   ┌────┴────┐
   │  Flash  │
   │  Chip   │
   └─────────┘
```

### SPI Bus Signals

| Signal | Direction | Description |
|--------|-----------|-------------|
| SCK | FPGA -> Flash | Serial clock |
| CS# | FPGA -> Flash | Chip select (active low) |
| MOSI (DI) | FPGA -> Flash | Master Out, Slave In (data to flash) |
| MISO (DO) | Flash -> FPGA | Master In, Slave Out (data from flash) |
| WP# | FPGA -> Flash | Write protect (active low, optional) |
| HOLD# | FPGA -> Flash | Hold (pauses communication, optional) |

For Quad SPI (QSPI) flash, MOSI and MISO are replaced by 4 bidirectional data lines (IO0-IO3).

### JEDEC ID Read Command

| Phase | Data | Direction |
|-------|------|-----------|
| Command | `0x9F` | FPGA -> Flash |
| Response byte 1 | Manufacturer ID | Flash -> FPGA |
| Response byte 2 | Device type | Flash -> FPGA |
| Response byte 3 | Capacity | Flash -> FPGA |

### CSR Register Access

In LiteX, SPI flash can be accessed via CSR registers:

| Register | Function |
|----------|----------|
| `spiflash_bitbang` | Bit-bang SPI signals (SCK, CS#, MOSI, MISO) |
| `spiflash_mmap` | Memory-mapped flash access (for XIP) |

Source: [LiteSPI library](https://github.com/litex-hub/litespi)

## Host-Side Test Script

[`test_spiflash.py`](../../designs/spi-flash-id/host/test_spiflash.py). How to run it and what it prints: [the SPI flash design's README](../../designs/spi-flash-id/README.md).

## References

- [LiteSPI library](https://github.com/litex-hub/litespi) — SPI flash controller for LiteX
- [LiteX SoC builder](https://github.com/enjoy-digital/litex)
- [JEDEC JEP106 manufacturer ID standard](https://www.jedec.org/standards-documents/docs/jep-106ab)
- [SPI flash command set (JEDEC JESD216)](https://www.jedec.org/standards-documents/docs/jesd216b)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
