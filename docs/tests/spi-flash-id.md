# SPI Flash ID Test

## Purpose

Verify that the FPGA can communicate with its SPI configuration flash memory by reading the JEDEC manufacturer and device ID. It validates a fundamental interface required for persistent bitstream storage. The host script,
`designs/spi-flash-id/host/test_spiflash.py`, takes `--board arty`, `netv2` or `fomu`. The Acorn has an SPI flash
SoC script too (`gateware/spiflash_soc_acorn.py`), but its boot check's `flash` test is a different one: "both
flash slots are read whole and match the release's images" (`verify/src/fpgas_online_verify/boards/acorn/suite.py`).

## Target Boards

| Board | SPI Flash | Expected JEDEC ID | Status |
|-------|-----------|-------------------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | Micron/Spansion (board-specific) | To be verified | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | TBD | To be verified | Active |
| [Fomu EVT](../hardware/fomu-evt.md) | Winbond W25Q128JV | `ef7018` | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | Spansion S25FL256S | 0x010219 | Active |
| [LiteFury](../hardware/acorn.md) | Spansion S25FL256S | 0x010219 | Active |

**Note:** Exact JEDEC IDs need to be verified against the specific flash chip populated on each physical board, as different board revisions may use different flash vendors.

The host script compares an ID only for the Fomu EVT (`EXPECTED_JEDEC_IDS` in `test_spiflash.py`; the EVT's flash
is in `verify/src/fpgas_online_verify/boards/fomu.py`, `FLASH_JEDEC`). For the Arty and the NeTV2 it holds none,
so it checks only the firmware's own verdict (below), unless `--expected-jedec` gives one. The Acorn's ID is in
[acorn.md](../hardware/acorn.md); `test_spiflash.py` has no Acorn entry.

## Prerequisites

- FPGA programmed with SPI flash test bitstream (LiteX SoC with SPI flash access)
- UART connection for reading test results
- Knowledge of the expected JEDEC ID for the board revision under test

## How It Works

### Step 1: FPGA Design with SPI Flash Access

The FPGA is loaded with a LiteX SoC that includes SPI flash access via:

- **LiteSPI:** Full-featured SPI flash controller with PHY, or
- **Direct CSR access:** Simple SPI master with bit-banged or hardware-assisted transfers

Source: [LiteSPI library](https://github.com/litex-hub/litespi)

### Step 2: JEDEC ID Read

1. The firmware sends the JEDEC ID read command (`0x9F`) to the SPI flash.
2. The flash responds with 3 bytes:

| Byte | Field | Description |
|------|-------|-------------|
| 1 | Manufacturer ID | Identifies the flash vendor (e.g., `0x20` = Micron, `0x01` = Spansion/Cypress, `0xEF` = Winbond) |
| 2 | Device Type | Memory type code |
| 3 | Capacity | Encoded capacity (e.g., `0x18` = 2^24 bytes = 16 MiB) |

3. The firmware prints the JEDEC ID over UART.

### Step 3: The Firmware's Verdict, then the Comparison

The firmware is the one the SoC scripts install (`designs/_shared/ice40_firmware.py`, `install_spiflash_firmware`).
It prints `JEDEC_ID: 0xMM 0xTT 0xCC`, then `SPI_FLASH_TEST: PASS`, or `FAIL` when the ID is all zeros or all
`0xFF`, then `Test Complete`, once, as it starts. It takes no command.

The host script only reads: it never writes to the port. It reads for up to 30 s (`--timeout`), until
`Test Complete`, and passes if the firmware said `PASS` and, where it holds an expected ID, the ID matches it.

## Pass/Fail Criteria

These are the checks `test_spiflash.py` makes (its default mode, for the custom firmware):

| Criterion | Pass | Fail |
|-----------|------|------|
| JEDEC ID line | `JEDEC_ID: 0x.. 0x.. 0x..` appears within the timeout | Not found |
| SPI communication | The firmware prints `SPI_FLASH_TEST: PASS` (the ID is not all zeros or all `0xFF`) | It prints `FAIL`, or no verdict |
| Whole JEDEC ID | Matches the expected ID, where the script holds one (Fomu EVT) or `--expected-jedec` gives one | Any of the three bytes differs |

There is no separate manufacturer or capacity check: the comparison is of all three bytes. The script prints
`RESULT: PASS` and exits 0, or the whole output, `RESULT: FAIL`, and exits 1. A malformed `--expected-jedec` exits 2.

With `--bios` it reads a standard LiteX BIOS boot instead, and passes if any line mentions an SPI flash before the
`litex>` prompt. Our designs run the custom firmware, not the BIOS.

### Common Failure Modes

| Symptom | Likely Cause |
|---------|-------------|
| Returns `0xFFFFFF` | SPI bus not connected, flash not powered, or wrong CS pin |
| Returns `0x000000` | SPI MISO line stuck low, or flash in reset (the firmware prints only `SPI_FLASH_TEST: FAIL`, for all zeros as for all `0xFF`) |
| Wrong manufacturer ID | Different flash chip than expected (check board revision) |
| Correct manufacturer, wrong capacity | Board revision with different flash size |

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
| `0x14` | 1 MiB (8 Mbit) |
| `0x15` | 2 MiB (16 Mbit) |
| `0x16` | 4 MiB (32 Mbit) |
| `0x17` | 8 MiB (64 Mbit) |
| `0x18` | 16 MiB (128 Mbit) |
| `0x19` | 32 MiB (256 Mbit) |

Source: [JEDEC JEP106 manufacturer ID standard](https://www.jedec.org/standards-documents/docs/jep-106ab)

### Expected IDs Per Board (To Be Verified)

These values must be confirmed against the actual flash chips on each board:

| Board | Expected Vendor | Expected JEDEC ID | Notes |
|-------|----------------|-------------------|-------|
| Arty A7 | Micron or Spansion | TBD — varies by board revision | Check silkscreen on flash chip |
| NeTV2 | TBD | TBD | To be determined |
| Fomu EVT | Winbond | `ef7018` (W25Q128JV) | The script compares it (`test_spiflash.py`) |
| ULX3S | TBD | TBD | To be determined |
| ButterStick | TBD | TBD | To be determined |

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

Our Arty, NeTV2 and Acorn SPI flash test SoCs use `designs/_shared/s7_spi_flash.py` and name its CSR group
`spiflash` (`designs/spi-flash-id/gateware/common.py`, `spiflash_soc_acorn.py`). It has two registers:

| Register | Function |
|----------|----------|
| `spiflash_bitbang` | Bit-bang SPI outputs: MOSI (bit 0), SCK (bit 1), CS# (bit 2) |
| `spiflash_miso` | The MISO line, read back |

They have no memory-mapped (`mmap`) register. The Fomu's SoC uses `designs/_shared/ice40_spi_flash.py` instead.

Source: `designs/_shared/s7_spi_flash.py` and `designs/_shared/ice40_spi_flash.py` (neither uses LiteSPI).

## Host-Side Test Script

The host script is `designs/spi-flash-id/host/test_spiflash.py`. It opens the serial port at 115200 baud
(`--baud`), sends nothing, and reads the firmware's lines as Step 3 says. Because the firmware prints its ID once,
as it starts, the port must be open before the design is loaded, unless the UART keeps what arrives while it is
closed (the Arty's FTDI does). The NeTV2's and the Fomu's boot checks open it first
(`verify/src/fpgas_online_verify/listen.py`).

How it is run:

```
python3 test_spiflash.py --port <serial port> --board arty
python3 test_spiflash.py --port <serial port> --board netv2 --timeout 180
python3 test_spiflash.py --port <serial port> --board fomu --timeout 120
```

These are the boot checks' own commands (`verify/src/fpgas_online_verify/boards/arty.py`, `netv2.py`, `fomu.py`):
the longer timeouts cover the design's load, which the check starts after the port is open. The test
`test_the_netv2_ddr_and_spi_flash_tests_listen_before_their_designs_are_loaded` in `tests/test_verify_boards.py`
runs the NeTV2 command. To compare an ID the script does not hold, add `--expected-jedec`, six hex digits (for
example `--expected-jedec 20BA18`, the script's own help text, for a Micron 128 Mbit part); no test runs that option.

## References

- [LiteSPI library](https://github.com/litex-hub/litespi) — SPI flash controller for LiteX
- [LiteX SoC builder](https://github.com/enjoy-digital/litex)
- [JEDEC JEP106 manufacturer ID standard](https://www.jedec.org/standards-documents/docs/jep-106ab)
- [SPI flash command set (JEDEC JESD216)](https://www.jedec.org/standards-documents/docs/jesd216b)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
