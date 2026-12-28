# verify_hardware.py — How the Hardware Verification Script Works

`verify_hardware.py` is the central test orchestrator. It uploads bitstreams and test scripts to remote Raspberry Pi boards, programs FPGAs, runs tests, and reports results. Every test follows the same sequence but with board-specific adaptations for how the FPGA connects to the RPi.

## Overview

```
Local machine                    RPi host                      FPGA board
─────────────                    ────────                      ──────────
verify_hardware.py
  │
  ├── ssh_upload(bitstream) ──────> <home>/uart_arty.bit
  ├── ssh_upload(test_script) ───> <home>/test_uart.py
  ├── ssh_run(pre_test) ─────────> stop serial-getty, kill interfering processes
  ├── ssh_run(program_cmd) ──────> openFPGALoader ─────────────> FPGA configured
  └── ssh_run(test_cmd) ─────────> python3 test_uart.py ──────> UART echo test
                                       │
                                       └── "RESULT: PASS" or "RESULT: FAIL"
```

`<home>` is the login user's home on the RPi host (`remote_home()`): `/root` for a root login, `/home/<user>` otherwise.

## Network Topology

There are two types of SSH connections:

**Gateway hosts**: RPis on a private network (`<the site's private range>`) behind a site
gateway (`GATEWAYS`). Every command is one OpenSSH hop through the gateway
with `ProxyJump`, so there is no nested quoting:

```
local ──ssh -o ProxyJump=pi@tweed.welland.mithis.com──> <user>@<a Pi's address> 'sudo -n sh -c ...'
```

- The gateway login is the restricted `pi` jump account (rbash, only `ssh`
  and `ssh-keyscan`, an sshd `ForceCommand` wrapper, no sudo), managed by
  fpgas.online-infra `roles/jump`. It only provides the TCP forward; the
  Pi authenticates your own key.
  `tweed.welland.mithis.com` resolves to `<the gateway's WireGuard address>` over WireGuard and to
  tweed's public IPv6.
- Each host entry names its **login user** (`user`, default `root`). The
  Welland Acorn Pi 5s only allow `pi` (pubkey) with passwordless sudo, so
  `_build_ssh_cmd(..., as_root=True)` wraps the command in
  `sudo -n sh -c '<cmd>'`. Uploads run as the login user (`as_root=False`).
- Remote paths are absolute in the login user's home (`remote_home()`):
  `/home/pi/pin-id_acorn.bit`, not `~/...`, because under sudo `~` would
  resolve to `/root`.
- Only the six Welland Acorn hosts (`welland-sw2-p29` … `p48`, i.e.
  `10.21.2.<port>` under the [VLAN-per-port scheme](hardware/site-welland.md))
  have current addresses. The Arty/NeTV2/Fomu/TT entries carry flat
  `10.21.0.1NN` addresses that Welland does not use
  ([fpgas.online-test-designs issue 17: verify_hardware.py still uses the old Welland host names and
  addresses](https://github.com/fpgas-online/fpgas.online-test-designs/issues/17)).

**Direct-SSH hosts** (rpi5-netv2, rpi3-netv2): reachable directly by
hostname; the login user is part of `target`.

Use `--dry-run` to print the exact argv for every selected test before
touching hardware.

Run **one `verify_hardware.py` at a time**. Two instances going through the
same jump host concurrently get spurious "Host … is unreachable" and rc 255
failures; the same boards pass when run sequentially.

## Host and Board Definitions

The `HOSTS` dict maps host names to their properties:

```python
"<host>": {"ssh_type": "gateway", "gateway": "<site>", "target": "<address>", "board": "tt"}
"rpi5-netv2": {"ssh_type": "direct", "target": "tim@rpi5-netv2...", "board": "netv2",
               "variant": "a7-100", "serial_port": "/dev/ttyAMA0"}
```

- **`board`**: Which FPGA board is attached (arty, fomu, tt, netv2, acorn).
- **`variant`**: The FPGA variant. A NeTV2 comes with two FPGAs (`a7-35` or `a7-100`), and `generate_tests()` then uploads that variant's own bitstream when CI built one. The Acorn hosts carry a variant too (`cle-215+`).
- **`serial_port`** (NeTV2 only): Host-specific serial device override. On a site Pi it is `/dev/ttyAMA0` on every model: the RP1's PL011 on a Pi 5 (`dtoverlay=uart0-pi5`), and on a Pi 3B+ the PL011 that `dtoverlay=disable-bt` gives back to GPIO14/15. Only a Pi 3B+ without disable-bt has the mini UART, `/dev/ttyS0`, there ([netv2-pin-mapping.md](hardware/netv2-pin-mapping.md#serial-device-by-host)).

## Test Generation

`generate_tests()` creates the cross-product of DESIGNS x HOSTS. For each combination where the host's board type matches a board entry in the design, it creates a test case with:

1. **Artifact path**: The CI-built bitstream to upload. For NeTV2, variant-specific artifacts are preferred (e.g., `uart-test-netv2-a7-100t/kosagi_netv2.bit` over `uart-test-netv2/kosagi_netv2.bit`) so each host gets the bitstream matching its FPGA.

2. **Serial port override**: If the host defines `serial_port`, any `--port /dev/xxx` in the test_args is rewritten to match. This handles RPi 3 vs RPi 5 UART device differences for the same board type.

3. **Programming command**: the first of the design's own `program_cmd` for that board (the TT PMOD loopback has one), `HOST_PROGRAM_CMD[host_name]`, and `PROGRAM_CMD[board]`. A NeTV2 has no `PROGRAM_CMD` entry: each NeTV2 host has its own, since each Pi model drives JTAG differently.

4. **Test command**: `python3 <home>/test_<design>.py <test_args>` (`<home>` is the login user's home, `remote_home()`:
   `/root` for a root login, `/home/<user>` otherwise), with `sudo -n` in front on a direct host that does not log in as root when the design needs root.

## File Upload

`ssh_upload()` pipes file contents through SSH stdin to `cat > <remote_path>`. This avoids shell-escaping issues with file paths. The file data is read locally and sent as raw bytes.

For TT FPGA boards, `EXTRA_UPLOADS` sends an additional helper script from `designs/_host/` (`tt_test_wrapper.py`) that loads the design with `openFPGALoader -b tt_fpga` and bridges the UART.

## Pre-Test Commands

Each board config can define a `pre_test` shell command that runs on the RPi **before** FPGA programming. This is critical because the FPGA's BIOS/firmware starts executing immediately after programming, and any process holding the serial port would interfere with or corrupt the boot output.

Pre-test commands handle several board-specific issues:

**Arty PMOD**: `rmmod spidev spi_bcm2835` — The SPI kernel modules claim GPIO7-11 (which overlap with PMOD HAT port JB pins). Unloading them frees those GPIOs for the loopback test.

**Fomu UART**: `systemctl mask serial-getty@ttyAMA0; systemctl stop ...` — The `serial-getty` service runs a login console on the serial port. `stop` alone is insufficient because systemd can restart it; `mask` creates a symlink to `/dev/null` preventing restart entirely.

**NeTV2 UART**: Multiple interfering services must be killed:
- `serial-getty` — serial login console
- `netv2-status.js` — A Node.js monitoring app (managed by pm2) that continuously sends `json on` commands to the FPGA BIOS via the serial port
- `fuser -k` — Kills any remaining process holding the serial device
- `chmod 666` — After serial-getty releases the device, its permissions revert to root-only
- `pinctrl set 14 a4; pinctrl set 15 a4` — run where `pinctrl` is installed: on a Pi 5, after serial-getty stops, GPIO14/15 revert from UART function to plain GPIO mode. This command sets them back to the UART alternate function (ALT4 = TXD0/RXD0).

## FPGA Programming

Programming varies by board:

**Arty**: `openFPGALoader -b arty <bitstream>` — USB JTAG via the on-board FTDI chip.

**Fomu**: `openFPGALoader -b fomu <bitstream>` — USB DFU protocol. The Fomu EVT boots into a DFU bootloader from SPI flash. The bootloader has a ~3 minute timeout; after that it loads the user bitstream from SPI flash (which typically has no USB, making the Fomu disappear from USB). If DFU has timed out, the script tries a **PoE power cycle** (see below) to reset the Fomu back into the bootloader; that needs a PoE port recorded for the host, and no Fomu host in `HOSTS` has one.

**NeTV2 (rpi5)**: `sudo openFPGALoader -c rp1pio --pins 27:22:4:17 <bitstream>` — JTAG via the RPi 5's RP1 PIO block. The pin numbers are TDI:TDO:TCK:TMS mapped to specific GPIO pins on the 40-pin header.

**NeTV2 (rpi3)**: `sudo openocd -f alphamax-rpi.cfg -c 'init; pld load 0 <bitstream>; exit'` — JTAG via OpenOCD with BCM2835 GPIO bitbang. Uses `pld load 0` (device index 0, OpenOCD 0.10.x syntax).

**Acorn (RPi 5)**: five steps in one `sudo` command, each forced by a Pi 5
finding recorded in [acorn.md](hardware/acorn.md) and
[acorn-pcie-programming.md](hardware/acorn-pcie-programming.md):

1. `echo 1 > /sys/bus/pci/devices/0001:01:00.0/remove` — reconfiguring the
   FPGA while its PCIe endpoint is enumerated crashes the Pi 5 outright.
   Skipped if nothing is enumerated.
2. `ln -sfn /dev/gpiochip15 /dev/gpiochip0` — openFPGALoader's libgpiod
   cable opens `gpiochip0`, but on a Pi 5 the 40-pin header is the RP1's
   chip. devtmpfs, so it is redone every time.
3. `openFPGALoader --cable libgpiod --pins 10:9:11:8 <bitstream>` — bit-banged
   JTAG on the SPI0 pins, TDI:TDO:TCK:TMS; 22.6 s for the 2,281,457-byte
   release bitstream on 21 December 2026 (docs issue 254, comment 7894104201).
4. `echo 1 > /sys/bus/pci/rescan` — brings the endpoint back (the flash
   design's, or the newly loaded design's if it has PCIe). The command still
   exits with openFPGALoader's status.
5. `python3 <home>/pcie_match_mps.py 0001:01:00.0` — sets the endpoint's
   Max_Payload_Size to the root port's, which the kernel does only at boot; an
   endpoint left at 128 bytes under a 512-byte root port never gets DMA. A no-op
   when the design has no PCIe endpoint. A failure here fails the command.

**TT FPGA**: `openFPGALoader -b tt_fpga -d /dev/ttyACM0 <bitstream>` — Programming goes through the RP2350 microcontroller via USB CDC (`/dev/ttyACM0`). openFPGALoader streams the bitstream to the RP2350's MicroPython raw REPL (nothing is written to the RP2350's filesystem), which programs the iCE40 over SPI and starts the 50 MHz clock. After programming, the RP2350 releases all shared GPIO pins to high-impedance so the RPi can communicate with the FPGA directly through the PMOD HAT.

### Programming Success Detection

The script checks multiple indicators because different tools report success differently:
- `rc == 0` — Standard exit code
- `"done 1" in output` — openFPGALoader prints the FPGA's DONE status bit

### Fomu DFU Timeout Recovery

When the Fomu's DFU bootloader has timed out, programming fails. For a host with a PoE port recorded, the script then
tries the steps below. No Fomu host in `HOSTS` has one, so today the test fails instead
(`FAIL: FPGA programming failed`), and a person power-cycles the Pi by hand.

1. Detects the failure (`not programming_ok` for a Fomu board)
2. Calls `poe_reset()` to power-cycle the RPi (and the USB-powered Fomu) via SNMP-controlled PoE switch
3. Waits for the RPi to boot again (a Pi 5 needs more than 90 s; the bound is 240 s), polling with `ssh_check_connectivity()`
4. Re-uploads all files (the PXE-booted tmpfs filesystem is empty after reboot)
5. Re-runs the pre_test (serial-getty mask is lost on reboot)
6. Retries programming (the Fomu is back in DFU mode after power cycle)

## PoE Reset

`poe_reset()` power-cycles a PoE-powered RPi by writing the switch port's
`pethPsePortAdminEnable` (POWER-ETHERNET-MIB, `.1.3.6.1.2.1.105.1.1.1.3.<group>.<port>`,
1 = enable, 2 = disable) with `snmpset`, run on the site gateway because
only it can reach the switch management address. Hosts that can be cycled
carry `"poe": {"switch": "sw2", "port": N}`; `POE_SWITCHES` maps the switch
name to its address (Welland S3300: `<the switch's management address>`).

The SNMP write community is **not** in the repo. Export it as
`FPGAS_POE_COMMUNITY` (it lives in fpgas.online-infra). Without it
`poe_reset()` prints why ("power-cycle by hand") and returns `False`; the test then fails
(`FAIL: FPGA programming failed`) instead of hanging.

The sequence:
1. `snmpset ... i 2` (off) on the gateway
2. Poll `ssh_check_connectivity()` until the host is unreachable (confirms power is off)
3. `snmpset ... i 1` (on)
4. Poll `ssh_check_connectivity()` until the host responds (a Pi 5 PXE boot needs more than 90 s; the bound is 240 s)

No fixed sleeps — all waits use polling with bounded timeouts.

## TT FPGA Programming

The TT FPGA Demo Board v3 has an RP2350 microcontroller that **programs** the iCE40 FPGA by bit-banged SPI. After programming, the RP2350 releases its GPIO pins to high-impedance (input mode) so the RPi can communicate directly with the FPGA.

The RPi connects to the FPGA through the same PMOD HAT used for all other boards — PMOD cables run from the RPi's PMOD HAT to the PMOD headers on the TT Demo Board, which connect directly to iCE40 pins. The PMOD tests reach the FPGA this way, as on an Arty or a Fomu. The UART test does not: it goes through `tt_test_wrapper.py` and the RP2350's USB bridge (`/dev/ttyACM0`), as below.

### Programming Flow (`openFPGALoader -b tt_fpga`)

1. **Stream the bitstream** to the RP2350's raw REPL over USB CDC (`/dev/ttyACM0`); nothing is written to the RP2350's filesystem. `tt_test_wrapper.py` first calls `reset_rp2350()` (Ctrl-C to break any stuck MicroPython script), and retries once after a USB power cycle.
2. **Program FPGA** via MicroPython raw REPL: SPI to the iCE40, then start the 50 MHz PWM clock on GPIO16.
3. **Release RP2350 GPIOs to high-Z** — all ui_in, uo_out, and uio pins (GPIO17-40) are set to inputs with no pull. This is critical: the RP2350 shares the same physical traces as the PMOD headers. Without releasing, the RP2350's output drivers would contend with the RPi's GPIO signals coming through the PMOD HAT.

After step 3, the RPi has clean access to the FPGA through the PMOD HAT, and tests run the same way as on any other board.

### Pin Mapping: iCE40 ↔ PMOD HAT ↔ RPi GPIO

The TT Demo Board's PMOD headers carry TinyTapeout I/O signals to/from the iCE40. PMOD cables connect these to the RPi's PMOD HAT ports (JA, JB, JC), mapping each signal to a specific RPi GPIO.

The Welland hosts are cabled ui_in → HAT JA, uio → HAT JB, uo_out → HAT JC. The per-bit tables (iCE40 pin, HAT pin, RPi GPIO) are in [tt-fpga-pin-mapping.md](hardware/tt-fpga-pin-mapping.md#tinytapeout-io-signals).

The UART design uses ui_in[3] (iCE40 pin 21) for serial RX and uo_out[4] (iCE40 pin 45) for serial TX; it is reached through the RP2350's USB bridge, not the RPi GPIOs.

## Test Execution and Result Detection

The test command runs on the remote RPi via `ssh_run()` with a 180-second timeout. Both stdout and stderr are captured.

`check_test_result()` determines pass/fail by searching the last 5 lines of combined output for `RESULT: PASS` or `RESULT: FAIL`. This marker-based approach is robust against wrapper output, error messages, and other noise appearing earlier in the output. The uart, ddr, spi-flash-id and pin-id scripts print a `RESULT:` line; the others do not, and are judged by the fallback below.

Fallback: if no `RESULT:` marker is found, the script checks for plain `PASS` in the tail combined with exit code 0.

## Summary and Exit Code

After all tests complete, the script prints a summary table and exits with code 0 if all tests passed, 1 if any failed. The `--list` flag shows all generated tests without running them. Filters (`--test`, `--host`, `--board`) narrow the test set.
