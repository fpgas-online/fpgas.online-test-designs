# PMOD Loopback Test

## Purpose

Verify PMOD connector connectivity between the Raspberry Pi and the FPGA board. The FPGA performs a pure combinational bitwise inversion (`output = ~input`), and the RPi verifies it by driving patterns on one set of pins and reading the inverted result on another set.

No CPU, no UART, no firmware required on the FPGA.

## Target Boards

| Board | Interface | Pin Width | Status |
|-------|-----------|-----------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | PMOD A (input) / PMOD B (output) | 6 pin pairs in the host test (of the design's 8 lanes; see below) | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | Serial pins E13 (input) / E14 (output) | 1-bit | Active |
| [Fomu EVT](../hardware/fomu-evt.md) | Half-PMOD A (input) / Half-PMOD B (output) | 4-bit | Cannot pass on the EVT ([fpgas.online-test-designs issue 202: the Fomu EVT's PMOD pins reach no pin of the Pi's header](https://github.com/fpgas-online/fpgas.online-test-designs/issues/202)) |
| [TT FPGA Demo Board](../hardware/tt-fpga.md) | ui_in (input) / uo_out (output) | 8-bit | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | Serial pins K2 (output) / J2 (input) | 1-bit | Active |

## Prerequisites

- Raspberry Pi with appropriate GPIO wiring to the FPGA board
- FPGA programmed with the matching `gpio_loopback` bitstream
- `libgpiod2` installed on the RPi (`apt install libgpiod2 python3-libgpiod`)
- No UART connection needed

## How It Works

### Architecture

```
RPi GPIO (drive pins) ──→ FPGA input pins ──→ [~] ──→ FPGA output pins ──→ RPi GPIO (read pins)
```

The design is pure combinational logic: the FPGA connects output pins to the bitwise inversion of the input pins. There is no clock, no CPU, no firmware.

### Step 1: FPGA Gateware

The FPGA is loaded with a minimal bitstream containing only:

```
output_pins = ~input_pins
```

- **Arty A7**: 8-bit inversion from PMOD A to PMOD B
- **NeTV2**: 1-bit inversion from serial RX pin (E13) to serial TX pin (E14)
- **Fomu EVT**: 4-bit inversion from half-PMOD A to half-PMOD B

No clock domain, CRG, CPU, or bus infrastructure is needed.

### Step 2: RPi Drives and Reads

1. The RPi configures its "drive" GPIO pins as outputs and "read" GPIO pins as inputs.
2. For each test pattern:
   a. RPi writes the pattern to the drive pins (connected to FPGA inputs).
   b. RPi reads the read pins (connected to FPGA outputs) at once; while they differ from what is expected, it reads
      again every 1 ms, for up to about 50 ms. (Before the first pattern it waits up to 100 ms for the lines to settle.)
   c. Verifies: `read_value == ~pattern` (masked to pin width).
3. Reports pass/fail per pattern.

### Test Patterns

The widths are those of the host test's `BOARD_CONFIGS`, and the patterns those `generate_test_patterns()` makes
for them:

| Pattern Type | 6-bit (Arty) | 8-bit (TT FPGA) | 1-bit (NeTV2, Fomu) |
|-------------|--------------|-----------------|---------------------|
| All zeros | 0x00 | 0x00 | 0 |
| All ones | 0x3F | 0xFF | 1 |
| Walking 1 | 0x01..0x20 | 0x01..0x80 | (same as all-ones) |
| Walking 0 | 0x3E..0x1F | 0xFE..0x7F | (same as all-zeros) |
| Alternating | 0x2A, 0x15 | 0xAA, 0x55 | N/A |

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| Inversion check | All patterns: `read == ~sent` | Any mismatch |
| Walking patterns | Each pin in the board's config driven alone, by walking 1 and walking 0 | No separate failure: a mismatch fails the inversion check. A lane not in the config is not tested, and the run still passes |

## FPGA Design Requirements

| Component | Details |
|-----------|---------|
| Logic | Pure combinational: `output = ~input` |
| Clock | None required |
| CPU | None |
| Firmware | None |
| Toolchain (Arty) | openXC7 (yosys + nextpnr-xilinx) |
| Toolchain (NeTV2) | openXC7 (yosys + nextpnr-xilinx) |
| Toolchain (Fomu) | icestorm (yosys + nextpnr-ice40) |

## Host-Side Test Script

The test harness runs on the Raspberry Pi and requires:

| Dependency | Purpose |
|------------|---------|
| `gpiod` | Drive and read GPIO pins via libgpiod |
| Python 3 | Script runtime |

No `pyserial` or UART communication is needed.

### Usage

```bash
# Build gateware
make gateware-arty
make gateware-netv2
make gateware-fomu

# Program FPGA
make program-arty

# Run test
uv run python host/test_pmod_loopback.py --board arty
uv run python host/test_pmod_loopback.py --board netv2
uv run python host/test_pmod_loopback.py --board fomu
```

## Pin Mapping Reference

### Arty A7

**Cable wiring**: RPi PMOD HAT JA -> Arty PMOD A (JA), RPi PMOD HAT JB -> Arty PMOD B (JB).

The FPGA gateware maps all 8 bits (`pmodb[N] = ~pmoda[N]`). The host test drives the 6 pairs its config lists as
confirmed in March 2026 (`BOARD_CONFIGS["arty"]` in `designs/pmod-loopback/host/test_pmod_loopback.py`, with the
HAT ports in its comment). Four of them follow from the design and the cabling above; two cannot:

| Bit | Drive (RPi out) | HAT Port | Read (RPi in) | HAT Port | Explained by the cabling |
|-----|-----------------|----------|---------------|----------|--------------------------|
| 0 | GPIO 19 | JA7 | GPIO 26 | JB7 | Yes |
| 1 | GPIO 12 | JC8 | GPIO 9 | JA3 | No: GPIO12 is on HAT JC, which the design does not use |
| 2 | GPIO 20 | JA9 | GPIO 3 | JB9 | Yes |
| 3 | GPIO 21 | JA8 | GPIO 13 | JB8 | Yes |
| 4 | GPIO 11 | JA4 | GPIO 10 | JA2 | No: the HAT joins JA and JB pins 2-4, and these are different bits |
| 5 | GPIO 8 | JA1 | GPIO 7 | JB1 | Yes |

Why the two unexplained pairs read as they did is not known: the record does not say how the Artys were cabled then
([fpgas.online-test-designs issue 20: which of the Arty's PMOD loopback lanes are verified, and the swapped cable](https://github.com/fpgas-online/fpgas.online-test-designs/issues/20),
its comment of 12 Dec 2026; the config's disagreement with its own comment is in
[fpgas.online-test-designs issue 265: docs/hardware and the pmod scripts: seven places where the repository disagrees with itself](https://github.com/fpgas-online/fpgas.online-test-designs/issues/265)).

### NeTV2

| RPi GPIO | FPGA Pin | Direction |
|----------|----------|-----------|
| GPIO 14 (TX) | E13 (serial RX) | RPi drives -> FPGA input |
| GPIO 15 (RX) | E14 (serial TX) | FPGA output -> RPi reads |

### Fomu EVT

| Connector | FPGA Pins | Direction |
|-----------|-----------|-----------|
| pmoda_n | 28, 27, 26, 23 | Input (RPi drives) |
| pmodb_n | 48, 47, 46, 45 | Output (RPi reads) |

On the Fomu EVT, which sits on the Pi's header, these tests cannot pass as they are: their designs use `pmoda_n` and `pmodb_n` (iCE40 pins 23, 26-28 and 45-48), which reach no header pin, and their Pi side is the PMOD HAT's. The iCE40 user pins that reach the Pi are the six `dbg` pins (GPIO 2, 3, 4, 18, 22, 7), the UART (GPIO 14, 15), and the SPI pins it shares with its flash (GPIO 8-11, 24, 25; usable only once the iCE40 has loaded a design, and not while the Pi reads the flash) ([the EVT's header](../hardware/fomu-pin-mapping.md#the-pis-header); [fpgas.online-test-designs issue 202: the Fomu EVT's PMOD pins reach no pin of the Pi's header](https://github.com/fpgas-online/fpgas.online-test-designs/issues/202)).

### Standard PMOD Pinout (12-pin)

| Pin | Function | Pin | Function |
|-----|----------|-----|----------|
| 1 | IO1 | 7 | IO5 |
| 2 | IO2 | 8 | IO6 |
| 3 | IO3 | 9 | IO7 |
| 4 | IO4 | 10 | IO8 |
| 5 | GND | 11 | GND |
| 6 | VCC | 12 | VCC |

Source: [Digilent PMOD Specification](https://digilent.com/reference/pmod/start)

## References

- [LiteX build system](https://github.com/enjoy-digital/litex) (used for platform definitions and build infrastructure)
- [Migen](https://github.com/m-labs/migen) (HDL used for combinational logic)
- [Digilent PMOD Specification](https://digilent.com/reference/pmod/start)
- [libgpiod (gpiod)](https://git.kernel.org/pub/scm/libs/libgpiod/libgpiod.git/)
