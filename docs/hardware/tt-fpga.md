\[[top](./README.md)\] \[[pinmap](./tt-fpga-pin-mapping.md)\] \[[pmod standards](./pmod-tt.md)\] \[[info](https://tinytapeout.com/guides/fpga-breakout/)\] \[[platform](../../designs/_shared/tt_fpga_platform.py)\]

# TinyTapeout FPGA Demo Board

The TinyTapeout (TT) FPGA Demo Board is a development platform that combines an FPGA breakout board (Lattice iCE40UP5K) with the TinyTapeout demo PCB. The microcontroller of a version 3 demo board, which our tooling is written for, is an RP2350; a version 2 demo board has an RP2040. It allows testing TinyTapeout designs on real FPGA hardware before silicon fabrication.

## Installing the TT FPGA Packages

### What you need

- a Raspberry Pi with the Tiny Tapeout demo board on one of its USB ports
- if the Pi has a Digilent Pmod HAT: three 10-wire ribbon cables from the demo board to the HAT, six 2×5 strips of pin header, and a multimeter with a continuity buzzer. The check tests these wires. A Pi with no Pmod HAT needs none
- the fpgas.online apt repository added on the Pi ([fpgas-verify: installing it, step 1](../verify/installing.md#installing))
- a network that reaches `mith.ro`, where rpi-hwid's apt repository is, and on bookworm `deb.debian.org`

`grep VERSION_CODENAME /etc/os-release` says which release the Pi runs.

### Steps

**1.** Add [rpi-hwid](https://github.com/mithro/rpi-hwid)'s apt repository and install rpi-hwid. Without it the check cannot ask the board which Tiny Tapeout board it is, and its result is `error`.

The step is safe to run again. The `ls` line lists the key, `rpi-hwid.gpg`, about 1.2 kB (1154 bytes). If it is missing or its size is far from that, run the `curl` line again.

```bash
sudo install -d -m0755 /etc/apt/keyrings
sudo curl -fsSL --remove-on-error -o /etc/apt/keyrings/rpi-hwid.gpg https://mith.ro/rpi-hwid/rpi-hwid.gpg
echo "deb [signed-by=/etc/apt/keyrings/rpi-hwid.gpg] https://mith.ro/rpi-hwid/$(. /etc/os-release; echo $VERSION_CODENAME)/ ./" \
  | sudo tee /etc/apt/sources.list.d/rpi-hwid.list
ls -l /etc/apt/keyrings/rpi-hwid.gpg
sudo apt update
sudo apt install python3-rpi-hwid
```

**2.** Add the fpgas.online-fpga-tools repository, on every release, before step 4: only its openFPGALoader has
the `tt_fpga` board, which loads every design into the demo board's FPGA. Without it step 4 stops with an unmet
dependency on `openfpgaloader-fpgasonline`. On 32-bit Raspberry Pi OS (`ID=raspbian`) the suite is
`raspbian-<release>`. This is [fpgas-verify: installing it](../verify/installing.md#installing)'s step 2 again: if
you did that, skip this one.

The step is safe to run again. The `ls` line lists the key, `fpgas.online-fpga-tools.gpg`, about 1.2 kB (1174
bytes). If it is missing or its size is far from that, run the `curl` line again.

```bash
sudo install -d -m0755 /etc/apt/keyrings
sudo curl -fsSL --remove-on-error -o /etc/apt/keyrings/fpgas.online-fpga-tools.gpg \
  https://fpgas.online/fpgas.online-fpga-tools/fpgas.online-fpga-tools.gpg
echo "deb [signed-by=/etc/apt/keyrings/fpgas.online-fpga-tools.gpg] https://fpgas.online/fpgas.online-fpga-tools/$(. /etc/os-release; if [ "$ID" = raspbian ]; then echo "raspbian-$VERSION_CODENAME"; else echo "$VERSION_CODENAME"; fi)/ ./" \
  | sudo tee /etc/apt/sources.list.d/fpgas.online-fpga-tools.list
ls -l /etc/apt/keyrings/fpgas.online-fpga-tools.gpg
sudo apt update
```

**3.** On bookworm only, add bookworm-backports and install `mpremote` from it. On trixie step 4 installs it.
Debian's archive key is not on 32-bit Raspberry Pi OS, so the source names it. Its fingerprint is
`B8B8 0B5B 623E AB6A D877 5C45 B7C5 D7D6 3509 47F8`.

The step is safe to run again. The `ls` line lists the key, `debian-archive-key-12.asc`, about 12 kB (11861 bytes).
If it is missing or its size is far from that, run the `curl` line again.

```bash
sudo install -d -m0755 /etc/apt/keyrings
sudo curl -fsSL --remove-on-error -o /etc/apt/keyrings/debian-archive-key-12.asc \
  https://ftp-master.debian.org/keys/archive-key-12.asc
echo "deb [signed-by=/etc/apt/keyrings/debian-archive-key-12.asc] http://deb.debian.org/debian bookworm-backports main" \
  | sudo tee /etc/apt/sources.list.d/bookworm-backports.list
ls -l /etc/apt/keyrings/debian-archive-key-12.asc
sudo apt update
sudo apt install -t bookworm-backports micropython-mpremote
```

**4.** Install the TT FPGA's packages. This also turns the check at boot on (`fpgas-verify.service`). `fpgas-online-tt` is a different package: the TT site's own.

```bash
sudo apt install fpgas-online-tt-fpga
```

**5.** On a Pi with a Pmod HAT, connect the three ribbons: INPUT to JA, BIDIR to JB and OUTPUT to JC, pin 1 to pin 1 ([picture](../wiring/tt-fpga/generated/tt-fpga-pmod-cables.png)). First shut the Pi down and unplug its power, and its network cable if that powers it (PoE). Unplug the demo board's USB-C cable. Then do the steps under [Which cable goes where](../wiring/tt-fpga/generated/tt-fpga-cables.md): no ribbon may have a wire on pins 6 and 12. Plug the USB-C cable and the Pi's power back in, and wait for the Pi to start.

**6.** Check the board. Nothing is sent to the site: `--no-publish` makes sure.

```bash
sudo fpgas-tt-fpga-verify --no-publish
```

### Check

The first line of the output starts with `fpgas-verify: pass`. The board's line (two spaces in, the board's name first) ends in `pass`. So does the line of each test that ran (four spaces in, the test's name first). The `flash none: …` line is a note, not a test.

### If it fails

- The first line names the result, and the output ends with `RESULT:` and `What to do:`. [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result) says what each result means.
- [fpgas-verify: common failures](../verify/common-failures.md#common-failures) lists the messages and what to do about each.

### Next

- To run one test with its output live: install `fpgas-online-tt-fpga-debug`, then `sudo fpgas-tt-fpga-debug test uart`.
- [The TT FPGA check at boot](../verify/tt-fpga.md#the-tt-fpga-check-at-boot): what the check does, test by test.
- [TT FPGA packages](../verify/installing.md#tt-fpga-packages): what each package installs.
- [fpgas-verify: reading the result](../verify/reading-the-result.md#reading-the-result): the report, `changed` and `--update`.

## Key Specifications

| Parameter | Value |
|-----------|-------|
| FPGA | Lattice iCE40UP5K (on FPGA breakout board) |
| Logic cells | 5,280 LUT4s |
| SPRAM | 128 KB (4 x 32 KB blocks) |
| DPRAM (EBR) | 120 Kbit (30 x 4 Kbit blocks) |
| Controller | RP2350B, on the version 3 demo PCB |
| USB | USB-C (via RP2350) |
| Display | 7-segment LED display |
| DIP switches | Configuration switches |
| PMOD headers | 3 along the bottom edge, one each for `ui_in`, `uio` and `uo_out`; a second set mixes the groups into the standard SPI, I2C and UART layouts ([PMOD Headers](#pmod-headers)) |
| I/O voltage | 3.3V |

Source: [TinyTapeout PCB Specs](https://tinytapeout.com/specs/pcb/), [Tiny Tapeout's demo board](https://github.com/TinyTapeout/tt-demo-pcb#pmods), [TinyTapeout FPGA Breakout Guide](https://tinytapeout.com/guides/fpga-breakout/)

## Architecture

The TT FPGA Demo Board consists of two PCBs:

1. **TinyTapeout Demo PCB** (bottom): Contains the RP2350 microcontroller, USB-C connector, 7-segment display, DIP switches, and PMOD headers. This PCB is designed to interface with TinyTapeout ASICs but also accepts the FPGA breakout board.

2. **FPGA Breakout Board** (top): Contains the iCE40UP5K FPGA; it has no SPI flash. The demo PCB takes its breakout boards on Hirose DF12 connectors ([tt-demo-pcb README](https://github.com/TinyTapeout/tt-demo-pcb/blob/babd08059a396bb3377964a8e3c0ede340119516/README.md#removing-the-asic-breakout-board)). The FPGA breakout has the two DF12 sockets for them, a 50-pin and a 60-pin, whose pins carry the Tiny Tapeout signals `ui_in`, `uo_out`, `uio`, the clock and the reset ([its board file](https://github.com/TinyTapeout/breakout-pcb/blob/6e3725f7fc5707d0cbe7632c39b867da740d10d7/ASIC-simulator/ttdbv3-fpga-ICE40UP5k/ttdbv3-fpga-ICE40UP5k.kicad_pcb)); [`fabricfox.pcf`](https://github.com/TinyTapeout/breakout-pcb/blob/6e3725f7fc5707d0cbe7632c39b867da740d10d7/ASIC-simulator/ttdbv3-fpga-ICE40UP5k/fabricfox.pcf) maps those signals to the FPGA's pins.

```
┌──────────────────────────────┐
│    FPGA Breakout Board       │
│    (iCE40UP5K)               │
│                              │
│    ┌────────────────────┐    │
│    │  DF12 sockets down │    │
│    └────────────────────┘    │
└──────────────┬───────────────┘
               │ (plugs into)
┌──────────────┴───────────────┐
│    TinyTapeout Demo PCB      │
│                              │
│  [USB-C] [RP2350] [7-seg]   │
│  [DIP SW] [PMOD x3 + set 2]  │
└──────────────────────────────┘
```

## TinyTapeout I/O Interface

The FPGA implements a TinyTapeout-compatible interface with the following signals:

| Signal Group | Width | Direction | Description |
|-------------|-------|-----------|-------------|
| `ui_in[7:0]` | 8 bits | Input | User inputs (directly from DIP switches or RP2350) |
| `uo_out[7:0]` | 8 bits | Output | User outputs (directly to 7-segment display or RP2350) |
| `uio[7:0]` | 8 bits | Bidirectional | User bidirectional I/O |
| `clk` | 1 bit | Input | Clock |
| `rst_n` | 1 bit | Input | Active-low reset |

A Tiny Tapeout design also has an `ena` input, which goes high when the design is enabled. The FPGA breakout has no pin for it: [`fabricfox.pcf`](https://github.com/TinyTapeout/breakout-pcb/blob/6e3725f7fc5707d0cbe7632c39b867da740d10d7/ASIC-simulator/ttdbv3-fpga-ICE40UP5k/fabricfox.pcf) maps only `clk`, `intclk`, `rst_n`, `rgb`, `ui_in`, `uio` and `uo_out`.

Sources: the ports of a Tiny Tapeout design ([Tiny Tapeout: important HDL rules](https://tinytapeout.com/hdl/important/)), the DIP switches, 7-segment display and RP2 that drive and read them ([tt-demo-pcb README](https://github.com/TinyTapeout/tt-demo-pcb/blob/babd08059a396bb3377964a8e3c0ede340119516/README.md)), and the breakout's pin map ([`fabricfox.pcf`](https://github.com/TinyTapeout/breakout-pcb/blob/6e3725f7fc5707d0cbe7632c39b867da740d10d7/ASIC-simulator/ttdbv3-fpga-ICE40UP5k/fabricfox.pcf)).

## Serial Interface

The TT FPGA board supports UART communication through the TinyTapeout I/O pins. Two serial pin configurations are available:

### Option 1 (Default TT UART)

| Signal | TT Pin | Direction (FPGA perspective) |
|--------|--------|------------------------------|
| RX | ui_in[3] | Input |
| TX | uo_out[4] | Output |

### Option 2 (Alternate)

| Signal | TT Pin | Direction (FPGA perspective) |
|--------|--------|------------------------------|
| RX | ui_in[1] | Input |
| TX | uo_out[0] | Output |

Both options are Tiny Tapeout's ([pinouts](https://tinytapeout.com/specs/pinouts/), "UART to USB"). The
fpgas.online designs use option 1 (`docs/wiring/tt-fpga/wiring.toml`).

The RP2350 on the demo PCB can act as a USB-to-UART bridge between the USB-C port and the FPGA's UART pins. For option 1
it sends on its GPIO20 (`ui_in[3]`) and receives on its GPIO37 (`uo_out[4]`), at 115200 baud
([`tt_test_wrapper.py`](../../designs/_host/tt_test_wrapper.py)).

Source: [TinyTapeout PCB Specs](https://tinytapeout.com/specs/pcb/)

## PMOD Headers

The demo PCB has two sets of PMOD headers, following the Digilent specification. Three along the bottom edge carry `ui_in`, `uio` and `uo_out`, one group each. The second set mixes the groups into the standard SPI, I2C and UART layouts ([Tiny Tapeout's demo board](https://github.com/TinyTapeout/tt-demo-pcb#pmods)). Each header:

- is a 12-pin connector (8 signal + 2 GND + 2 VCC)
- has 3.3 V signals
- reaches the FPGA breakout board through the demo PCB

The three along the bottom edge are the ones wired to the Raspberry Pi's Pmod HAT. [tt-fpga-cables.md](../wiring/tt-fpga/generated/tt-fpga-cables.md) says which header is cabled to which of its ports.

Source: [TinyTapeout PCB Specs](https://tinytapeout.com/specs/pcb/)

## Clock

The RP2350 generates a 50 MHz clock via PWM on GPIO16 (`RP_PROJCLK`). The
iCE40UP5K's internal PLL divides this down to a 12 MHz system clock for
LiteX SoC designs (see `designs/_shared/tt_fpga_crg.py`).

## 7-Segment Display

The demo PCB includes a 7-segment LED display connected to the `uo_out` pins. This provides immediate visual feedback from the FPGA design:

| Segment | TT Output Pin |
|---------|--------------|
| a | uo_out[0] |
| b | uo_out[1] |
| c | uo_out[2] |
| d | uo_out[3] |
| e | uo_out[4] |
| f | uo_out[5] |
| g | uo_out[6] |
| dp | uo_out[7] |

Source: [TinyTapeout PCB Specs](https://tinytapeout.com/specs/pcb/)

## DIP Switches

The demo PCB has DIP switches connected to the `ui_in` pins, allowing manual input to the FPGA design during development and testing.

## Programming

The RP2350 programs the iCE40UP5K over SPI, driven by `openFPGALoader`'s `tt_fpga` board (our build: the
`openfpgaloader-fpgasonline` packages of
[fpgas.online-fpga-tools](https://github.com/fpgas-online/fpgas.online-fpga-tools)).

```bash
openFPGALoader -b tt_fpga -d /dev/ttyACM0 bitstream.bin
```

**Programming workflow:**

1. openFPGALoader enters the RP2350's MicroPython raw REPL and streams the bitstream to it, in RAM.
   **Nothing is written to the demo board's filesystem**: no file is copied to it and no directory is made on it.
2. The RP2350:
   - Asserts `CRESET` (GPIO1) to reset the FPGA
   - Transfers the bitstream over SPI (SCK=GPIO6, MOSI=GPIO3, SS=GPIO5)
   - Releases `CRESET` with a pull-up (`CDONE` is not read, [fpga-tools #17](https://github.com/fpgas-online/fpgas.online-fpga-tools/issues/17): the tests that follow are what show the design is running)
   - Starts the 50 MHz clock on GPIO16
   - Leaves the SPI pins and every `ui_in`, `uo_out` and `uio` pin (GPIO17-40) high-impedance, so the Pi can
     drive and read them through the Pmod HAT
3. openFPGALoader exits non-zero when any of that failed, and prints `SRAM programming complete` when it all
   succeeded. A load takes about 20 s for the 104090-byte bitstreams
   ([fpga-tools #16](https://github.com/fpgas-online/fpgas.online-fpga-tools/issues/16)).

**No SPI flash:** the breakout has no flash. In its published design
([TinyTapeout/breakout-pcb, `ASIC-simulator/ttdbv3-fpga-ICE40UP5k`](https://github.com/TinyTapeout/breakout-pcb/tree/6e3725f7fc5707d0cbe7632c39b867da740d10d7/ASIC-simulator/ttdbv3-fpga-ICE40UP5k),
checked 2026-10-04) the iCE40's configuration SPI (SPI_SS=pin 16, SPI_SCK=pin 15,
SPI_SO=pin 14, SPI_SI=pin 17) goes only to the demo board's microcontroller, which
loads the bitstream at every power-up. So there is no SPI Flash ID test for
this board ([fpgas.online-test-designs issue 52: the TT FPGA flash test read JEDEC ID 0x000000 on every
board](https://github.com/fpgas-online/fpgas.online-test-designs/issues/52)).

## LiteX Integration

| Property | Value |
|----------|-------|
| FPGA | iCE40UP5K (same as Fomu) |
| Toolchain | Yosys + nextpnr-ice40 (open source, IceStorm flow) |

The TT FPGA board does not have a dedicated LiteX platform file in litex-boards. Designs target the iCE40UP5K with a custom pin constraint file matching the TinyTapeout I/O interface.

## Deployment

Which hosts carry a TT FPGA demo board is in the site records [site-welland.md](site-welland.md) and [site-ps1.md](site-ps1.md); each site lists its live boards at [welland.fpgas.online/fpgas](https://welland.fpgas.online/fpgas/) and [ps1.fpgas.online/fpgas](https://ps1.fpgas.online/fpgas/). The public boards are on [tinytapeout.fpgas.online](https://tinytapeout.fpgas.online).

Each RPi connects to a TT FPGA board via USB-C, has a Digilent Pmod HAT for
GPIO-level control of the TT I/O pins, and an ov5647 camera publishing a live
feed of the board. RPis are powered and networked through PoE switches at
each site. Each board's `status.json` (e.g.
`https://tinytapeout.fpgas.online/board/fpga-1/status.json`) reports the Pi
daemon's `/health` plus `reachable`, and is the quickest liveness check.

**Board firmware:** a Tiny Tapeout SDK release (the stock `ttdbv3` build stalls at boot). Which release a board
runs is not written here, because it changes: the boot check prints it as its `SDK release:` line, and its `sdk`
test fails a combination not recorded as supported ([the `sdk` test](../verify/tt-fpga.md#the-sdk-test) has the
table). With a supported release the
SDK's `tt` object comes up as `Shuttle FPGA` and the Commander connects.

**USB device:** `/dev/ttyACM0` (VID:PID `2e8a:0005` — MicroPython Board in FS
mode), with a udev symlink **`/dev/ttboard`** that the Pi daemon opens.

**The serial port has a permanent owner.** Every TT host runs the
[`fpgas-tt`](https://github.com/fpgas-online/fpgas.online-tt) daemon
(package `fpgas-online-tt`: `dpkg-query -W fpgas-online-tt` on the host gives the version it runs), which holds
`/dev/ttboard` open at 115200 baud and fans it out as a WebSocket on port 8765
(`WS /serial`, `GET /health`). At welland each board host is on its own VLAN, so the daemon's port is reachable only from the host itself and the gateway. Verified 2026-09-03: `fuser /dev/ttyACM0` shows the daemon's
python3 process on all ten TT hosts. Consequences for this repo's tooling:

- The daemon opens the port without a lock, so `mpremote` or `openFPGALoader`
  can open `/dev/ttyACM0` while it runs, and the two then split the incoming bytes between them.
  So stop it first (`sudo systemctl stop fpgas-tt`) and start it again
  afterwards, or drive the board through the daemon's `/serial` socket.
- The bitstream-loading and design-listing features live in the daemon
  (`/designs`, `/bitstream`, demos via the `fpgas-online-tt-demos` package),
  which is what the public site uses.

| Site    | Gateway                               | Network       |
|---------|---------------------------------------|---------------|
| Welland | [welland.fpgas.online](https://welland.fpgas.online) / [tinytapeout.fpgas.online](https://tinytapeout.fpgas.online) (10.21.0.1) | 10.21.0.0/16, one VLAN per switch port: Pi = `10.21.<switch>.<port>` |
| PS1     | [ps1.fpgas.online](https://ps1.fpgas.online) (10.21.0.1)         | 10.21.0.0/24 |

See the [deployment checklist](deployment-checklist.md) for the steps
to bring up the PS1 boards.

## Test Infrastructure

The RP2350 provides bitstream loading, clock generation, and USB-to-UART
bridging. `openFPGALoader -b tt_fpga` loads every design. One host-side wrapper,
[`tt_test_wrapper.py`](../../designs/_host/tt_test_wrapper.py), loads the design and runs the UART test through
the RP2350's bridge (a PTY); the check runs it for every test whose `runner` is `tt-bridge`
([`testbench.py`](../../verify/src/fpgas_online_verify/testbench.py)). The Pmod tests are run by the Pi itself,
through the Pmod HAT, after the check loads the design with `openFPGALoader -b tt_fpga`.
[`tt_pmod_wrapper.py`](../../designs/_host/tt_pmod_wrapper.py) is still in the repository, but no check or tool runs it (only its unit test).

### Available Tests

| Test           | Design                                         | Run by                                                          | What it verifies                     |
|----------------|------------------------------------------------|-----------------------------------------------------------------|--------------------------------------|
| UART echo      | [`designs/uart/`](../../designs/uart/)                   | [`tt_test_wrapper.py`](../../designs/_host/tt_test_wrapper.py)  | Serial TX/RX via RP2350 bridge       |
| PMOD loopback  | [`designs/pmod-loopback/`](../../designs/pmod-loopback/) | the Pi, after `openFPGALoader -b tt_fpga`                       | GPIO inversion across wired pin pairs |
| PMOD pin ID    | [`designs/pmod-pin-id/`](../../designs/pmod-pin-id/)     | the Pi, after `openFPGALoader -b tt_fpga`                       | UART TX on each GPIO pin             |

Each design's `tt_fpga_platform.bin` is a build output, not in the repository: CI builds it, and
`fpgas-online-tt-fpga-bitstreams` installs it.

### Test Execution

Tests are orchestrated by [`verify_hardware.py`](../../verify_hardware.py), which uploads
`tt_test_wrapper.py` and the bitstreams to the RPi, then runs the appropriate test:

```bash
uv run python verify_hardware.py --board tt --host <host>   # a name in verify_hardware.py's HOSTS table
```

`verify_hardware.py`'s `HOSTS` table names these boards by old host names and addresses that the site does not
use ([fpgas.online-test-designs issue 17: verify_hardware.py still uses the old Welland host names and
addresses](https://github.com/fpgas-online/fpgas.online-test-designs/issues/17)). The
`fpgas-tt` daemon must be stopped before the wrapper can open the serial port
(see [Deployment](#deployment)).

## Known Workarounds

### The SDK's pin map

The SDK on the RP2350 demo board (3.x) uses the TTDBv3 pin map (`GPIOMap = GPIOMapTTDBv3` in
`src/ttboard/pins/gpio_map.py` of TinyTapeout/tt-micropython-firmware v3.1.1), and its `pin_indices()`
(`src/ttboard/fpga/fabricfoxv2.py`) gives the right configuration pins, the ones below. `GPIOMapTT04` was the
default only in the RP2040 SDK, up to v2.0.4. The `fpgas-tt` daemon loads bitstreams through the SDK's `fabricfoxv2.spi_transferPIO`, which takes its pins from that map. Our other tools keep pin tables of their own: The configuration pins (SPI: SCK=6, MOSI=3,
SS=5, CRESET=1) are in openFPGALoader's `tt_fpga` loader, as the fpgas.online build has it
(`src/ttMicropython.cpp`, branch `fpgas-online/v1.2.0` of mithro/openFPGALoader, the commit
fpgas.online-fpga-tools' `upstreams.toml` pins). The UART pins (TX=GPIO20, RX=GPIO37) are in
[`tt_test_wrapper.py`](../../designs/_host/tt_test_wrapper.py).

### The SDK's main.py

The board's `main.py` is the Tiny Tapeout SDK's. It builds the `tt` object when the board starts
(`DemoboardDetect.probe()`, `DemoBoard.get()`), and that start-up state is what everything else relies on:
`rpi-hwid tinytapeout` reads it to say what the board is (it reads only what the SDK built; it does not start
the SDK), and the public site and the `fpgas-tt` daemon expect the SDK to be there.

**Nothing replaces `main.py`.** Until 2026-10, `tt_test_wrapper.py` overwrote it with a no-op ("TT FPGA board
ready") after every load, as a workaround for the stock `ttdbv3` firmware hanging in `DemoBoard()`.
SDK 3.1.0 boots cleanly, and with the no-op the SDK never started, so the boot check could not identify the
board ([fpgas.online-test-designs issue 117: the boot check replaced the Tiny Tapeout demo board's main.py with a
no-op](https://github.com/fpgas-online/fpgas.online-test-designs/issues/117)). The wrapper no longer
touches it.

The boot check starts the SDK before it asks who the board is: `tt_sdk_start.py` soft-resets the board from the
friendly REPL, which runs `main.py`, and waits for the SDK's last boot line (`tt.sdk_version=...`; a 1.x
release, which a TT03p5 board runs, has no such line and is recognised by its `TT SDK v1...` line once it is
back at the prompt). This is
needed even with the right `main.py`: a soft reset from the raw REPL, which is what `mpremote` does, does not
run `main.py`, so after any load the `tt` object is gone until the next start. A board whose `main.py` does not
start the SDK fails the check with that reason.

**A visitor can change the board; the check says so.** The Commander on tinytapeout.fpgas.online gives every
visitor the board's Python prompt, and with it the board's files (Tim, 2026-10-05: the prompt stays). So the
boot check first reads the SHA-256 of the board's `main.py` (`tt_main_py.py`) and compares it with the one
recorded for the SDK release the board runs: a `main.py` that was replaced or edited is an `error` with that
reason, not a pass. Every release from 1.0.0 to 3.1.1 is recorded (the releases demo boards with a Tiny
Tapeout chip run are among them: 1.2.x and 2.0.x); a board on a release with no recorded `main.py` fails the
same way until the release is added to `tt_main_py.py`.

**No code of ours writes to a demo board.** The boot check and the debug tools change no file on it: not
`main.py`, and no bitstream (see [Programming](#programming)); `tests/test_tt_host_scripts.py` holds every
string the host scripts send to a board, or give to `mpremote`, to that. The one file that does change is not
ours: the SDK's own `main.py` rewrites its `boot.log` every time it starts, at power-on and at the check's
soft reset alike. A board whose `main.py` was overwritten before this change keeps failing its check, with the reason, until
the SDK's own `main.py` (`src/main.py` of the SDK release the board runs) has been put back on it by hand. That
is a deliberate one-off per board, not something the tooling does.

Boards the old loader ran on still hold a `/bitstreams/custom.bin`: the last test bitstream it copied there.
The SDK lists any `*.bin` in `/bitstreams` as a project
([Tiny Tapeout's FPGA breakout guide](https://tinytapeout.com/guides/fpga-breakout/)), so it shows as one.
Nothing of ours reads it or removes it, and it is not the design the check loads.

After a check the board is at the raw-REPL's state again (the loads soft-reset it from the raw REPL), so the
`tt` object is gone until the next friendly-REPL soft reset: the Commander makes one when it connects.

If a board does hang in `DemoBoard()` (the stock `ttdbv3` build does), a power cycle of its Pi resets it; the
RP2's mass-storage bootloader path stalls on Pi 3B+ hosts, so reflashing from a Pi 3B+ needs the PICOBOOT path
rather than MSC.

<a id="rp2040-pwm-first-call-bug"></a>

### RP2350 PWM first-call bug

The first `PWM()` call on GPIO16 produces a stuck-HIGH output instead of
oscillation. **Workaround:** deinit and recreate the PWM object:

```python
clk = PWM(Pin(16))
clk.deinit()
utime.sleep_ms(1)
clk = PWM(Pin(16))  # Second call oscillates correctly
```

### SPI kernel module conflict

RPi GPIO7-11 overlap with the SPI0 bus and conflict with PMOD HAT pins
(JA/JB pins 2-4). **Workaround:** unload `spidev` and `spi_bcm2835`
kernel modules before running PMOD tests.

## References

- TinyTapeout Demo PCB design: <https://github.com/TinyTapeout/tt-demo-pcb>
- TinyTapeout PCB specifications: <https://tinytapeout.com/specs/pcb/>
- TinyTapeout FPGA Breakout Guide: <https://tinytapeout.com/guides/fpga-breakout/>
- TT FPGA Demo repository: <https://github.com/efabless/tt-fpga-demo>
- TinyTapeout main site: <https://tinytapeout.com>
