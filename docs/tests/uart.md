# UART Test

## Purpose

Verify bidirectional UART serial communication between the FPGA and the host. This is a fundamental test that validates the serial link used by most other tests for status reporting, and confirms basic SoC functionality.

## Target Boards

| Board | UART Interface | Serial Device Path | Status |
|-------|---------------|-------------------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | USB-UART via FTDI FT2232HQ | `/dev/ttyUSBx` | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | GPIO UART via RPi GPIO14 (TX) / GPIO15 (RX) | `/dev/ttyAMA0` or `/dev/serial0` | Active |
| [Fomu EVT](../hardware/fomu-evt.md) | GPIO UART via RPi GPIO14 (TX) / GPIO15 (RX) | `/dev/serial0` | Active |
| [TT FPGA Demo Board](../hardware/tt-fpga.md) | USB via RP2350 bridge | `/dev/ttyACM0` | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | GPIO UART via RPi GPIO14 (TX) / GPIO15 (RX) | `/dev/ttyAMA0` | Active |
| [LiteFury](../hardware/acorn.md) | GPIO UART via RPi GPIO14 (TX) / GPIO15 (RX) | `/dev/ttyAMA0` | Active |

**Note on TT FPGA:** The RP2350 sits between the iCE40 FPGA and the USB host. The RP2350 firmware bridges UART data between the FPGA and USB CDC serial (`/dev/ttyACM0`).

## Prerequisites

- FPGA programmed with UART test bitstream (LiteX BIOS or custom firmware)
- Serial connection established between host and FPGA
- For Arty A7: USB cable connected (FTDI provides both JTAG and UART)
- For NeTV2: RPi GPIO14/GPIO15 connected to FPGA UART pins

## How It Works

The steps are those of `designs/uart/host/test_uart.py`.

### Step 1: FPGA Boot and Identification

1. The FPGA runs the LiteX BIOS; on the Fomu and the TT FPGA it runs a small firmware of its own instead
   (`uart_soc_fomu.py`, `uart_soc_tt.py`), and `verify_hardware.py` skips this step there.
2. The SoC's identifier names the board (`ident="fpgas-online UART Test SoC -- Arty A7"`, for example). In the published
   bitstreams it carries no build date: their CI builds pass `--no-ident-version` where the SoC script takes it from
   LiteX's arguments (`tests/test_reproducible_builds.py`). A local `make` build does not pass it.
3. The host reads the boot output until the `litex>` prompt. It needs the BIOS banner (`LiteX`) and the board's name
   (`Arty A7`, `NeTV2`, `Fomu EVT` or `TT FPGA`). When the name was not in the boot output, it sends `ident` and
   looks for it in the answer.
4. With `--skip-banner` this step is left out; `verify_hardware.py` gives it for the NeTV2, Fomu, TT and Acorn.

### Step 2: Echo Test

1. The host sends the printable bytes `0x20` to `0x7E` (95 bytes), one at a time, and reads each echo. The LiteX BIOS
   console echoes every printable character it receives.
2. Control characters (`0x00` to `0x1F`, `0x7F`) are left out: the BIOS acts on many of them instead of echoing them.
3. Every 50 bytes the host sends Ctrl-C to clear the BIOS's command line, which holds about 64 characters.

### Step 3: Result

Both steps (one, with `--skip-banner`) must pass; the script then prints `RESULT: PASS`.

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| BIOS banner and board name | `LiteX` and the board's name read before the `litex>` prompt, or in the answer to `ident` | Either not read: the boot output is read for up to 30 s, the answer to `ident` for up to 5 s |
| Echo test | All 95 printable bytes echoed correctly | Any byte missing or different |

## Default Baud Rate

**115200 baud, 8N1** (8 data bits, no parity, 1 stop bit)

This is the LiteX default baud rate for all supported boards.

## LiteX UART Details

LiteX implements UART with a PHY and FIFO:

| Component | Description |
|-----------|-------------|
| UART PHY | Handles serialization/deserialization with configurable baud rate |
| TX FIFO | Buffers outgoing data (default depth: 16) |
| RX FIFO | Buffers incoming data (default depth: 16) |
| Baud rate generation | Phase accumulator: `tuning_word = int((baudrate / clk_freq) * 2**32)` |

The phase accumulator approach avoids the need for exact clock division, allowing accurate baud rate generation from any system clock frequency.

Source: [LiteX UART core](https://github.com/enjoy-digital/litex/blob/master/litex/soc/cores/uart.py)

## Host-Side Tools

### Option 1: `litex_term`

LiteX provides a built-in serial terminal tool:

```
litex_term /dev/ttyUSBx --speed 115200
```

`litex_term` supports:
- Serial console interaction
- File upload via SFL (Serial Flash Loader) protocol
- Automatic port detection

Source: [litex_term](https://github.com/enjoy-digital/litex/blob/master/litex/tools/litex_term.py)

### Option 2: Python pyserial

Our own echo test, `designs/uart/host/test_uart.py`, uses pyserial. It sends one printable byte at a time and reads
its echo, with Ctrl-C every 50 bytes, as in Step 2. Sending all 256 byte values in one write does not work on the
BIOS console: it acts on the control characters, and its command line overflows (the BIOS then answers with BEL).

Source: [pyserial documentation](https://pyserial.readthedocs.io/)

## Serial Device Paths

| Board | Device Path | Interface Chip | Notes |
|-------|-------------|---------------|-------|
| Arty A7 | `/dev/ttyUSBx` (typically `/dev/ttyUSB1`) | FTDI FT2232HQ | Channel 0 = JTAG, Channel 1 = UART |
| NeTV2 | `/dev/ttyAMA0` or `/dev/serial0` | Direct GPIO connection | RPi GPIO14 (TX), GPIO15 (RX); no level shifting needed (both 3.3V) |
| TT FPGA | `/dev/ttyACM0` | RP2350 (USB CDC ACM) | The RP2350's MicroPython bridges USB to the FPGA's UART pins |

### Arty A7 FTDI Details

The Arty A7 uses an FTDI FT2232HQ dual-channel USB-to-serial converter:

- **Channel A (ttyUSB0):** JTAG interface for FPGA programming
- **Channel B (ttyUSB1):** UART interface for serial communication

The actual device index (`ttyUSBx`) depends on other USB-serial devices connected to the host. `verify_hardware.py` names `/dev/ttyUSB1` for the Arty; we hold no udev rule or serial-number match for the Arty. Where the index differs on your host, use `udevadm` rules or serial number matching, and give the device with `--port`.

Source: [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)

### NeTV2 GPIO UART Details

On the NeTV2, the FPGA UART connects directly to the Raspberry Pi's GPIO header:

- **RPi GPIO14 (pin 8):** TX (RPi transmits to FPGA)
- **RPi GPIO15 (pin 10):** RX (RPi receives from FPGA)

The RPi's built-in UART (`/dev/ttyAMA0`) must be freed from Bluetooth use. On RPi3, add `dtoverlay=disable-bt` to `config.txt` (our pages give no path for that file: it is in the Pi's boot partition). On RPi5, every site Pi has `dtoverlay=uart0-pi5`, which gives the RP1's UART0 as `/dev/ttyAMA0` ([netv2-pin-mapping.md](../hardware/netv2-pin-mapping.md#serial-device-by-host)).

Source: [Raspberry Pi UART documentation](https://www.raspberrypi.com/documentation/computers/configuration.html#configuring-uarts)

## References

- [LiteX UART core](https://github.com/enjoy-digital/litex/blob/master/litex/soc/cores/uart.py)
- [litex_term serial terminal](https://github.com/enjoy-digital/litex/blob/master/litex/tools/litex_term.py)
- [pyserial](https://pyserial.readthedocs.io/)
- [FTDI FT2232HQ datasheet](https://ftdichip.com/products/ft2232hq/)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
- [RPi UART configuration](https://www.raspberrypi.com/documentation/computers/configuration.html#configuring-uarts)
