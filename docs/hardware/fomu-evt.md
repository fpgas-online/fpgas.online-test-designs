\[[top](./README.md)\] \[[pinmap](./fomu-pin-mapping.md)\] \[[buy](https://www.crowdsupply.com/sutajio-kosagi/fomu)\] \[[litex](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py)\]

# Fomu EVT (Engineering Validation Test)

The Fomu is a small FPGA board family, designed by Sean Cross (xobs) and Tim Ansell. The EVT (Engineering Validation Test) revision, which is used in the fpgas.online test infrastructure, does not fit in a USB port: it is a prototype board made to fit on top of a Raspberry Pi ([fomu-hardware](https://github.com/im-tomu/fomu-hardware), EVT). It uses a Lattice iCE40UP5K FPGA with native USB connectivity.

## Installing the Fomu Packages

### What you need

- a Raspberry Pi with the Fomu EVT on its GPIO header ([Fomu EVT wiring to a Raspberry Pi](https://docs.fpgas.online/en/latest/boards/fomu-evt/setup/wiring.html#connections-to-the-pi))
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

**2.** On bookworm only, add the fpgas.online-fpga-tools repository, before installing: Debian bookworm's openFPGALoader is too old for the check. On trixie, skip this step. On 32-bit Raspberry Pi OS (`ID=raspbian`) the suite is `raspbian-<release>`, which the line below writes.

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

**4.** Install the Fomu's packages. This also turns the check at boot on (`fpgas-verify.service`).

```bash
sudo apt install fpgas-online-fomu
```

**5.** Check the board. Nothing is sent to the site: `--no-publish` makes sure.

```bash
sudo fpgas-fomu-verify --no-publish
```

### Check

The first line of the output starts with `fpgas-verify: pass`. The board's line (two spaces in, the board's name first) ends in `pass`. So does the line of each test that ran (four spaces in, the test's name first). The `flash not read back: …` line is a note, not a test.

### If it fails

- The first line names the result, and the output ends with `RESULT:` and `What to do:`. [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result) says what each result means.
- [fpgas-verify: common failures](../verify/common-failures.md#common-failures) lists the messages and what to do about each.

### Next

- To run one test with its output live: install `fpgas-online-fomu-debug`, then `sudo fpgas-fomu-debug test flash`. Then `sudo fpgas-fomu-debug reset`, which puts foboot back on USB.
- [The Fomu EVT check at boot](../verify/tests.md#the-fomu-evt-check-at-boot): what the check does, test by test.
- [Fomu EVT packages](../verify/installing.md#fomu-evt-packages): what each package installs.
- [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result): the report, `changed` and `--update`.

## Key Specifications

| Parameter | Value |
|-----------|-------|
| FPGA | Lattice iCE40UP5K-SG48 |
| Package | SG48 (48-pin QFN) |
| Logic cells | 5,280 LUT4s |
| SPRAM | 128 KB (4 x 32 KB blocks) |
| DPRAM (EBR) | 120 Kbit (15 x 8 Kbit blocks) |
| DSP blocks | 8 (16x16 multiply-accumulate) |
| System clock | 48 MHz (pin 44, LVCMOS33) |
| Internal oscillators | 48 MHz HFOSC, 10 kHz LFOSC |
| USB | Native USB 1.1 Full Speed (ValentyUSB core) |
| SPI Flash | Quad SPI for bitstream storage |
| RGB LED | 1 (active-low, pins R=40, G=39, B=41) |
| Touch pads | 4 (pins 48, 47, 46, 45) |
| PMOD connectors | 2 half-PMOD (4 signal pins each) |
| External SDRAM | None (SPRAM only) |
| Form factor | A board that sits on top of a Raspberry Pi; it does not fit in a USB port |

Source: [kosagi_fomu_evt.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py), [Fomu Hardware repo](https://github.com/im-tomu/fomu-hardware)

## USB Interface

The EVT's USB connector is cabled to a USB port (at welland, the Raspberry Pi's, through an inline OpenVizsla; see below), and the board implements a full USB 1.1 Full Speed device using the ValentyUSB soft core on the iCE40UP5K. No external USB PHY is needed: the core drives USB D+ and D- from two ordinary FPGA pins, 34 and 37 (`usb` in litex-boards' `kosagi_fomu_evt` platform). Two more pins each drive a 1.5K pull-up resistor: pin 35 on D+ and pin 36 on D- (R9 and R8 in the EVT schematic, [`tomu-fpga.sch`](https://github.com/im-tomu/fomu-hardware/blob/9fdebede731c1d963335d65d25c7663cb934f925/archive/evt/pcb/tomu-fpga.sch)).

| Signal | FPGA Pin | Description |
|--------|----------|-------------|
| D+ | 34 | USB data positive |
| D- | 37 | USB data negative |
| Pull-up on D+ | 35 | drives the 1.5K pull-up on D+ (`PU_CTRL_USBP`) |
| Pull-up on D- | 36 | drives the 1.5K pull-up on D- (`PU_CTRL_USBN`; the schematic: "Activate this PU to enable LS mode"). litex-boards calls it `pulldown` |

All USB pins use LVCMOS33 I/O standard.

The USB interface supports DFU (Device Firmware Upgrade) for bitstream loading, as well as acting as a CDC-ACM serial port or custom USB device depending on the loaded design.

Source: [kosagi_fomu_evt.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py); the pull-ups: the EVT schematic, [`tomu-fpga.sch`](https://github.com/im-tomu/fomu-hardware/blob/9fdebede731c1d963335d65d25c7663cb934f925/archive/evt/pcb/tomu-fpga.sch)

## Serial (UART)

The EVT board has a serial port on the Raspberry Pi's header. The check's `uart` and `flash` tests talk to their designs over it (`/dev/serial0`, [`boards/fomu.py`](../../verify/src/fpgas_online_verify/boards/fomu.py)); the Pmod tests use no serial port. USB is used only for foboot: the check waits for it there after each reset, and loads designs through it over DFU.

| Signal | FPGA Pin | I/O Standard | Notes |
|--------|----------|-------------|-------|
| RX | 21 | LVCMOS33 | |
| TX | 13 | LVCMOS33 | Has PULLUP |

Source: [kosagi_fomu_evt.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py)

## SPI Flash

The Fomu stores its bitstream in an external SPI flash. The iCE40UP5K loads the bitstream from flash automatically on power-up.

| Signal | FPGA Pin | I/O Standard |
|--------|----------|-------------|
| CS_N | 16 | LVCMOS33 |
| CLK | 15 | LVCMOS33 |
| MOSI (DQ0) | 14 | LVCMOS33 |
| MISO (DQ1) | 17 | LVCMOS33 |
| WP (DQ2) | 18 | LVCMOS33 |
| HOLD (DQ3) | 19 | LVCMOS33 |

Quad SPI (4x) mode is supported.

Source: [kosagi_fomu_evt.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py)

## RGB LED

The Fomu has a single RGB LED driven by the iCE40UP5K's internal LED driver IP, the `SB_RGBA_DRV` primitive (as foboot drives it: `hw/rtl/sbled.py`).

| Color | FPGA Pin | Active |
|-------|----------|--------|
| Red | 40 | Low |
| Green | 39 | Low |
| Blue | 41 | Low |

The `user_led_n` signal (active-low) is on pin 41 (blue).

## Touch Pads

The EVT board has 4 capacitive touch pads that can be used as user inputs.

| Pad | FPGA Pin |
|-----|----------|
| Touch 0 | 48 |
| Touch 1 | 47 |
| Touch 2 | 46 |
| Touch 3 | 45 |

These are directly connected to FPGA I/O pins. Capacitive touch sensing is implemented in the FPGA fabric.

## Buttons

Two active-low buttons:

| Button | FPGA Pin | I/O Standard |
|--------|----------|-------------|
| BTN0 | 42 | LVCMOS33 |
| BTN1 | 38 | LVCMOS33 |

## PMOD Connectors

The EVT board has two half-PMOD connectors (4 signal pins each: a standard 6-pin PMOD, with 4 signals, GND and VCC).

### PMODA_N

| Index | FPGA Pin |
|-------|----------|
| 0 | 28 |
| 1 | 27 |
| 2 | 26 |
| 3 | 23 |

### PMODB_N

| Index | FPGA Pin |
|-------|----------|
| 0 | 48 |
| 1 | 47 |
| 2 | 46 |
| 3 | 45 |

Note: PMODB_N shares pins with the touch pads.

Source: [kosagi_fomu_evt.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py)

## I2C

| Signal | FPGA Pin | I/O Standard |
|--------|----------|-------------|
| SCL | 12 | LVCMOS18 |
| SDA | 20 | LVCMOS18 |

Note the I2C interface uses LVCMOS18 (1.8V) rather than the 3.3V used by other I/O.

## Debug Header

| Index | FPGA Pin |
|-------|----------|
| 0 | 20 |
| 1 | 12 |
| 2 | 11 |
| 3 | 25 |
| 4 | 10 |
| 5 | 9 |

## Programming

### USB DFU (primary method)

The Fomu is programmed via USB using the DFU (Device Firmware Upgrade) protocol. The `dfu-util` tool is used:

```bash
# List connected DFU devices
dfu-util -l

# Program a bitstream
dfu-util -D design.dfu

# Program with explicit device selection
dfu-util -d 1209:5bf0 -D design.dfu
```

The DFU bootloader (foboot) resides in the SPI flash. It starts at every power-up and every reset, also with a design in the flash's user image, and provides a USB DFU interface (`1209:5bf0`); the check resets the board into it before its tests, again before each test after the first that loaded a design (a design replaces foboot with one that has no USB), and once more at the end, and each time waits for it on USB ([`boards/fomu.py`](../../verify/src/fpgas_online_verify/boards/fomu.py)).

### IceStorm Programmer (iceprog)

For direct SPI flash programming (requires an external SPI programmer):

```bash
iceprog design.bin
```

Source: [Fomu Workshop](https://workshop.fomu.im)

## Test Infrastructure Hosts
Which host carries the Fomu EVT is in the site records [site-welland.md](site-welland.md) and [site-ps1.md](site-ps1.md); each site lists its live boards at [welland.fpgas.online/fpgas](https://welland.fpgas.online/fpgas/) and [ps1.fpgas.online/fpgas](https://ps1.fpgas.online/fpgas/). An [OpenVizsla](https://github.com/openvizsla/ov_ftdi) OV3 USB protocol analyser (`1d50:607c`, serial
OV100662) sits inline on the Fomu's USB, to debug the Fomu's USB stack (DFU programming, CDC-ACM serial, custom
USB protocols) without changing the FPGA design or host software. The check names it as a debug tool, not a
board.

## LiteX Integration

| Property | Value |
|----------|-------|
| Platform module | `litex_boards.platforms.kosagi_fomu_evt` |
| Target module | `litex_boards.targets.kosagi_fomu` |
| Default clock | `clk48` (48 MHz, pin 44) |
| Programmer | IceStorm (`iceprog`) |
| Toolchain | Yosys + nextpnr-ice40 (open source, IceStorm flow) |

Source: [kosagi_fomu_evt.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py)

## References

- LiteX platform file: <https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_fomu_evt.py>
- Fomu Workshop (getting started guide): <https://workshop.fomu.im>
- Fomu hardware design files: <https://github.com/im-tomu/fomu-hardware>
- Crowd Supply campaign: <https://www.crowdsupply.com/sutajio-kosagi/fomu>
