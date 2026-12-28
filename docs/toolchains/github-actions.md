# Building FPGA Bitstreams with GitHub Actions

## Overview

FPGA bitstream synthesis is a compute-only process -- no FPGA hardware is needed
during the build step. This makes GitHub Actions runners well suited for
building bitstreams as part of a CI/CD pipeline. The resulting bitstream artifacts
can then be deployed to Raspberry Pi hosts that have physical FPGA boards attached
for hardware-in-the-loop (HIL) testing.

Source: <http://pepijndevos.nl/2026/02/17/hardware-in-the-loop-continuous-integration-for-fpga-tools.html>

## Strategy

The CI pipeline separates two concerns:

1. **Build** (GitHub-hosted runners) -- Install toolchains, synthesize bitstreams,
   upload artifacts.
2. **Test** (outside GitHub Actions) -- Download artifacts, program FPGA boards,
   run hardware tests. No workflow in `.github/workflows/` runs on a self-hosted runner: counted by value, their
   `runs-on:` lines are `runs-on: ubuntu-latest` (69), `runs-on: ubuntu-24.04-arm` (2) and
   `runs-on: ${{ matrix.runner }}` (2, in `acorn-litepcie.yml`, whose matrix gives `ubuntu-24.04-arm` or
   `ubuntu-latest`), all GitHub-hosted. Boards are tested from the Raspberry Pi hosts they are attached to:
   [`fpgas-verify`](../verify.md) runs on each Pi, and `verify_hardware.py` ([verify-hardware.md](../verify-hardware.md))
   loads freshly built bitstreams from a workstation over SSH.

This separation means the build step runs on GitHub-hosted runners, while
hardware testing runs on the Raspberry Pi hosts that have FPGA boards
physically connected.

## Workflow Structure

This repository's build workflows give each board its own job, with no matrix: for example,
`.github/workflows/build-uart-test.yml` has the jobs `build-arty:`, `build-netv2-a7-35:`, `build-fomu:` and
others. No `Build:` workflow uses a matrix. `.github/workflows/reproducible-build.yml`, which builds designs three
times to compare them, does, with `fail-fast: false` (lines 64-65). The excerpts below are quoted exactly from
`.github/workflows/build-uart-test.yml`, whose name is `"Build: UART Test"` (line 2); every build workflow's name begins
with `Build:`.

The triggers and concurrency group (lines 4-32). A new push to a pull request
cancels its stale run (this page gives the reason as the organisation's 20 concurrent jobs, a GitHub plan limit
that no file of ours records); a push to a pull request branch is built once, by `pull_request`, not twice:

```yaml
on:
  push:
    branches: [main]
  # A pull request builds this design only when something it is built from changes: its own directory, the
  # shared gateware, the Python environment, the diagnostic builds in tmp/, or this file. main always builds.
  pull_request:
    paths:
      - "designs/uart/**"
      - "designs/_shared/**"
      # designs/_shared/build_helpers.py checks it exists at import
      - "scripts/fix_yosys_edif_libref.py"
      - "tmp/**"
      - "pyproject.toml"
      - "uv.lock"
      - ".python-version"
      - ".github/workflows/build-uart-test.yml"
      - "scripts/uv_sync_retry.sh"
      - "scripts/apt_install.py"
      - "scripts/install_toolchains.py"
      - "scripts/apt_deb_cache.py"
      - ".github/actions/install-toolchains/**"
  workflow_dispatch:

# A new push to a pull request cancels that pull request's older, now stale, run.
# Anything else (main, workflow_dispatch) is grouped by commit, so it never waits
# behind or cancels another run: every merge builds, exactly as before.
concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.sha }}
  cancel-in-progress: true
```

One job, the Arty A7-35T build (lines 52-87):

```yaml
  build-arty:
    name: "Arty A7-35T"
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@v4

      - name: Install openXC7 toolchain and cross compiler
        timeout-minutes: 45
        uses: ./.github/actions/install-toolchains
        with:
          kinds: openxc7 riscv

      - name: Install uv
        timeout-minutes: 5
        uses: astral-sh/setup-uv@v4

      - name: Install Python dependencies
        timeout-minutes: 15
        run: bash scripts/uv_sync_retry.sh --extra build

      - name: Build Arty UART test bitstream
        run: |
          GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_arty.py \
            --no-ident-version \
            --variant a7-35 \
            --toolchain openxc7 \
            --build

      - name: Upload bitstream
        uses: actions/upload-artifact@v4
        with:
          name: uart-test-arty
          path: |
            designs/uart/build/arty-a7-35-yosys-nextpnr/gateware/*.bit
          if-no-files-found: error
```

The Fomu job (lines 163-195) installs the iCE40 toolchain instead, and uploads a `.bin`, not a `.bit`:

```yaml
  build-fomu:
    name: "Fomu EVT"
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v4

      - name: Install iCE40 toolchain and cross compiler
        timeout-minutes: 30
        uses: ./.github/actions/install-toolchains
        with:
          kinds: ice40 riscv

      - name: Install uv
        timeout-minutes: 5
        uses: astral-sh/setup-uv@v4

      - name: Install Python dependencies
        timeout-minutes: 15
        run: bash scripts/uv_sync_retry.sh --extra build

      - name: Build Fomu UART test bitstream
        run: |
          GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_fomu.py \
            --build

      - name: Upload bitstream
        uses: actions/upload-artifact@v4
        with:
          name: uart-test-fomu
          path: |
            designs/uart/build/fomu-evt-yosys-nextpnr/gateware/*.bin
          if-no-files-found: error
```

## Toolchain Installation in CI

This repository's build workflows install their FPGA toolchains with the local action
`.github/actions/install-toolchains` (input `kinds`: `openxc7`, `ice40`, `riscv`), except the PCIe Enumeration
build, which runs in the pinned `regymm/openxc7` image. The action runs `scripts/install_toolchains.py KIND...`, with
the apt `.deb` files kept in GitHub's Actions cache by `scripts/apt_deb_cache.py` (issue #453): the key is made from
the exact files apt would download, and every restored or downloaded file is checked against the size and sha256 in
the signed apt index before it is used, because apt does not check a cached file's hash. A file that does not match
fails the step. The openXC7 snap is not cached. `make install-toolchains` runs the script with no cache. The options
below are general background.

### openXC7 (Xilinx 7-Series)

Two approaches:

**Option 1: Build from source**

```yaml
- name: Install openXC7
  run: |
    git clone https://github.com/openXC7/toolchain-installer.git
    cd toolchain-installer && make
    echo "/opt/openxc7/bin" >> $GITHUB_PATH
```

Source: <https://github.com/openXC7/toolchain-installer>

**Option 2: Docker container**

```yaml
jobs:
  build:
    runs-on: ubuntu-latest
    container:
      image: ghcr.io/meriac/openxc7-litex:latest
    steps:
      - uses: actions/checkout@v4
      - name: Build
        run: python3 -m litex_boards.targets.digilent_arty --toolchain yosys+nextpnr --build
```

Source: <https://github.com/tiiuae/OpenXC7-LiteX>

The Docker approach avoids lengthy compilation. A `:latest` tag, as above, is unpinned, and this repository does not
count that as reproducible: `.github/workflows/pcie-enumeration-build.yml` (lines 31-32) pins its image by digest,
since "unpinned, `regymm/openxc7` was whatever `:latest` was that day".

### iCE40 (Lattice iCE40)

```yaml
- name: Install iCE40 toolchain
  run: |
    sudo apt-get update
    sudo apt-get install -y yosys nextpnr-ice40 fpga-icestorm
```

For newer tool versions, build from source:
- Yosys: <https://github.com/YosysHQ/yosys>
- nextpnr: <https://github.com/YosysHQ/nextpnr> (build with `-DARCH=ice40`)
- IceStorm: <https://github.com/YosysHQ/icestorm>

### ECP5 (Lattice ECP5)

```yaml
- name: Install ECP5 toolchain
  run: |
    sudo apt-get update
    sudo apt-get install -y yosys nextpnr-ecp5 prjtrellis
```

For newer tool versions, build from source:
- Yosys: <https://github.com/YosysHQ/yosys>
- nextpnr: <https://github.com/YosysHQ/nextpnr> (build with `-DARCH=ecp5`)
- Project Trellis: <https://github.com/YosysHQ/prjtrellis>

## openFPGALoader

[openFPGALoader](https://github.com/trabucayre/openFPGALoader) is a universal
open source FPGA programming utility. It supports boards from Xilinx, Lattice,
Intel, Gowin, and other vendors, making it the recommended tool for deploying
bitstreams to hardware in the test phase of the pipeline.

### Installation

```bash
sudo apt-get install -y openfpgaloader
```

For this repository's boards that package is not always enough: on bookworm it cannot read the device DNA, the TT
FPGA board needs the `tt_fpga` board and a NeTV2 on a Raspberry Pi 5 needs the `rp1pio` cable, which only
fpgas.online's build has. That build is a separate package, `openfpgaloader-fpgasonline`, and the command above
installs Debian's build even with the fpgas.online-fpga-tools repository added. Add the repository as
[installing fpgas-verify](../verify/installing.md) (step 2) says, then install that package:
`sudo apt install openfpgaloader-fpgasonline` (the command installing.md gives).

Or build from source: <https://github.com/trabucayre/openFPGALoader>

### Usage

```bash
# Program to SRAM (volatile)
openFPGALoader -b <board> bitstream.bit

# Program to flash (non-volatile)
openFPGALoader -b <board> -f bitstream.bit
```

Supported board names include `arty_a7_35t`, `ulx3s`, `ice40_generic`,
`butterstick`, and many others. Run `openFPGALoader --list-boards` for the full
list.

## Docker-Based Builds

The [OpenXC7-LiteX](https://github.com/tiiuae/OpenXC7-LiteX) project provides
Docker containers with the openXC7 toolchain and LiteX pre-installed. This is
useful for:

- Reproducible CI builds without compiling the toolchain each run
- Local development in a container. It is not this repository's CI environment: CI's build jobs install the
  openXC7 snap with `scripts/install_toolchains.py`, and the PCIe Enumeration build runs in the `regymm/openxc7`
  image pinned by digest; no workflow uses the OpenXC7-LiteX image. To match CI locally, `make setup` runs CI's own
  install commands (`mk/common.mk`, [designs/README.md](../../designs/README.md)), and
  `make build-pcie-enumeration` builds in the same pinned image (`Makefile`).
- Quick experimentation without installing tools on the host

```bash
docker run -it -v $(pwd):/work ghcr.io/meriac/openxc7-litex:latest
```

For a broader approach to containerized hardware CI, see the
[Baremetal CI Docker](https://github.com/BareMetalTestLab/baremetal-ci-docker)
project, which provides Docker containers for managing self-hosted runners with
hardware access.

## Reference Projects

- **TinyTapeout FPGA HDL Demo** -- A CI pipeline that builds FPGA designs for the
  TinyTapeout FPGA board. Source: <https://github.com/efabless/tt-fpga-hdl-demo>
- **Baremetal CI Docker** -- Docker containers for hardware-in-the-loop CI with
  self-hosted runners. Source: <https://github.com/BareMetalTestLab/baremetal-ci-docker>
- **Pepijn de Vos HIL CI blog post** -- Describes the architecture of
  hardware-in-the-loop continuous integration for FPGA tools.
  Source: <http://pepijndevos.nl/2026/02/17/hardware-in-the-loop-continuous-integration-for-fpga-tools.html>
- **Ferrous Systems HIL Testing** -- General guide to hardware-in-the-loop testing
  with GitHub Actions self-hosted runners.
  Source: <https://ferrous-systems.com/blog/gha-hil-tests/>

## References

- openXC7: <https://github.com/openXC7>
- openXC7 Toolchain Installer: <https://github.com/openXC7/toolchain-installer>
- OpenXC7-LiteX Docker: <https://github.com/tiiuae/OpenXC7-LiteX>
- Yosys: <https://github.com/YosysHQ/yosys>
- nextpnr: <https://github.com/YosysHQ/nextpnr>
- Project X-Ray: <https://github.com/chipsalliance/prjxray>
- Project IceStorm: <https://github.com/YosysHQ/icestorm>
- Project Trellis: <https://github.com/YosysHQ/prjtrellis>
- openFPGALoader: <https://github.com/trabucayre/openFPGALoader>
