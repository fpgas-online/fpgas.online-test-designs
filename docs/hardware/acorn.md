\[[top](./README.md)\] \[[wiring](../wiring/acorn/README.md)\] \[[pcie programming](./acorn-pcie-programming.md)\] \[[litex](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/sqrl_acorn.py)\]

# Sqrl Acorn CLE-215+ / LiteFury

The Sqrl Acorn CLE-215+ is an M.2 form factor PCIe FPGA accelerator card. LiteX's `sqrl_acorn.py` gives its variants (`cle-101`, `cle-215`, `cle-215+`) one pin list, and says "The 101 variant is eguivalent [sic] to the LiteFury and 215 variant equivalent to the NiteFury"; those two boards are documented in RHS Research's [NiteFury and LiteFury](https://github.com/RHSResearchLLC/NiteFury-and-LiteFury) repository. In the fpgas.online infrastructure it has two setups: on a Raspberry Pi 5 through a Waveshare HAT (Welland), and on a Compute Blade with a CM4 or CM5 (PS1). Either way JTAG (P1) and the UART and spare GPIOs (P2) reach the host's GPIO pins through adapted Pico-EZmate cables. How each setup is wired is in [`docs/wiring/acorn/wiring.toml`](../wiring/acorn/wiring.toml), which fpgas-verify reads.

The pin tables and wiring sheets are in [`docs/wiring/acorn/`](../wiring/acorn/README.md), generated from `wiring.toml`.

## Installing the Acorn Packages

This is for an Acorn on a Raspberry Pi 5. On a Compute Blade, follow [How to run the Acorn check on a Compute Blade](https://docs.fpgas.online/en/latest/boards/acorn/checks/compute-blade.html) instead: there the packages are installed after each boot.

### What you need

- a Raspberry Pi 5 with the Acorn and both cables fitted ([How to fit the cables and the card (Raspberry Pi 5)](https://docs.fpgas.online/en/latest/boards/acorn/setup/rpi-5/fitting.html))
- `sudo` and `curl` on the Pi, and a network that reaches `apt.fpgas.online` and `fpgas.online`
- the header's serial port on (`/dev/ttyAMA0`) and the kernel console off it, for the `p2-uart` and `p2-serial` tests ([A Raspberry Pi 5's settings for an Acorn](https://docs.fpgas.online/en/latest/boards/acorn/setup/rpi-5/pi-settings.html#the-serial-port))

`grep VERSION_CODENAME /etc/os-release` says which release the Pi runs.

### Steps

**1.** Add the fpgas.online apt repository. Each line replaces the file it writes, so the step is safe to run again.

The `curl` line downloads the repository's key. If the download fails, `curl` prints why and writes nothing. The last line lists the key: `apt.gpg` is about 1.2 kB (1164 bytes). If `ls` says `No such file or directory`, or the size is far from that, run the `curl` line again.

```bash
sudo install -d -m0755 /etc/apt/keyrings
sudo curl -fsSL --remove-on-error -o /etc/apt/keyrings/apt.gpg https://apt.fpgas.online/apt.gpg
echo "deb [signed-by=/etc/apt/keyrings/apt.gpg] https://apt.fpgas.online/$(. /etc/os-release; echo $VERSION_CODENAME)/ ./" \
  | sudo tee /etc/apt/sources.list.d/apt.list
ls -l /etc/apt/keyrings/apt.gpg
```

**2.** Add the fpgas.online-fpga-tools repository, before installing, on every release. On bookworm Debian's openFPGALoader is too old for the check. On a Raspberry Pi 5 the check's `rp1-pio` test is there for this repository's openFPGALoader and its `rp1pio` cable. On 32-bit Raspberry Pi OS (`ID=raspbian`) the suite is `raspbian-<release>`, which the line below writes.

As in step 1, the step is safe to run again. Its last line lists the key: `fpgas.online-fpga-tools.gpg` is about 1.2 kB (1174 bytes). If it is missing or its size is far from that, run the `curl` line again.

```bash
sudo curl -fsSL --remove-on-error -o /etc/apt/keyrings/fpgas.online-fpga-tools.gpg \
  https://fpgas.online/fpgas.online-fpga-tools/fpgas.online-fpga-tools.gpg
echo "deb [signed-by=/etc/apt/keyrings/fpgas.online-fpga-tools.gpg] https://fpgas.online/fpgas.online-fpga-tools/$(. /etc/os-release; if [ "$ID" = raspbian ]; then echo "raspbian-$VERSION_CODENAME"; else echo "$VERSION_CODENAME"; fi)/ ./" \
  | sudo tee /etc/apt/sources.list.d/fpgas.online-fpga-tools.list
ls -l /etc/apt/keyrings/fpgas.online-fpga-tools.gpg
```

**3.** Read the new repositories' package lists.

```bash
sudo apt update
```

**4.** Install the Acorn's packages. This also turns the check at boot on (`fpgas-verify.service`). Apt lists the
packages it will install and asks `Do you want to continue? [Y/n]`: answer `Y`.

```bash
sudo apt install fpgas-online-acorn
```

**5.** Check the board. Nothing is sent to the site: `--no-publish` makes sure.

```bash
sudo fpgas-acorn-verify --no-publish
```

### Check

The first line of the output starts with `fpgas-verify: pass`. The board's line (two spaces in, the board's name first) ends in `pass`. So does the line of each test that ran (four spaces in, the test's name first: `jtag       pass`, for one). The result is `pass` only when every test that ran passes and no fault is listed.

A test that does not apply to the setup is listed as `not run`, which is not a failure. Two lines are not tests: `flash 0x000000 match` and `flash 0x400000 match`, the flash test's slots. [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result) shows a whole pass as the tool prints it.

### If it fails

- The first line names the result, and the output ends with `RESULT:` and `What to do:`. [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result) says what each result means.
- [A failing Acorn test on a Raspberry Pi 5](https://docs.fpgas.online/en/latest/boards/acorn/troubleshooting/rpi-5-failing-test.html) goes from a failing line to the wire.
- A reason that starts `unconverted:` means the card runs the image it was sold with, or Xilinx's XDMA sample design, and not the fpgas.online one. If the card is an Acorn, convert it: [How to install the fpgas.online images on an Acorn](https://docs.fpgas.online/en/latest/boards/acorn/setup/install-images.html). The XDMA sample can also be a NeTV2 on PCIe, which that page does not apply to. On a Compute Blade, do not convert a card.
- To look at the card yourself, install `fpgas-online-acorn-debug` and run its two reads:

```bash
sudo fpgas-acorn-debug detect       # the Acorn-family endpoints on PCI
sudo fpgas-acorn-debug identify     # the running build and the flash's part, JEDEC ID and unique ID, read live
```

### Next

- [How to run the Acorn check on a Raspberry Pi 5](https://docs.fpgas.online/en/latest/boards/acorn/checks/rpi-5.html): reading the result, test by test.
- [fpgas-verify: what an Acorn check tests](../verify/acorn.md#acorn): each test, and when it passes.
- [Acorn packages](../verify/installing.md#acorn-packages): what each package installs.
- [Acorn PCIe programming and multiboot](acorn-pcie-programming.md): writing the flash with `fpgas-acorn-flash`, and converting a card.

## Key Specifications

| Parameter        | Value                            |
| ---------------- | -------------------------------- |
| FPGA             | Xilinx Artix-7 XC7A200T-FBG484-3 |
| Package          | FBG484 (484-ball BGA)            |
| Logic cells      | 215,360                          |
| CLB flip-flops   | 269,200                          |
| DSP slices       | 740                              |
| Block RAM        | 13,140 Kib                       |
| GTP transceivers | 4 (up to 6.6 Gb/s each)          |
| DDR3 SDRAM       | 1 GiB (MT41K512M16, 16-bit); 512 MiB (MT41K256M16) on the CLE-101 |
| SPI Flash        | S25FL256S (256 Mbit, quad SPI)   |
| PCIe             | Gen2 x4 (M.2 M-key)              |
| Form factor      | M.2 2280                         |
| Power            | Via the M.2 slot (3.3 V)         |
| Process          | 28 nm HPL                        |

Sources: the device, the package and the PCIe x4 lanes (`pcie_x4`) from LiteX's [sqrl_acorn.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/sqrl_acorn.py)
(`xc7a200t-fbg484-3` for the CLE-215+), and Gen2 (5.0 GT/s) from litepcie's `S7PCIEPHY`, which LiteX's target
uses; the DDR3 parts from
[`acorn_pcie_soc.py`](../../designs/acorn-pcie/gateware/acorn_pcie_soc.py); the flash part from the Acorn's
SPI flash design ([`spiflash_soc_acorn.py`](../../designs/spi-flash-id/gateware/spiflash_soc_acorn.py)) and the JEDEC
ID the check reads from it (`0102194d0180`, `tests/test_identity.py`); the M.2 form factor from
[`wiring.toml`](../wiring/acorn/wiring.toml). The logic cell, flip-flop, DSP, block RAM, transceiver and process
figures are Xilinx's for the XC7A200T (the 7 Series overview, DS180): these have not been checked. The power row is
from the docs site's [Acorn specifications](https://docs.fpgas.online/en/latest/boards/acorn/overview/specifications.html)
page, which cites the NiteFury schematic, pages 2 and 8, as
[Power for an Acorn](https://docs.fpgas.online/en/latest/boards/acorn/setup/power.html) says.

## Compatible Boards

The Acorn variants share one set of pin assignments: LiteX's `sqrl_acorn.py` has one pin list (`_io`) for all of
them, and calls the CLE-101 and CLE-215 "equivalent" to the LiteFury and NiteFury. No record in this repository
says they share one PCB layout. The same platform file has a variant for each
Acorn (`cle-101`, `cle-215`, `cle-215+`), but LiteX's target builds the 1 GiB DDR3 part (MT41K512M16) for every
variant: a 512 MiB card (a CLE-101 or a LiteFury) also needs the DDR3 module changed to MT41K256M16, as
[`acorn_pcie_soc.py`](../../designs/acorn-pcie/gateware/acorn_pcie_soc.py) does. A LiteFury's part (-L2) is not
one of the platform's variants either.

| Board          | FPGA            | Speed Grade | DDR3                  | PCIe    |
| -------------- | --------------- | ----------- | --------------------- | ------- |
| LiteFury       | XC7A100T-FGG484 | -L2         | 512 MiB (MT41K256M16) | Gen2 x4 |
| NiteFury       | XC7A200T-FBG484 | -2          | 1 GiB (MT41K512M16)   | Gen2 x4 |
| Acorn CLE-101  | XC7A100T-FGG484 | -2          | 512 MiB (MT41K256M16) | Gen2 x4 |
| Acorn CLE-215  | XC7A200T-FBG484 | -2          | 1 GiB (MT41K512M16)   | Gen2 x4 |
| Acorn CLE-215+ | XC7A200T-FBG484 | -3          | 1 GiB (MT41K512M16)   | Gen2 x4 |

Source: [NiteFury and LiteFury](https://github.com/RHSResearchLLC/NiteFury-and-LiteFury), [LiteX Acorn CLE-215 wiki](https://github.com/enjoy-digital/litex/wiki/Use-LiteX-on-the-Acorn-CLE-215)

The CLE-215+ is the RHSResearchLLC NiteFury (CLE-215) in the faster -3 speed grade; both have 1 GiB of DDR3. The designs here build the `cle-215` variant for both the CLE-215 and the NiteFury, with the same DDR3 part.

## PCIe Interface

| Parameter       | Value                                    |
| --------------- | ---------------------------------------- |
| Link            | Gen2 x4 (4-lane GTP transceivers)        |
| Connector       | M.2 M-key                                |
| Reference clock | Differential (FPGA pins F6/E6)           |
| Reset           | LVCMOS33 (FPGA pin J1, internal pull-up) |
| Vendor:Device   | `1e24:021f` Squirrels Research Labs "Acorn CLE-215+" with the factory (mining) firmware in flash; `1e24:0101` for a CLE-101; `10ee:7021` (Xilinx), subsystem `1e24:021f` or `1e24:0101`, once the fpgas.online SoC is in flash; `10ee:7011` on the vendor XDMA sample, or on a pcie-enumeration build with the open-source pcie_7x core ([verify/acorn.md](../verify/acorn.md)) |

On RPi 5, the Acorn connects via an M.2 HAT (Waveshare PoE M.2 HAT+ (B)) and appears on PCIe bus `0001:01:00.0` (the RP1 south bridge is `0002:01:00.0`). Reconfiguring the FPGA over JTAG while that endpoint is enumerated crashes a Pi 5 host — detach it first, see [acorn-pcie-programming.md](acorn-pcie-programming.md#detach-the-pcie-endpoint-before-any-jtag-reconfiguration).

## Clock

| Signal         | FPGA Pins | Standard    | Frequency |
| -------------- | --------- | ----------- | --------- |
| System clock   | J19 / H19 | DIFF_SSTL15 | 200 MHz   |
| PCIe ref clock | F6 / E6   | —           | 100 MHz   |

## User LEDs

| LED | FPGA Pin |
| --- | -------- |
| 0   | G3       |
| 1   | H3       |
| 2   | G4       |
| 3   | H4       |

## Serial (UART)

Available on the P2 connector, as the FPGA's serial adapter pins (`serial` in litex-boards' `sqrl_acorn` platform). No LED is on them: the four user LEDs are G3, H3, G4 and H4.

| Signal | FPGA Pin |
| ------ | -------- |
| RX     | J2       |
| TX     | K2       |

## SPI Flash

| Signal | FPGA Pin |
| ------ | -------- |
| CS_n   | T19      |
| MOSI   | P22      |
| MISO   | R22      |
| WP     | P21      |
| HOLD   | R21      |

Flash part: Spansion S25FL256S (256 Mbit). Supports multiboot with separate fallback and operational bitstream regions.

## DDR3 SDRAM

One 16-bit Micron DDR3 chip: MT41K512M16 (8 Gbit, 1 GiB) on the CLE-215/215+, MT41K256M16 (4 Gbit,
512 MiB) on the CLE-101. Two byte lanes, each with
its own DQS pair and DM. Uses the 7-series native DDR PHY (A7DDRPHY). CS_N is not wired to the FPGA.
Address, command, CLK and RESET_N are in bank 15; DQ, DQS and DM in bank 16, whose inputs use the
internal VREF of 0.75 V (per Vivado's IO report and bit2fasm of its image). The platform's
`set_property INTERNAL_VREF 0.750 [get_iobanks 34]` names a bank the DDR3 does not use.

| Signal     | FPGA pins (bit 0 first)                                         | IO standard                      |
| ---------- | --------------------------------------------------------------- | -------------------------------- |
| A[15:0]    | M15 L21 M16 L18 K21 M18 M21 N20 M20 N19 J21 M22 K22 N18 N22 J22 | SSTL15                           |
| BA[2:0]    | L19 J20 L20                                                     | SSTL15                           |
| RAS_N      | H20                                                             | SSTL15                           |
| CAS_N      | K18                                                             | SSTL15                           |
| WE_N       | L16                                                             | SSTL15                           |
| DM[1:0]    | A19 G22                                                         | SSTL15                           |
| DQ[15:0]   | D19 B20 E19 A20 F19 C19 F20 C18 E22 G21 D20 E21 C22 D21 B22 D22 | SSTL15, IN_TERM=UNTUNED_SPLIT_50 |
| DQS_P[1:0] | F18 B21                                                         | DIFF_SSTL15                      |
| DQS_N[1:0] | E18 A21                                                         | DIFF_SSTL15                      |
| CLK_P      | K17                                                             | DIFF_SSTL15                      |
| CLK_N      | J17                                                             | DIFF_SSTL15                      |
| CKE        | H22                                                             | SSTL15                           |
| ODT        | K19                                                             | SSTL15                           |
| RESET_N    | K16                                                             | LVCMOS15                         |

Source: `_io["ddram"]` in [LiteX sqrl_acorn.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/sqrl_acorn.py)
(litex-boards dc89d11, as pinned in `uv.lock`). The DDR memory test built from these pins has passed memtest on a CLE-215+.

## Programming

### Via GPIO JTAG (openFPGALoader) — what the fleet uses

P1 is wired to the Pi's SPI0 pins; openFPGALoader bit-bangs JTAG through libgpiod
(22.6 s for the 2,281,457-byte release bitstream on a Pi 5 at welland, 21 December 2026, [docs issue 254](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-7894104201)). The load goes to SRAM only and is
lost at power cycle, which is what makes it safe to experiment with.

On a Raspberry Pi 5 with the M.2 HAT (the card is at `0001:01:00.0`; P1's TDI, TDO, TCK, TMS are GPIO 10, 9,
11, 8, which is `--pins 10:9:11:8`):

```bash
echo 1 | sudo tee /sys/bus/pci/devices/0001:01:00.0/remove   # MUST detach the endpoint first on a Pi 5
sudo ln -sfn /dev/gpiochip15 /dev/gpiochip0                   # Pi 5 only: the libgpiod cable opens gpiochip0
openFPGALoader --cable libgpiod --pins 10:9:11:8 <bitstream.bit>
for p in 8 9 10 11; do sudo pinctrl set $p ip pd; done          # the JTAG pins back to inputs
```

openFPGALoader leaves the JTAG pins claimed: on 23 December 2026 the `libgpiod` cable left GPIO 8, 10 and 11 as driven outputs ([test-designs issue 120](https://github.com/fpgas-online/fpgas.online-test-designs/issues/120#issuecomment-7973609757)). That day, after a stopped `rp1pio` load and a `libgpiod --reset`, a rescan 0.2 s later found no card while the pins were driven. A rescan 21 s later, after they were set to inputs, found it. Either the pins or the delay may have made the difference.

On a Compute Blade the address is the one `lspci -D` shows (`0000:01:00.0` on a CM4, `0001:01:00.0` on a
CM5) and the pins are `--pins 2:3:4:14`. Detach the endpoint first there too (the CM5 has the Pi 5's BCM2712
root complex; we have not tried a CM4 without it). `/dev/gpiochip0` is already the header's chip on a CM4; on
a CM5 run `gpiodetect` and use the chip it lists as `pinctrl-rp1` (it was `gpiochip0` under kernel 6.18; a
Pi 5 under 6.12 had `gpiochip15`), so the `ln` line above may not apply. The differences are listed in
[acorn-pcie-programming.md](acorn-pcie-programming.md#on-a-compute-blade). **Do not convert a card on a Compute
Blade.**

The pin order is in [`docs/wiring/acorn/`](../wiring/acorn/README.md); the PCIe detach rule is in
[acorn-pcie-programming.md](acorn-pcie-programming.md#detach-the-pcie-endpoint-before-any-jtag-reconfiguration).
Prebuilt Vivado bitstreams of the test designs, for each Acorn variant, are on the release that
[acorn-pcie-programming.md](acorn-pcie-programming.md#prebuilt-vivado-bitstreams) names. The fpgas.online SoC the
fleet runs is not on it: it is the release [`packaging/acorn-pcie/release.toml`](../../packaging/acorn-pcie/release.toml)
pins, which `fpgas-online-acorn-bitstreams` installs.

### Via JTAG (OpenOCD + FT232H)

Alternative for a bench setup, with an FT232H USB adapter. A load into the FPGA, as below, needs no proxy bitstream;
writing the flash this way does (a BSCAN_SPI proxy, as LiteX's OpenOCD `flash()` uses).

```bash
openocd -f openocd_xc7_ft232.cfg -c "init; pld load 0 <bitstream>; exit"
```

### Via SPI Flash

Flash a persistent bitstream using OpenOCD or openFPGALoader. The S25FL256S supports multiboot with fallback. Writing the flash over the GPIO JTAG wiring with openFPGALoader's JTAG-to-flash bridge has been done once: both flash slots of a CLE-101 (acorn-hawthorn) on 14 October 2026, each read back identical to its file ([test-designs issue 206](https://github.com/fpgas-online/fpgas.online-test-designs/issues/206#issuecomment-7642937181)). No such run on a CLE-215 or CLE-215+ is recorded. See [acorn-pcie-programming.md](acorn-pcie-programming.md).

### Via PCIe (LiteX)

LiteX provides PCIe-based programming via `litepcie_util` when a LiteX bitstream with PCIe support is already loaded. Which Welland boards run the fpgas.online SoC is in the [current verify results](../verify/current-results.md#current-results) and [fpgas.online-test-designs issue 53: no Welland Acorn ran the pinned release](https://github.com/fpgas-online/fpgas.online-test-designs/issues/53).

## Self-test registers

The operational image of the fpgas.online Acorn SoC (`designs/acorn-pcie/`) lets a host check the DRAM and
every P2 pin with no driver and no BIOS, over PCIe BAR0 or the P2 UARTBone. The golden image has none of
this. Every CSR module sits at a fixed address (`csr_map` in `acorn_pcie_soc.py`; `tests/test_acorn_pcie_csr_map.py`
fails if one moves). Each release ships each image's `csr.json` and `csr.csv` beside it, and
`fpgas-online-acorn-bitstreams` installs them. `designs/acorn-pcie/host/selftest.py` runs all of it from the Pi,
through the same code as the boot check's `ddr`, `p2-serial` and `p2-gpio` tests
([`boards/acorn/bist.py`](../../verify/src/fpgas_online_verify/boards/acorn/bist.py)), with the pins from
`wiring.toml`. From a checkout it finds that code in `verify/src`; otherwise it needs `fpgas-online-acorn-tools`.

| Module | Base | What it is |
|---|---|---|
| `ddrphy` | `0xf0007800` | LiteDRAM's PHY (calibration) |
| `p2_gpio` | `0xf0008000` | J5 (bit 0) and H5 (bit 1): `oe` +0x0, `in` +0x4, `out` +0x8 |
| `sdram` | `0xf0008800` | LiteDRAM's controller (DFI) |
| `dram_generator` | `0xf0009000` | BIST pattern writer |
| `dram_checker` | `0xf0009800` | BIST pattern checker |
| `p2_serial` | `0xf000a000` | the J2/K2 serial/GPIO switch |

### DRAM BIST

`dram_generator` and `dram_checker` have the same registers, at the same offsets. The checker adds `errors`.

| Offset | Register | Meaning |
|---|---|---|
| +0x00 | `reset` | any write resets the core |
| +0x04 | `start` | any write starts a pass |
| +0x08 | `done` | 1 when the pass has finished |
| +0x0c | `base` | first byte address |
| +0x10 | `end` | end of the range: every address, counted or random, is masked with `end - base - 1`, so `end - base` must be a power of two |
| +0x14 | `length` | bytes to write or check |
| +0x18 | `random` | bit 0: PRBS data (else a counter); bit 1: random addresses |
| +0x1c | `ticks` | sys clock cycles the pass took |
| +0x20 | `errors` | checker only: words that did not match |

A run: write `reset`, `base`, `end`, `length` and `random`, write `start`, wait for `done`, read `ticks`.
Run the generator, then the checker over the same range with the same `random`. Bandwidth is
`length / (ticks / sys clock)`; the sys clock is `CONFIG_CLOCK_FREQUENCY` in `csr.json` (100 MHz).

The data is a 31-bit value per 128-bit word, repeated and cut off at 128 bits (four copies and the low 4 bits
of a fifth): a PRBS31 value with `random` bit 0 set, otherwise a counter of the words written. `reset`
restarts both, so every run of one pattern writes the same data from its `base`. The check counts words that
differ, not bits.

`base`, `end` and `length` are as wide as a DRAM byte address, so the whole DRAM takes two halves. To catch a
dead top address bit (or an image for twice the DRAM the board has), write both halves before checking
either, with different patterns in each: with the same pattern, a high half that lands on the low one writes
the same data there and every check passes. `designs/acorn-pcie/host/selftest.py` does two passes, PRBS low and
counter high, then the other way round, so each half gets both patterns. That does not guarantee every bit
is written as both 0 and 1: the counter's top bits stay 0 over a half, so those bits see only the PRBS value
and 0.

The BIOS sets the DRAM up after printing its banner on the crossover UART, and stops once that console is full
and nobody reads it ([fpgas.online-test-designs PR 47: the Acorn BIOS console never waits for a
reader](https://github.com/fpgas-online/fpgas.online-test-designs/pull/47)). On a board
nobody has attached to, the DRAM is then never initialised and every word of a BIST pass is an error. Read the
console out first (`uart_xover_rxempty` at `0xf0001028`, `uart_xover_rxtx` at `0xf0001020`, where each read
takes one character) until it is quiet; that also gives the BIOS's calibration and memtest output.

### P2 serial/GPIO switch

J5 and H5 are always GPIOs (`p2_gpio`). J2 and K2 carry the UARTBone, so to check them in both directions a
host borrows them with `p2_serial`. Bit 0 is J2, bit 1 is K2.

| Offset | Register | Meaning |
|---|---|---|
| +0x00 | `mode` | 0: serial link (reset). 1: GPIOs |
| +0x04 | `oe` | output enables in GPIO mode; 0 = input |
| +0x08 | `in` | the two balls as the FPGA sees them, in either mode |
| +0x0c | `out` | output values in GPIO mode |
| +0x10 | `timeout` | ms after the last write to `mode` before GPIO mode ends by itself; 0 = never; 5000 at reset |

While `mode` is 1 the UARTBone sees an idle line and is held in reset, as by a break: any half-received
command is dropped and the baud rate returns to 1200. Switch over BAR0, not over the UARTBone: switching over
the UARTBone cuts the link that sent the write, until `timeout` brings it back. Before writing `mode` back to
0, set the Pi's GPIO14 back to its UART function, or the UART sees the level the Pi left on J2. After that,
reopen the link at 1200 baud (break, probe, raise the rate), as at any other start.

On a Compute Blade, J2 shares GPIO14 with JTAG TMS through a 470 Ω resistor, so do not run JTAG while J2 is a
GPIO.

## Where the Acorns are

Which hosts carry an Acorn is in the site records [site-welland.md](site-welland.md) and [site-ps1.md](site-ps1.md); each site lists its live boards at [welland.fpgas.online/fpgas](https://welland.fpgas.online/fpgas/) and [ps1.fpgas.online/fpgas](https://ps1.fpgas.online/fpgas/).

| Variant                  | FPGA          | DDR3   |
| ------------------------ | ------------- | ------ |
| Acorn CLE-215+           | XC7A200T (-3) | 1 GiB   |
| LiteFury / Acorn CLE-101 | XC7A100T (-2; the LiteFury -L2) | 512 MiB |

A card on the factory image with the PCI ID `1e24:0101` is a Sqrl Acorn CLE-101: the LiteFury's PCB family, an XC7A100T, 512 MiB.

A host has no USB serial device for the Acorn. JTAG and the UART come over the two cables to the Raspberry Pi's GPIO header ([`docs/wiring/acorn/`](../wiring/acorn/README.md)), and PCIe over the M.2 slot.

## LiteX Support

The LiteX target (`litex_boards/targets/sqrl_acorn.py`) provides:

- DDR3 SDRAM controller (LiteDRAM)
- with `--with-pcie`: a PCIe Gen2 x4 endpoint with DMA, SPI flash access (LiteX's `S7SPIFlash`) and ICAP for
  warm-boot / multiboot
- with `--with-sata` (instead of `--with-pcie`): SATA
- with `--with-spi-sdcard`: an SPI-mode SD card on P2

Build example:

```bash
python3 -m litex_boards.targets.sqrl_acorn --build
```

## References

- LiteX platform: [sqrl_acorn.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/sqrl_acorn.py)
- LiteX target: [sqrl_acorn.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/targets/sqrl_acorn.py)
- LiteX wiki: [Use LiteX on the Acorn CLE-215](https://github.com/enjoy-digital/litex/wiki/Use-LiteX-on-the-Acorn-CLE-215)
- OpenOCD flashing: [NiteFury/Acorn flashing guide](https://github.com/Gbps/nitefury-openocd-flashing-guide)
- Running Linux: [Acorn CLE-215+ blog post](https://spoolqueue.com/new-design/fpga/migen/litex/2020/08/11/acorn-cle-215.html)
