# PCIe Enumeration Test

LiteX SoC with a PCIe Gen2 x1 endpoint using the open-source
[pcie_7x](gateware/pcie_7x/) core. Tests PCIe link training, bus
enumeration, and BAR allocation on the host.

## Boards

| Script | Board | FPGA | Variant |
|--------|-------|------|---------|
| `gateware/pcie_soc_netv2.py` | Kosagi NeTV2 | XC7A35T | `--variant a7-35` |
| `gateware/pcie_soc_netv2.py` | Kosagi NeTV2 | XC7A100T | `--variant a7-100` |
| `gateware/pcie_soc_acorn.py` | SQRL Acorn CLE-215+ | XC7A200T | `--variant cle-215+` |
| `gateware/pcie_soc_acorn.py` | SQRL Acorn CLE-215 (NiteFury) | XC7A200T | `--variant cle-215` |
| `gateware/pcie_soc_acorn.py` | SQRL Acorn CLE-101 (LiteFury) | XC7A100T | `--variant cle-101` |

## Building

CI builds these in the `regymm/openxc7` image, with the two workarounds below, by running
`build_in_container.sh`. This runs the same script in the same image, from the repository's top directory, for the
Acorn CLE-215+ (give another board and variant from the table above):

```sh
docker run --rm -v "$PWD":/w -w /w regymm/openxc7@sha256:35c910739e3a4b40850b85de31ebc8954985a66e982009f09123b70dbb0e75da \
  bash designs/pcie-enumeration/build_in_container.sh acorn cle-215+
```

`make build-pcie-enumeration PCIE_BOARD=acorn PCIE_VARIANT=cle-215+` runs the same command. The script works as
root inside the container: it installs the cross compiler and uv there, writes `.venv/` and `build/` into the
checkout, owned by root, and patches files of the image's toolchain (which `--rm` throws away). Run it in a clone
kept for it, cloned with `--recurse-submodules` (the pcie_7x core is a submodule), not in the checkout you build
other designs in: its `deps` stage runs `scripts/uv_sync_retry.sh --extra build` in the checkout, as root, on
the `.venv/` there. The bitstream is in
`designs/pcie-enumeration/build/<board>-<variant>-yosys-nextpnr/gateware/` (`cle-215p` for `cle-215+`).

Each variant is placed with the nextpnr seed in its script's `NEXTPNR_SEEDS` table (1 for all of them). An openXC7
build whose placement hits issue #98 stops with a message naming the tile fasm2frames could not find and the
table entry to change: choose another seed there, in the same pull request, and name the tile and #98 in the
comment beside it. No build changes a seed by itself.

## Testing

Load this test into SRAM only, never into flash on Acorn boards. No file of ours states this rule for this test;
what we hold is that a JTAG load into SRAM is lost on power cycle, and that the golden bitstream at flash address
0x0 cannot be replaced without PCIe, except by a JTAG flash write proven only on a CLE-101
([docs/hardware/acorn-pcie-programming.md](../../docs/hardware/acorn-pcie-programming.md)).

After programming the FPGA (SRAM only, never flash on Acorn boards):

```sh
echo 1 > /sys/bus/pci/rescan
uv run python designs/pcie-enumeration/host/test_pcie_enumeration.py --board acorn --flow yosys-nextpnr
```

The test checks for the PCIe device the bitstream's core gives, link speed 2.5 GT/s or 5 GT/s, width x1,
and BAR0 allocation. The device is `10ee:7011` from the open-source pcie_7x core (the yosys-nextpnr and yosys-vivado flows; CI builds the NeTV2's on yosys-nextpnr), `10ee:7021` from Xilinx's IP (a vivado-vivado build). Name the flow that built the loaded
bitstream with `--flow`, or give `--bitstream` with its build directory, or `--device-id`; with none of
them the test stops rather than guess.

## openXC7 Toolchain Workarounds

`build_in_container.sh` (its `prepare` stage) applies two workarounds for bugs in the `regymm/openxc7`
Docker image: the first to every board, the second to the NeTV2 only (the Acorn builds keep the image's chipdb):

1. **FASM IBUFDS_GTE2 tile names** (all boards): nextpnr emits bare
   `IBUFDS_GTE2_Y0.feature` FASM lines, but fasm2frames needs the
   GTP_COMMON tile prefix. Fixed by `_shared/fasm2frames_wrapper.py`.

2. **GTP bracket-form port names** (NeTV2 only): nextpnr uses `RXDATA[0]`
   but the chipdb only has `RXDATA0`. Fixed by patching site type JSONs
   with `_shared/patch_gtp_sitetype.py` and regenerating the chipdb.

## Directory Structure

```
pcie-enumeration/
  gateware/
    pcie_soc_acorn.py     Acorn SoC (CLE-215+/215/101)
    pcie_soc_netv2.py     NeTV2 SoC (A7-35T/100T)
    pcie_7x/              Open-source PCIe 7-series core (git submodule)
  host/
    test_pcie_enumeration.py    Host-side PCIe device verification
```
