# Test Specifications

Automated boot-time hardware verification tests for the [fpgas.online](https://fpgas.online) platform.

## Purpose

Every FPGA board connected to the fpgas.online infrastructure must be verified as functional before it is made available to users. These tests run automatically during Raspberry Pi boot, programming the attached FPGA with a test design and exercising hardware interfaces to produce a clear pass/fail result.

## Architecture

```
┌─────────────────────┐     ┌──────────────────────┐
│   GitHub Actions     │     │   Raspberry Pi Host   │
│                     │     │                      │
│  LiteX + openXC7/   │────▶│  Pre-built bitstream  │
│  Yosys+nextpnr      │     │  loaded at boot       │
│  build bitstreams    │     │                      │
└─────────────────────┘     │  Test harness script  │
                            │  drives verification  │
                            │         │             │
                            └─────────┼─────────────┘
                                      │
                              ┌───────┴───────┐
                              │  FPGA Board   │
                              │               │
                              │  Test design  │
                              │  responds to  │
                              │  host queries │
                              └───────────────┘
```

**Flow:**

1. GitHub Actions builds bitstreams using open source toolchains (no vendor tools required).
2. Pre-built bitstreams are deployed to Raspberry Pi hosts.
3. On boot, the RPi programs the attached FPGA with the test bitstream.
4. The RPi runs the test harness script, which drives stimulus and reads responses.
5. Test results (pass/fail per test) are collected and reported.

Source: [Project README](../../README.md)

## Test Result Reporting

The UART, DDR, SPI flash and Ethernet designs answer over UART at 115200 baud (the LiteX default). The host-side test harness script:

1. Opens the serial port connected to the FPGA (device path depends on board — see individual test specs).
2. Gets the design's `litex> ` prompt and checks its identity: the right test design, for this board.
3. Asks the design to make its test now, and judges the reply. What the design printed as it started is not used: it may be gone, or old.
4. Ends with `RESULT_JSON {...}`, and on a failure with one line before it that says why.

For tests that do not use UART as the primary interface (e.g., PCIe enumeration), the host script directly inspects the host OS state (e.g., `lspci` output).

## Test Matrix

| Test | Arty A7 | NeTV2 | Fomu EVT | TT FPGA | Acorn / LiteFury |
|------|---------|-------|----------|---------|------------------|
| [PMOD Loopback](pmod-loopback.md) | Yes | Yes | No¹ | Yes | Yes |
| [UART](uart.md) | Yes | Yes | Yes | Yes | Yes |
| [Ethernet](ethernet.md) | Yes | Yes | — | — | — |
| [PCIe Enumeration](pcie-enumeration.md) | — | Yes | — | — | Yes |
| [DDR Memory](ddr-memory.md) | Yes | Yes | — | — | Yes |
| [SPI Flash ID](spi-flash-id.md) | Yes | Yes | Yes | — | Yes |
| [SPRAM](../verify/tt-fpga.md#the-spram-test) | — | — | — | Yes | — |

¹ A design is built, but the Fomu EVT's PMOD pins reach no pin of the Pi's header it sits on ([#202](https://github.com/fpgas-online/fpgas.online-test-designs/issues/202)).

Source: [Project README Test Matrix](../../README.md#test-matrix)

## Test Descriptions

### PMOD Loopback

Verifies PMOD/GPIO pin connectivity between the RPi and the FPGA board using pure combinational gateware (`output = ~input`). The RPi drives known bit patterns on one set of GPIO pins and reads the inverted result on another set. No UART, no CPU, no firmware needed. Supports Arty A7 (8-bit), NeTV2 (1-bit), TT FPGA (8-bit), and Acorn (1-bit serial loopback). A Fomu EVT (4-bit) design is built, but its pins reach no pin of the Pi's header ([#202](https://github.com/fpgas-online/fpgas.online-test-designs/issues/202)).

See: [pmod-loopback.md](pmod-loopback.md)

### UART

Verifies bidirectional UART serial communication between the FPGA and host. The host gets the design's prompt, checks that it is the UART test design for this board, then types every printable character and expects each one back.

See: [uart.md](uart.md)

### Ethernet

Verifies Ethernet connectivity with ARP and ping from the host to the design, over a cable between the two. The ARP reply must come from the design's own MAC address. Applicable to boards with Ethernet PHYs (Arty A7, NeTV2).

See: [ethernet.md](ethernet.md)

### PCIe Enumeration

Verifies that the FPGA's PCIe endpoint is detected and enumerated by the host. Checks vendor/device ID, link training, and BAR allocation. Applicable to NeTV2 (PCIe Gen2 x1 on RPi5) and Acorn/LiteFury (PCIe Gen2 x4 via mPCIe HAT on RPi5/CM4/CM5).

See: [pcie-enumeration.md](pcie-enumeration.md)

### DDR Memory

Verifies DDR3/SDRAM memory initialization, calibration, and data integrity using LiteX BIOS built-in memory tests (walking 1s, walking 0s, address bus, random data). Applicable to all boards with external DRAM.

See: [ddr-memory.md](ddr-memory.md)

### SPI Flash ID

Verifies the FPGA can communicate with its SPI configuration flash by reading the JEDEC manufacturer/device ID twice. An ID that no flash has fails, and so do two readings that differ. On the Fomu EVT the ID must be the one its flash is known to have. Applicable to all boards with SPI flash.

See: [spi-flash-id.md](spi-flash-id.md)

### SPRAM

Verifies the iCE40UP5K's 128 KB of SPRAM on the TT FPGA breakout, which has no flash and no DRAM: firmware that
keeps every value in registers writes and reads back every word twice (a pattern holding each word's address,
then its inverse) and checks each byte lane's write mask.

See: [The `spram` test](../verify/tt-fpga.md#the-spram-test)

## References

- [LiteX SoC builder](https://github.com/enjoy-digital/litex) — Framework used for all test designs
- [Hardware Reference](../hardware/) — Board specs, pin mappings, host connections
- [Toolchain Guides](../toolchains/) — Building bitstreams with open source tools
