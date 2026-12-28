# fpgas-online Test Designs

Automated hardware verification designs for the [fpgas.online](https://fpgas.online) platform.

## Purpose

This repository contains LiteX-based FPGA test designs that run automatically during Raspberry Pi boot to verify that FPGA boards connected to the fpgas.online infrastructure are functioning correctly. Each test produces a clear pass/fail result over UART or other interfaces, enabling fully automated hardware health checks.

## Installing the Packages

Every green commit on `main` publishes the board check, `fpgas-verify`, and its test bitstreams as Debian
packages at <https://apt.fpgas.online>. On a Pi with, say, an Arty:

```bash
sudo install -d -m0755 /etc/apt/keyrings
sudo curl -fsSL --remove-on-error -o /etc/apt/keyrings/apt.gpg https://apt.fpgas.online/apt.gpg
echo "deb [signed-by=/etc/apt/keyrings/apt.gpg] https://apt.fpgas.online/$(. /etc/os-release; echo $VERSION_CODENAME)/ ./" \
  | sudo tee /etc/apt/sources.list.d/apt.list
ls -l /etc/apt/keyrings/apt.gpg         # about 1.2 kB; if it is missing, run the curl line again
sudo apt update
sudo apt install fpgas-online-arty     # or -acorn, -netv2, -fomu, -tt-fpga; -all-boards for any of them
sudo fpgas-verify                      # check the board now; it also runs at every boot
```

**[docs/verify.md](docs/verify.md)**: installing, running and reading `fpgas-verify`.
[docs/verify/fleet.md](docs/verify/fleet.md): how fpgas.online uses it.
[docs/verify/current-results.md](docs/verify/current-results.md): the current results on the Welland Pis.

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
1. GitHub Actions builds bitstreams using open source toolchains (no vendor tools required)
2. Pre-built bitstreams are deployed to Raspberry Pi hosts
3. On boot, the RPi loads each of the attached FPGA's test designs and runs its host test; on an Acorn it instead checks the running image and the flash over PCIe, reading only
4. Test results are collected and reported

## Supported Boards

| Board | FPGA | Toolchain | Connection to Host | Status |
|-------|------|-----------|--------------------|--------|
| [Digilent Arty A7](docs/hardware/arty-a7.md) | Xilinx XC7A35T | openXC7 | USB JTAG+UART, PMOD HAT, Ethernet | Active |
| [Kosagi NeTV2](docs/hardware/netv2.md) | Xilinx XC7A35T | openXC7 | GPIO JTAG+UART, PCIe, Ethernet | Active |
| [Sqrl Acorn CLE-215+](docs/hardware/acorn.md) | Xilinx XC7A200T | openXC7 (test designs); Vivado (the boot check's images, from the release pinned in [release.toml](packaging/acorn-pcie/release.toml)) | GPIO JTAG+UART, PCIe | Active |
| [LiteFury](docs/hardware/acorn.md) | Xilinx XC7A100T | openXC7 (test designs); Vivado (the boot check's images, from the release pinned in [release.toml](packaging/acorn-pcie/release.toml)) | GPIO JTAG+UART, PCIe | Active |
| [Fomu EVT](docs/hardware/fomu-evt.md) | Lattice iCE40UP5K | Yosys + nextpnr-ice40 | USB, GPIO header | Active |
| [TT FPGA Demo Board](docs/hardware/tt-fpga.md) | Lattice iCE40UP5K | Yosys + nextpnr-ice40 | USB (via RP2350), PMOD HAT | Active |
| [Radiona ULX3S](docs/hardware/ulx3s.md) | Lattice ECP5 | Yosys + nextpnr-ecp5 | USB | Planned |
| [GSG ButterStick](docs/hardware/butterstick.md) | Lattice ECP5 | Yosys + nextpnr-ecp5 | USB, Ethernet | Planned |

## Test Matrix

| Test | Arty A7 | NeTV2 | Fomu EVT | TT FPGA | Acorn / LiteFury | ULX3S | ButterStick |
|------|---------|-------|----------|---------|------------------|-------|-------------|
| [GPIO Loopback](docs/tests/pmod-loopback.md) | Yes | Yes | No¹ | Yes | Yes | — | — |
| [PMOD Pin ID](designs/pmod-pin-id/README.md) | Yes | Yes | No¹ | Yes | Yes | — | — |
| [UART](docs/tests/uart.md) | Yes | Yes | Yes | Yes | Yes | — | — |
| [Ethernet](docs/tests/ethernet.md) | Yes | Yes | — | — | — | — | — |
| [PCIe Enumeration](docs/tests/pcie-enumeration.md) | — | Yes | — | — | Yes | — | — |
| [DDR Memory](docs/tests/ddr-memory.md) | Yes | Yes | — | — | Yes | — | — |
| [SPI Flash ID](docs/tests/spi-flash-id.md) | Yes | Yes | Yes | — | Yes | — | — |
| [SPRAM](docs/verify/tt-fpga.md#the-spram-test) | — | — | — | Yes | — | — | — |

¹ A design is built, but the Fomu EVT's PMOD pins reach no pin of the Pi's header it sits on, so the test cannot pass there ([fpgas.online-test-designs issue 202: the Fomu EVT's PMOD pins reach no pin of the Pi's header](https://github.com/fpgas-online/fpgas.online-test-designs/issues/202)).

"Yes" means a design is built for the board. Not every host test takes every board: `designs/pmod-loopback/host/test_pmod_loopback.py` has no Acorn, `designs/pmod-pin-id/host/identify_pmod_pins.py` has no NeTV2 or Fomu, and `designs/uart/host/test_uart.py` has no Acorn, whose UART the Acorn check tests over its P2 cable (`p2-uart`).

See [docs/tests/](docs/tests/) for detailed test specifications.

## Documentation

- **[fpgas-verify](docs/verify.md)** — The boot-time board check: installing and using it
  - [How fpgas.online uses it](docs/verify/fleet.md)
  - [Current results](docs/verify/current-results.md) — on the Welland Pis
- **[Hardware Reference](docs/hardware/)** — Board specs, pin mappings, host connections
  - [Welland Site](docs/hardware/site-welland.md) — Private test lab (Arty, NeTV2, Fomu, TT ASIC + TT FPGA on [tinytapeout.fpgas.online](https://tinytapeout.fpgas.online), Acorn CLE-215+ on Pi 5)
  - [PS1 Site](docs/hardware/site-ps1.md) — Public fpgas.online service (Arty A7 boards)
  - [PMOD Interface Spec](docs/hardware/pmod.md) — Standard PMOD types and connector pinouts
  - [RPi PMOD HAT](docs/hardware/rpi-hat-pmod.md) — Raspberry Pi PMOD HAT adapter pin mapping
  - [TinyTapeout PMOD Standards](docs/hardware/pmod-tt.md) — TT-specific PMOD layouts and peripherals
- **[Test Specifications](docs/tests/)** — What each test verifies and how
- **[Toolchain Guides](docs/toolchains/)** — Building bitstreams with open source tools
  - [openXC7](docs/toolchains/openxc7.md) — For Xilinx 7-Series (Arty, NeTV2)
  - [Yosys + nextpnr-ice40](docs/toolchains/yosys-nextpnr-ice40.md) — For iCE40 (Fomu, TT FPGA)
  - [Yosys + nextpnr-ecp5](docs/toolchains/yosys-nextpnr-ecp5.md) — For ECP5 (ULX3S, ButterStick)
  - [GitHub Actions CI](docs/toolchains/github-actions.md) — Automated bitstream builds
- **[Resources](docs/resources.md)** — Links to repos, datasheets, examples

## Toolchains

All designs use fully open source FPGA toolchains:

- **Xilinx 7-Series** (Arty A7, NeTV2): [openXC7](https://github.com/openXC7) — Yosys + nextpnr-xilinx + Project X-Ray
- **Lattice iCE40** (Fomu, TT FPGA): Yosys + nextpnr-ice40 + Project IceStorm
- **Lattice ECP5** (ULX3S, ButterStick): Yosys + nextpnr-ecp5 + Project Trellis

## License

Apache 2.0
