# Test Designs

FPGA test designs for automated hardware verification on the
[fpgas.online](https://fpgas.online) platform. Each design targets specific
hardware features and produces pass/fail results suitable for CI.

## Designs

| Design | Type | Tests | Boards |
|--------|------|-------|--------|
| [uart](uart/) | SoC | UART TX/RX echo: via the LiteX BIOS on the Arty A7, NeTV2 and Acorn; via minimal custom firmware (`designs/_shared/ice40_firmware.py`) on the Fomu and TT FPGA | Arty A7, NeTV2, Acorn, Fomu, TT FPGA |
| [ddr-memory](ddr-memory/) | SoC | DDR3 calibration and memtest | Arty A7, NeTV2, Acorn |
| [spi-flash-id](spi-flash-id/) | SoC | SPI Flash JEDEC ID readback | Arty A7, NeTV2, Acorn, Fomu |
| [ethernet-test](ethernet-test/) | SoC | Ethernet MAC/PHY link and ping | Arty A7 (MII), NeTV2 (RMII) |
| [pcie-enumeration](pcie-enumeration/) | SoC | PCIe link training and enumeration | NeTV2, Acorn (CLE-215+/215/101) |
| [pmod-loopback](pmod-loopback/) | Gateware | GPIO loopback (directly wired pins) | Arty A7, NeTV2, TT FPGA, Acorn, Fomu (the host test takes all but the Acorn; the Fomu cannot pass, issue 202) |
| [pmod-pin-id](pmod-pin-id/) | Gateware | UART TX pin identification | Arty A7, NeTV2, Fomu, TT FPGA, Acorn (the host script takes the Arty A7, TT FPGA and Acorn only) |
| [tt-display](tt-display/) | Gateware | Not a test: the moving display pattern the boot check leaves running | TT FPGA |
| [spram](spram/) | SoC | SPRAM address and data test: the TT FPGA's memory test, `spram` in the boot check | TT FPGA |
| [acorn-pcie](acorn-pcie/) | SoC | Not a test: the fpgas.online Acorn SoC, "one image carrying everything a host needs to test and update the card" (`gateware/acorn_pcie_soc.py`); `host/selftest.py` exercises its DRAM BIST and every P2 pin | Acorn (CLE-215+/215/101) |

## Shared Modules

| Directory | Purpose |
|-----------|---------|
| [_shared/](_shared/) | Reusable build helpers, platform fixups, and toolchain workarounds |
| [_host/](_host/) | Host-side test utilities for TT FPGA Demo Board |

## Design Types

**SoC designs** use a VexRiscv CPU with LiteX and require a cross compiler
(`gcc-riscv64-unknown-elf`) plus meson. They produce bitstreams that boot
firmware over UART or run embedded tests.

**Pure gateware designs** have no CPU. They use `platform.build()` directly
and only need the FPGA toolchain (openXC7 or Yosys+nextpnr-ice40).

## Building

All designs are built with `uv`. For the Xilinx boards (openXC7), run this from the repository's top directory: it
sets up the tools as CI does, then runs the build CI runs for the Arty A7-35T (`.github/workflows/build-uart-test.yml`,
job "Arty A7-35T"):

```sh
make setup
GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_arty.py \
  --no-ident-version \
  --variant a7-35 \
  --toolchain openxc7 \
  --build
```

- **Checked on GitHub's ubuntu-latest image; on no other system.** The `Documented path` workflow runs these
  commands as written there, and fails unless they make the bitstream CI ships: the same configuration data as job
  "Arty A7-35T" made for the same commit (or, on a pull request that build skipped, main's newest). No workflow runs
  them on another Ubuntu release, on Debian or on any other system (`documented-path.yml`: "No other system is
  tested").
- **`make setup`** runs CI's own install commands (`mk/common.mk`):
  - `scripts/uv_sync_retry.sh --extra build`, CI's `uv sync --extra build`, into `.venv/`;
  - `scripts/install_toolchains.py openxc7 ice40 riscv`, the script CI's build jobs run (all but the PCIe
    Enumeration build, which uses a container image). It installs, with
    sudo, the apt packages `yosys`, `nextpnr-ice40`, `fpga-icestorm`, `gcc-riscv64-unknown-elf` and
    `picolibc-riscv64-unknown-elf`, then the openXC7 snap, version 0.8.2, and its aliases `nextpnr-xilinx`,
    `fasm2frames`, `xc7frames2bit` and `bbasm`. It needs snapd.

- **`CHIPDB` defaults to `chipdb/` at the repository's top; set `CHIPDB` to use another directory.** It names the
  directory of nextpnr-xilinx's chip databases. LiteX needs it: without it, LiteX stops before place and route
  with "Error: please specify the directory, where you store your nextpnr-xilinx chipdb files in the environment
  variable CHIPDB (directory may be empty)". So `designs/_shared/platform_fixups.py`, which every openXC7 script
  imports, sets it to that absolute path (and creates the directory) when it is unset or empty; no CI workflow sets
  `CHIPDB`, so CI's builds get this default too, all but pcie-enumeration's, whose container build sets it to
  `/chipdb` (`designs/pcie-enumeration/build_in_container.sh`). The directory may start empty: the first build for
  each FPGA part writes that part's database there, with the snap's `bbaexport.py` and `bbasm`, and later builds
  reuse it. `chipdb/` is in `.gitignore`: the
  databases are large and belong to no commit. A `CHIPDB` you set yourself is used as it is: give an absolute path
  (LiteX reads it from inside the build directory) to a directory that exists.
- **`GIT_CEILING_DIRECTORIES="$PWD"`** keeps this repository's commit out of the BIOS, so builds of different
  commits that change nothing in a design make the same design (see the comment at the top of the workflow).
- **`--no-ident-version`** keeps the build's date and time out of the SoC identifier. With them in it, every build
  makes a different netlist, so nextpnr places and routes the design anew each time and its timing can change
  between builds of the same code (issue #471).

The other openXC7 builds in CI take the same form, `designs/<design>/gateware/<script>.py --toolchain openxc7
--build`, with one exception: pcie-enumeration is built in the `regymm/openxc7` container with more
settings and two workarounds, which [pcie-enumeration/README.md](pcie-enumeration/README.md) describes. The iCE40
boards (Fomu, TT FPGA) are built as CI's Fomu job builds them, with no `--toolchain` and no
`CHIPDB`: `GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_fomu.py --build`.

Bitstreams are written to `designs/<design>/build/<board>-<variant>-<flow>/gateware/`, for example
`designs/uart/build/arty-a7-35-yosys-nextpnr/gateware/digilent_arty.bit`. The flow is `yosys-nextpnr` (openXC7
and iCE40), `yosys-vivado` or `vivado-vivado`: see [docs/toolchains/vivado.md](../docs/toolchains/vivado.md).

## Supported Boards

| Board | FPGA | Package | Toolchain |
|-------|------|---------|-----------|
| Digilent Arty A7 | XC7A35T | CSG324 | openXC7 |
| Kosagi NeTV2 | XC7A35T / XC7A100T | FGG484 | openXC7 |
| SQRL Acorn CLE-215+ | XC7A200T | FBG484 | openXC7 |
| SQRL Acorn CLE-215 (NiteFury) | XC7A200T | FBG484 | openXC7 |
| SQRL Acorn CLE-101 (LiteFury) | XC7A100T | FGG484 | openXC7 |
| Fomu EVT | iCE40UP5K | UWG30 | Yosys+nextpnr-ice40 |
| TT FPGA Demo Board | iCE40UP5K | SG48 | Yosys+nextpnr-ice40 |
