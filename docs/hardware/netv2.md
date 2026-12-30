\[[top](./README.md)\] \[[pinmap](./netv2-pin-mapping.md)\] \[[crowdsupply](https://www.crowdsupply.com/alphamax/netv2)\] \[[litex](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)\]

# Kosagi NeTV2

The NeTV2 is a Xilinx Artix-7 based video overlay/processing board designed by bunnie (Andrew Huang) and produced by Alphamax/Kosagi. In the fpgas.online infrastructure, it connects to Raspberry Pi hosts via GPIO (JTAG + UART) and optionally PCIe.

## Installing the NeTV2 Packages

### What you need

- a Raspberry Pi 3, 4 or 5 with the NeTV2 on its GPIO header ([NeTV2 wiring to a Raspberry Pi](https://docs.fpgas.online/en/latest/boards/netv2/setup/wiring.html#jtag))
- `sudo` and `curl` on the Pi, and a network that reaches `apt.fpgas.online` and `fpgas.online`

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

**2.** Add the fpgas.online-fpga-tools repository, before installing, on a Raspberry Pi 5 (any release) and on bookworm (any Pi). Only that repository's openFPGALoader has the `rp1pio` cable a Raspberry Pi 5 needs, and Debian bookworm's cannot read back an XC7A35T board's flash. On a Raspberry Pi 3 or 4 running trixie, skip this step. On 32-bit Raspberry Pi OS (`ID=raspbian`) the suite is `raspbian-<release>`, which the line below writes.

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

**4.** Install the NeTV2's packages. This also turns the check at boot on (`fpgas-verify.service`).

```bash
sudo apt install fpgas-online-netv2
```

**5.** Check the board. Nothing is sent to the site: `--no-publish` makes sure.

```bash
sudo fpgas-netv2-verify --no-publish
```

### Check

The first line of the output starts with `fpgas-verify: pass`. The board's line (two spaces in, the board's name first) ends in `pass`. So does the line of each test that ran (four spaces in, the test's name first).

### If it fails

- The first line names the result, and the output ends with `RESULT:` and `What to do:`. [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result) says what each result means.
- [fpgas-verify: common failures](../verify/common-failures.md#common-failures) lists the messages and what to do about each.

### Next

- To run one test with its output live: install `fpgas-online-netv2-debug`, then `sudo fpgas-netv2-debug test uart`.
- [The NeTV2 check at boot](../verify/tests.md#the-netv2-check-at-boot): what the check does, test by test.
- [NeTV2 packages](../verify/installing.md#netv2-packages): what each package installs.
- [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result): the report, `changed` and `--update`.

## Key Specifications

| Parameter            | Value                                             |
| -------------------- | ------------------------------------------------- |
| FPGA (default)       | Xilinx Artix-7 XC7A35T-FGG484-2                   |
| FPGA (large variant) | Xilinx Artix-7 XC7A100T-FGG484-2                  |
| Package              | FGG484 (484-ball BGA)                             |
| System clock         | 50 MHz (pin J19, LVCMOS33)                        |
| DDR3 SDRAM           | 512 MB (32-bit wide, 4 byte lanes)                |
| Ethernet             | RMII PHY, 100Base-T (independent of host network) |
| HDMI                 | 2x HDMI In + 2x HDMI Out (TMDS_33)                |
| PCIe                 | x1 / x2 / x4                                      |
| SD Card              | Micro-SD slot (SPI and 4-bit modes)               |
| SPI Flash            | Quad SPI                                          |
| User LEDs            | 6 (M21, N20, L21, AA21, R19, M16)                 |

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## FPGA Device Variants

| Variant  | Device String       |
| -------- | ------------------- |
| `a7-35`  | `xc7a35t-fgg484-2`  |
| `a7-100` | `xc7a100t-fgg484-2` |

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## Host Connections

The NeTV2 is designed to sit on top of a Raspberry Pi, connecting through the 40-pin GPIO header and optionally through a PCIe link.

### On a Raspberry Pi 5

- **Board type**: in one setup, a bare developer NeTV2 (unpackaged)
- **GPIO connection**: JTAG (4 signals + SRST) and UART (TX/RX)
- **PCIe connection**: Gen2 x1 via RPi5 PCIe connector
- **lspci**: a Xilinx device, vendor `10ee`, once a design with a PCIe endpoint is loaded: device `7011` from the open-source pcie_7x core (the yosys-nextpnr and yosys-vivado flows; CI builds the NeTV2's PCIe design on yosys-nextpnr), `7021` from Xilinx's IP (a vivado-vivado build)

### On a Raspberry Pi 3

- **Board type**: in one setup, a stock packaged NeTV2 (as sold through Crowd Supply)
- **GPIO connection**: JTAG (4 signals + SRST) and UART (TX/RX)
- **PCIe connection**: Not available (RPi3 has no PCIe interface)

## JTAG via RPi GPIO

The NeTV2 JTAG interface is directly wired to specific Raspberry Pi GPIO pins. The GPIO-to-JTAG pin mapping originates from the [alphamax-rpi.cfg](https://github.com/alphamaxmedia/netv2mvp-scripts/blob/master/alphamax-rpi.cfg) OpenOCD configuration in the NeTV2 MVP scripts.

| JTAG Signal | RPi GPIO | RPi Header Pin | Direction (from RPi) |
| ----------- | -------- | -------------- | -------------------- |
| TCK         | GPIO4    | Pin 7          | Output               |
| TMS         | GPIO17   | Pin 11         | Output               |
| TDI         | GPIO27   | Pin 13         | Output               |
| TDO         | GPIO22   | Pin 15         | Input                |
| SRST        | GPIO24   | Pin 18         | Output               |

### Programming with openFPGALoader

openFPGALoader reads the NeTV2's device DNA and flash on every Pi, and is the boot check's loader on a Raspberry Pi 5; on a Raspberry Pi 3 or 4 the check loads with OpenOCD (next paragraph). openFPGALoader supports more than one JTAG transport over the same GPIO wiring.

The boot check itself loads with OpenOCD on a Raspberry Pi 3 or 4, and with openFPGALoader's `rp1pio` cable on a Raspberry Pi 5 ([what the NeTV2 check does](../verify/tests.md#the-netv2-check-at-boot)). That load on a NeTV2 on a Pi 5 was measured once, on 22 September 2026: about 39 s for a 3.8 MB bitstream ([rp1-jtag README](https://github.com/mithro/rp1-jtag#performance)). On 23 December 2026 the same cable loaded 5 % of an Acorn's bitstream in 3 minutes on a Pi 5 ([rp1-jtag issue 34](https://github.com/mithro/rp1-jtag/issues/34)). What the check does when a load does not finish is in [test-designs issue 436](https://github.com/fpgas-online/fpgas.online-test-designs/issues/436). The openFPGALoader commands below are for loading by hand.

#### RPi 3B+ (GPIO bitbang)

On a Raspberry Pi 3B+, openFPGALoader uses `libgpiod` to drive the JTAG signals through the Linux GPIO subsystem:

```bash
# Volatile load
openFPGALoader --cable libgpiod --pins 27:22:4:17 design.bit

# Persistent SPI flash. PART is xc7a35tfgg484 on an XC7A35T board, xc7a100tfgg484 on an XC7A100T
# (FPGA_PART in verify/src/fpgas_online_verify/boards/netv2.py). Without --fpga-part openFPGALoader
# cannot load its SPI bridge, and writes nothing.
openFPGALoader --cable libgpiod --pins 27:22:4:17 --fpga-part PART --write-flash design.bit

# Afterwards: the JTAG pins back to inputs, a precaution (see below)
for p in 4 17 27 22; do sudo pinctrl set $p ip pd; done
```

Pin order: `TDI:TDO:TCK:TMS`.

This works, but bit-banging is slow. The `pinctrl` line puts the JTAG pins back to inputs. On an Acorn on a Pi 5 openFPGALoader left them claimed ([test-designs issue 120](https://github.com/fpgas-online/fpgas.online-test-designs/issues/120#issuecomment-7973609757)); on a NeTV2 that is not measured, so the line is a precaution. `pinctrl` is in Raspberry Pi OS's `raspi-utils-core` package.

#### RPi 5 (GPIO bitbang)

On a Raspberry Pi 5 the same `libgpiod` cable works, but is slower: each pin change crosses PCIe to the RP1 I/O controller. On a NeTV2 on a Pi 5 it took about 75 s for a 3.8 MB bitstream, measured once on 22 September 2026 ([rp1-jtag README](https://github.com/mithro/rp1-jtag#performance)).

The cable opens `/dev/gpiochip0`. On a Pi 5 under kernel 6.12 the header's chip, the one `gpiodetect` lists as `pinctrl-rp1`, is `/dev/gpiochip15`, so link it first, as on the [Acorn](acorn.md):

```bash
sudo ln -sfn /dev/gpiochip15 /dev/gpiochip0   # the libgpiod cable opens gpiochip0
openFPGALoader --cable libgpiod --pins 27:22:4:17 design.bit
for p in 4 17 27 22; do sudo pinctrl set $p ip pd; done   # the JTAG pins back to inputs, a precaution
```

#### RPi 5 (RP1 PIO JTAG)

The fpgas.online build of openFPGALoader (the `openfpgaloader-fpgasonline` and `openfpgaloader-fpgasonline-git` packages of [fpgas.online-fpga-tools](https://github.com/fpgas-online/fpgas.online-fpga-tools)) has an `rp1pio` cable. It drives JTAG through the RP1's PIO block:

```bash
openFPGALoader -c rp1pio --pins 27:22:4:17 design.bit
```

On a NeTV2 on a Pi 5 a load with it was measured once, on 22 September 2026: about 39 s for a 3.8 MB bitstream, against about 75 s with `libgpiod` ([rp1-jtag README](https://github.com/mithro/rp1-jtag#performance)).

On 23 December 2026, with fpga-tools post160, it loaded 5 % of an Acorn's 2,281,457-byte bitstream in 3 minutes on a Pi 5, and was stopped ([rp1-jtag issue 34](https://github.com/mithro/rp1-jtag/issues/34)). An earlier load had not finished after 10 minutes. The same file loaded with `libgpiod` in 22.6 s on that board on 21 December 2026 ([docs issue 254](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-7894104201)).

Load a NeTV2 by hand with `libgpiod` (above) until a NeTV2 load is measured with fpga-tools post160 or later.

The cable comes from [mithro/openFPGALoader (`feature/rp1pio-cable`)](https://github.com/mithro/openFPGALoader/tree/feature/rp1pio-cable) and the RP1 JTAG library [mithro/rp1-jtag](https://github.com/mithro/rp1-jtag).

#### NeTV2 board definition in openFPGALoader

The fpgas.online build of openFPGALoader already defines the NeTV2. Both commits of mithro/openFPGALoader that [fpgas.online-fpga-tools](https://github.com/fpgas-online/fpgas.online-fpga-tools) builds, `2cb8947` and `2e5bcf3`, have two boards in `src/board.hpp`, lines 243 to 246: `netv2`, part `xc7a35tfgg484`, and `netv2_100`, part `xc7a100tfgg484`. Both have the JTAG pins TMS 17, TCK 4, TDI 27 and TDO 22, and no cable of their own. Given no cable, a build with both cables picks `rp1pio` where `/dev/pio0` exists, as on a Pi 5, and `libgpiod` elsewhere; the board also gives the part that a flash write needs (`src/main.cpp`). On a Pi 5 that is the `rp1pio` cable, which this page asks you not to use by hand yet (above). We have not run `-b netv2` on a NeTV2. On an XC7A100T board the name is `netv2_100`:

```bash
openFPGALoader -b netv2 design.bit
```

The boards come from the fork's [`feature/netv2-board`](https://github.com/mithro/openFPGALoader/tree/feature/netv2-board) branch, as the fork's README at both commits says.

## Serial / UART

### Primary UART (via RPi GPIO)

| Signal  | FPGA Pin | RPi GPIO     | RPi Header Pin | I/O Standard |
| ------- | -------- | ------------ | -------------- | ------------ |
| FPGA TX | E14      | GPIO15 (RXD) | Pin 10         | LVCMOS33     |
| FPGA RX | E13      | GPIO14 (TXD) | Pin 8          | LVCMOS33     |

The FPGA's TX connects to the RPi's RX (GPIO15) and vice versa. On a site Pi this serial port is `/dev/ttyAMA0`: the PL011, which a Pi 5 gets on GPIO14/15 from `dtoverlay=uart0-pi5` and a Pi 3B+ from `dtoverlay=disable-bt` (both in the `config.txt` of every Pi that carries a board; see [netv2-pin-mapping.md](netv2-pin-mapping.md#serial-device-by-host)). `/dev/serial0` is not the same port on every model, so name `/dev/ttyAMA0`.

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

### Secondary UART (via PCIe "hax" pins)

| Signal | FPGA Pin | PCIe Hax Pin | I/O Standard |
| ------ | -------- | ------------ | ------------ |
| TX     | B17      | hax7         | LVCMOS33     |
| RX     | A18      | hax8         | LVCMOS33     |

These auxiliary pins on the PCIe connector provide a second serial channel. They are only usable when the NeTV2 is connected via PCIe (RPi5 setup).

## DDR3 SDRAM

- Capacity: 512 MB (32-bit wide bus, 4 byte lanes)
- I/O Standard: SSTL15_R (1.5V)

| Signal        | FPGA Pins                                      |
| ------------- | ---------------------------------------------- |
| A[13:0]       | U6 V4 W5 V5 AA1 Y2 AB1 AB3 AB2 Y3 W6 Y1 V2 AA3 |
| BA[2:0]       | U5 W4 V7                                       |
| DQ[7:0]       | C2 F1 B1 F3 A1 D2 B2 E2                        |
| DQ[15:8]      | J5 H3 K1 H2 J1 G2 H5 G3                        |
| DQ[23:16]     | N2 M6 P1 N5 P2 N4 R1 P6                        |
| DQ[31:24]     | K3 M2 K4 M3 J6 L5 J4 K6                        |
| DQS_P[3:0]    | E1 K2 P5 M1                                    |
| DQS_N[3:0]    | D1 J2 P4 L1                                    |
| DM[3:0]       | G1 H4 M5 L3                                    |
| CLK_P / CLK_N | R3 / R2                                        |
| CKE           | Y8                                             |
| ODT           | W9                                             |
| CS_N          | V9                                             |
| RAS_N         | Y9                                             |
| CAS_N         | Y7                                             |
| WE_N          | V8                                             |
| RESET_N       | AB5 (LVCMOS15)                                 |

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## PCIe

The NeTV2 supports PCIe x1, x2, and x4 configurations. All share the same clock and reset pins.

| Signal        | FPGA Pins      |
| ------------- | -------------- |
| RST_N         | E18 (LVCMOS33) |
| CLK_P / CLK_N | F10 / E10      |

### Lane assignments

| Config    | RX_P | RX_N | TX_P | TX_N |
| --------- | ---- | ---- | ---- | ---- |
| x1 lane 0 | D11  | C11  | D5   | C5   |
| x2 lane 1 | B10  | A10  | B6   | A6   |
| x4 lane 2 | D9   | C9   | D7   | C7   |
| x4 lane 3 | B8   | A8   | B4   | A4   |

When connected to the RPi5 via PCIe Gen2 x1, a pcie-enumeration build appears as vendor `10ee` (Xilinx) and a device ID that depends on its PCIe core:

| Flow | PCIe core | Device |
|------|-----------|--------|
| yosys-nextpnr (the one CI builds), yosys-vivado | open-source pcie_7x, `CFG_DEV_ID` default | `7011` |
| vivado-vivado | Xilinx's pcie_7x IP, LitePCIe's `Device_ID` = 7020 + lanes | `7021` |

Sources: regymm/pcie_7x `src/pcie_7x.v:11` at fbf8111 (the submodule's pin); LitePCIe `litepcie/phy/s7pciephy.py` lines 556 and 577 at aceef74 (the `uv.lock` pin). No NeTV2 has been read on a Pi 5 yet (#246).

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## RMII Ethernet

The NeTV2 has its own Ethernet PHY with an RMII interface, providing a 100Base-T network connection independent of the Raspberry Pi's network.

| Signal       | FPGA Pin | I/O Standard |
| ------------ | -------- | ------------ |
| ref_clk      | D17      | LVCMOS33     |
| rst_n        | F16      | LVCMOS33     |
| rx_data[1:0] | A20 B18  | LVCMOS33     |
| crs_dv       | C20      | LVCMOS33     |
| tx_en        | A19      | LVCMOS33     |
| tx_data[1:0] | C18 C19  | LVCMOS33     |
| mdc          | F14      | LVCMOS33     |
| mdio         | F13      | LVCMOS33     |
| rx_er        | B20      | LVCMOS33     |
| int_n        | D21      | LVCMOS33     |

The RMII reference clock runs at 50 MHz (pin D17).

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## HDMI

### HDMI Input 0

| Signal            | FPGA Pins | Notes      |
| ----------------- | --------- | ---------- |
| CLK_P / CLK_N     | L19 / L20 | Inverted   |
| DATA0_P / DATA0_N | K21 / K22 | Inverted   |
| DATA1_P / DATA1_N | J20 / J21 | Inverted   |
| DATA2_P / DATA2_N | J22 / H22 | Inverted   |
| SCL / SDA         | T18 / V18 | I2C (EDID) |

### HDMI Input 1

| Signal            | FPGA Pins   | Notes        |
| ----------------- | ----------- | ------------ |
| CLK_P / CLK_N     | Y18 / Y19   | Inverted     |
| DATA0_P / DATA0_N | AA18 / AB18 | Not inverted |
| DATA1_P / DATA1_N | AA19 / AB20 | Inverted     |
| DATA2_P / DATA2_N | AB21 / AB22 | Inverted     |
| SCL / SDA         | W17 / R17   | SCL inverted |

### HDMI Output 0

| Signal            | FPGA Pins | Notes    |
| ----------------- | --------- | -------- |
| CLK_P / CLK_N     | W19 / W20 | Inverted |
| DATA0_P / DATA0_N | W21 / W22 |          |
| DATA1_P / DATA1_N | U20 / V20 |          |
| DATA2_P / DATA2_N | T21 / U21 |          |

### HDMI Output 1

| Signal            | FPGA Pins | Notes    |
| ----------------- | --------- | -------- |
| CLK_P / CLK_N     | G21 / G22 | Inverted |
| DATA0_P / DATA0_N | E22 / D22 | Inverted |
| DATA1_P / DATA1_N | C22 / B22 | Inverted |
| DATA2_P / DATA2_N | B21 / A21 | Inverted |

The HDMI clock and data pairs use the TMDS_33 I/O standard; the DDC pins (SCL, SDA) are LVCMOS33.

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## SPI Flash

| Signal     | FPGA Pin |
| ---------- | -------- |
| CS_N       | T19      |
| MOSI (DQ0) | P22      |
| MISO (DQ1) | R22      |
| VPP (DQ2)  | P21      |
| HOLD (DQ3) | R21      |

Quad SPI mode supported via `spiflash4x`.

## SD Card

| Signal      | FPGA Pin (SPI mode) | FPGA Pin (4-bit mode)       |
| ----------- | ------------------- | --------------------------- |
| CLK         | K18                 | K18                         |
| CS_N / CMD  | M13 / L13           | L13 (CMD)                   |
| MOSI / DATA | L13 / L15           | L15 L16 K14 M13 (DATA[3:0]) |

## Programming

See the [JTAG via RPi GPIO](#jtag-via-rpi-gpio) section above for the full openFPGALoader commands: volatile load on RPi 3B+ and RPi 5, and persistent SPI flash programming on RPi 3B+.

> **Warning:** on a Raspberry Pi 5, loading openFPGALoader's SPI bridge, as a flash write does, while the PCIe endpoint is enumerated is a surprise removal. It crashes the BCM2712 root complex. That is recorded with the Acorn; for the NeTV2 it is not sourced. On a Pi 5, write the flash as the docs page [How to write a design into a NeTV2's flash](https://docs.fpgas.online/en/latest/boards/netv2/setup/write-flash.html) gives it: its steps 1, 2 and 6 detach the endpoint.

### Quick Reference

```bash
# On a Pi 5 only, first: the libgpiod cable opens gpiochip0
sudo ln -sfn /dev/gpiochip15 /dev/gpiochip0

# Volatile load (RPi 3B+ or RPi 5, GPIO bitbang)
openFPGALoader --cable libgpiod --pins 27:22:4:17 design.bit

# Persistent SPI flash (RPi 3B+ or RPi 5, GPIO bitbang); PART: xc7a35tfgg484 or xc7a100tfgg484
# On a Pi 5, read the warning above first
openFPGALoader --cable libgpiod --pins 27:22:4:17 --fpga-part PART --write-flash design.bit

# Afterwards: the JTAG pins back to inputs, a precaution
for p in 4 17 27 22; do sudo pinctrl set $p ip pd; done

# The fpgas.online build's board definition (netv2_100 on an XC7A100T); on a Pi 5 it picks rp1pio; not run by us on a NeTV2
openFPGALoader -b netv2 design.bit
```

## LiteX Integration

| Property        | Value                                                  |
| --------------- | ------------------------------------------------------ |
| Platform module | `litex_boards.platforms.kosagi_netv2`                  |
| Target module   | `litex_boards.targets.kosagi_netv2`                    |
| Default clock   | `clk50` (50 MHz, pin J19)                              |
| Programmer      | OpenOCD by default (`openocd_netv2_rpi.cfg`); the openFPGALoader option uses the `digilent_hs2` cable. The fleet does not use LiteX's programmer: see [Programming with openFPGALoader](#programming-with-openfpgaloader) |
| Toolchain       | Vivado (proprietary) or openXC7 (open source)          |

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py)

## References

- LiteX platform file: <https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py>
- NeTV2 FPGA reference design: <https://github.com/AlphamaxMedia/netv2-fpga>
- NeTV2 MVP scripts (OpenOCD configs): <https://github.com/alphamaxmedia/netv2mvp-scripts>
- bunnie's blog (NeTV2 design): <https://www.bunniestudios.com/blog/?p=4842>
- Crowd Supply campaign: <https://www.crowdsupply.com/alphamax/netv2>
