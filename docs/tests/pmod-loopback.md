# PMOD Loopback Test

## Purpose

Verify PMOD connector connectivity between the Raspberry Pi and the FPGA board. The FPGA performs a pure combinational bitwise inversion (`output = ~input`), and the RPi verifies it by driving patterns on one set of pins and reading the inverted result on another set.

No CPU, no UART, no firmware required on the FPGA.

## Target Boards

| Board | Interface | Pin Width | Status |
|-------|-----------|-----------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | PMOD A (input) / PMOD B (output), pins 1 and 7-10 | 5-bit | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | Serial pins E13 (input) / E14 (output) | 1-bit | Active |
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

- **Arty A7**: 5-bit inversion from PMOD A to PMOD B, pins 1 and 7 to 10
- **NeTV2**: 1-bit inversion from serial RX pin (E13) to serial TX pin (E14)

No clock domain, CRG, CPU, or bus infrastructure is needed.

### Step 2: RPi Drives and Reads

1. The RPi configures its "drive" GPIO pins as outputs and "read" GPIO pins as inputs.
2. For each test pattern:
   a. RPi writes the pattern to the drive pins (connected to FPGA inputs).
   b. Short delay for signal propagation (~1 ms).
   c. RPi reads the read pins (connected to FPGA outputs).
   d. Verifies: `read_value == ~pattern` (masked to pin width).
3. Reports pass/fail per pattern.

### Test Patterns

Patterns are adapted to the pin width:

| Pattern Type | 5-bit (Arty) | 1-bit (NeTV2) |
|-------------|--------------|---------------|
| All zeros | 0x00 | 0 |
| All ones | 0x1F | 1 |
| Walking 1 | 0x01..0x10 | (same as all-ones) |
| Walking 0 | 0x1E..0x0F | (same as all-zeros) |
| Alternating | 0x0A, 0x15 | N/A |

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| Inversion check | All patterns: `read == ~sent` | Any mismatch |
| All pins tested | Every pin exercised individually via walking patterns | Any pin untested |

## FPGA Design Requirements

| Component | Details |
|-----------|---------|
| Logic | Pure combinational: `output = ~input` |
| Clock | None required |
| CPU | None |
| Firmware | None |
| Toolchain (Arty) | openXC7 (yosys + nextpnr-xilinx) |
| Toolchain (NeTV2) | openXC7 (yosys + nextpnr-xilinx) |
| Toolchain (TT FPGA) | icestorm (yosys + nextpnr-ice40) |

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

# Program FPGA
make program-arty

# Run test
uv run python host/test_pmod_loopback.py --board arty
uv run python host/test_pmod_loopback.py --board netv2
```

## Pin Mapping Reference

### Arty A7

**Cable wiring**: RPi PMOD HAT JA -> Arty PMOD A (JA), RPi PMOD HAT JB -> Arty PMOD B (JB), each straight through: pin 1 to pin 1. It is the cabling that the [pin-ID scan](../../designs/pmod-pin-id/) checks at boot.

Any other cabling fails this test, though nothing is broken. On 29 September 2026 the Artys at Welland had HAT JA on Arty JC
([#58](https://github.com/fpgas-online/fpgas.online-test-designs/issues/58)). So run the pin-ID scan first: it says where
each connector of the HAT goes.

The design inverts pins 1 and 7 to 10 (`pmodb = ~pmoda`):

| Bit | Pmod pin | Drive (RPi out) | Arty JA | Read (RPi in) | Arty JB |
|-----|----------|-----------------|---------|---------------|---------|
| 0 | 1 | GPIO 8 | G13 | GPIO 7 | E15 |
| 1 | 7 | GPIO 19 | D13 | GPIO 26 | J17 |
| 2 | 8 | GPIO 21 | B18 | GPIO 13 | J18 |
| 3 | 9 | GPIO 20 | A18 | GPIO 3 | K15 |
| 4 | 10 | GPIO 18 | K16 | GPIO 2 | J15 |

Pins 2 to 4 are left out: the HAT joins those of JA to those of JB, so the FPGA would drive the same wire as the Pi.

### NeTV2

| RPi GPIO | FPGA Pin | Direction |
|----------|----------|-----------|
| GPIO 14 (TX) | E13 (serial RX) | RPi drives -> FPGA input |
| GPIO 15 (RX) | E14 (serial TX) | FPGA output -> RPi reads |

### Fomu EVT

The Fomu EVT has no loopback: its Pmod pads reach no pin of the Pi's header. `fpgas-fomu-debug test pmod-pin-id` tests the lines of its header instead ([the EVT's header](../hardware/fomu-pin-mapping.md#the-pis-header)).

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
