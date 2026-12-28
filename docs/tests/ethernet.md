# Ethernet Test

## Purpose

Verify Ethernet connectivity between the FPGA and the network. This test reads the MAC address, confirms ARP responses, and validates ICMP ping — establishing that the FPGA's Ethernet MAC and PHY are functional and the board can participate on the network.

## Target Boards

| Board | PHY Chip | Interface | Speed | Status |
|-------|----------|-----------|-------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | TI DP83848J | MII (4-bit) | 100 Mbps | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | RMII PHY | RMII (2-bit) | 100 Mbps | Built; not in the boot check |

The NeTV2's ethernet design is built, but the NeTV2 boot check does not run its ethernet test yet
(`not_yet` in `verify/src/fpgas_online_verify/boards/netv2.py`;
[fpgas.online-test-designs issue 341: the NeTV2 boot check does not run its ethernet test](https://github.com/fpgas-online/fpgas.online-test-designs/issues/341)).
The Arty's boot check runs it (`boards/arty.py`).

### NeTV2 Network Independence

The NeTV2's FPGA Ethernet interface is independent of the Raspberry Pi's own Ethernet. The FPGA has its own RMII PHY with a separate RJ45 jack. The RPi reaches the FPGA's Ethernet over a cable, not through an internal bus.

- RMII reference clock pin: D17
- RMII data bus: 2-bit

The test supports one arrangement: a USB Ethernet adapter on the Pi, cabled to the FPGA's RJ45. The test gives
that adapter the address `192.168.1.100/24` itself, and sends its ARP and ping out of it. The FPGA's address,
`192.168.1.50`, is fixed in the test (`designs/ethernet-test/host/test_ethernet.py`).

The automatic search never chooses an interface the Pi itself uses (it carries the default route or an address of
its own, or is under a bridge or VLAN): a Pi 3B+'s only Ethernet port is itself on USB, and readdressing it would take the Pi's own
network away. So a cable from the FPGA to the Pi's own switch, or to the Pi's own Ethernet port, is not a setup this
test runs. With two free adapters, it refuses to guess: give `--interface`. `--interface` is not checked: naming
the Pi's own interface readdresses it and takes the Pi's network away.

## Prerequisites

- FPGA programmed with Ethernet test bitstream (LiteX SoC with LiteEth)
- Ethernet cable from the FPGA board's RJ45 jack to a USB Ethernet adapter on the Pi that the Pi does not otherwise use
- The test run as root: it readdresses the adapter and sends ARP (it asks to be rerun as root rather than calling sudo)
- `arping` installed (`iputils-arping` or `arping`)
- UART connection available for MAC address and status reporting

## How It Works

### Step 1: FPGA Design with LiteEth

The FPGA is loaded with a LiteX SoC that includes the LiteEth core, providing:

- Ethernet MAC (Media Access Controller)
- PHY interface matching the board's hardware (MII, RMII, or RGMII)
- IP/UDP/ARP stack (built into LiteX BIOS)

Source: [LiteEth library](https://github.com/enjoy-digital/liteeth)

### Step 2: The Adapter, then the MAC Address

1. The host script finds the free USB Ethernet adapter (or takes `--interface`) and gives it `192.168.1.100/24`.
2. On boot, the LiteX BIOS firmware initializes the Ethernet PHY and prints the MAC address over UART.
3. The host script reads the UART for up to 30 s, until the `litex>` prompt (or a line with `RUNTIME`), and records the MAC address it sees
   (the last one, if the output has several). A MAC outside LiteX's default range (`10:e2:d5:…`), or none at all, is printed and does not fail the test.
4. It then waits up to 60 s for the adapter to have a link. With no link it does not try ARP or ping, and says so.

### Step 3: ARP Test

1. The host sends ARP requests for the FPGA's IP address out of the adapter: `arping -c 5 -w 10 -I <adapter> 192.168.1.50`.
2. The FPGA's LiteX BIOS ARP handler responds with its MAC address.
3. The host passes this step if `arping` exits 0. If the MAC in the reply differs from the BIOS's, it prints a
   warning; that does not fail the test.

### Step 4: ICMP Ping Test

1. The host pings the FPGA's IP address out of the adapter: `ping -c 10 -W 2 -I <adapter> 192.168.1.50`.
2. The FPGA's LiteX BIOS responds to ICMP echo requests.
3. The host passes this step if at least 2 of the 10 replies arrive. The BIOS answers one packet at a time and may
   miss about half, so up to 8 may be lost. No latency is checked.

### TFTP Transfer (Not Part of the Test)

`test_ethernet.py` runs no TFTP step: its steps are the ones above. The Arty design's comment says its BIOS has
TFTP (`designs/ethernet-test/gateware/ethernet_soc_arty.py`), but no file of ours runs a TFTP transfer to it or
checks one. The old instructions are kept here; they are not checked by anything of ours:

1. The host sets up a TFTP server (or the FPGA attempts a TFTP boot).
2. A known data file is transferred via TFTP.
3. Data integrity is verified by comparing checksums.

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| MAC address | Printed if found | Never fails the test (missing or unexpected MAC is only printed) |
| Link | The adapter has a link within 60 s | No link: ARP and ping are not tried, and both count as failed |
| ARP response | `arping` exits 0 | No ARP response |
| ICMP ping | At least 2 of 10 replies | Fewer than 2 replies |

The script prints `=== Results: N/M passed ===`. A pass prints `PASS` and exits 0. A failure prints one line
starting `ETHERNET:` with the reason, and exits 1. An exit of 2 means the test could not run (for example the
adapter could not be configured, or the UART could not be opened).

## LiteX Ethernet Configuration

### Build Flags

| Flag | Purpose |
|------|---------|
| `--with-ethernet` | Adds Ethernet with CPU access (for BIOS networking) |
| `--with-etherbone` | Adds Ethernet-to-Wishbone bridge (for host-side register access) |

These are LiteX's names. Our two ethernet SoC scripts do not take them: they set `with_ethernet = True` in code
(`ethernet_soc_arty.py`, `ethernet_soc_netv2.py`), and neither has Etherbone.

### Default Network Configuration

| Parameter | Default Value |
|-----------|---------------|
| FPGA IP address | `192.168.1.50` (LiteX BIOS default) |
| Host IP address | `192.168.1.100` (the test gives it to the Pi's adapter) |
| MAC address prefix | `0x10e2d5xxxxxx` (LiteX default range) |
| Subnet mask | `255.255.255.0` |

The Arty script takes `--eth-ip` for the FPGA's address; the NeTV2 script has no such option, and neither takes
`--remote-ip`. The test's addresses are fixed (`FPGA_IP`, `HOST_IP` in `test_ethernet.py`), so a design built with
another address fails the test. The MAC address uses a LiteX default prefix (`10:e2:d5:xx:xx:xx`).

Source: [LiteX BIOS networking](https://github.com/enjoy-digital/litex/blob/master/litex/soc/software/bios/net.c)

### LiteEth Architecture

```
┌──────────────┐
│   LiteX CPU  │
│   (BIOS)     │
│      │       │
│   Wishbone   │
│      │       │
│  ┌───┴────┐  │
│  │ LiteEth│  │
│  │  MAC   │  │
│  └───┬────┘  │
│      │       │
│  ┌───┴────┐  │
│  │  PHY   │  │
│  │ (MII/  │  │
│  │ RMII/  │  │
│  │ RGMII) │  │
│  └───┬────┘  │
└──────┼───────┘
       │
   ┌───┴───┐
   │  RJ45 │
   └───────┘
```

## Board-Specific Details

### Arty A7 — MII Interface

| Parameter | Value |
|-----------|-------|
| PHY chip | TI DP83848J |
| Interface | MII (Media Independent Interface) |
| Data width | 4-bit TX, 4-bit RX |
| Speed | 10/100 Mbps |
| PHY address | Not in our files: see the DP83848J datasheet and the Arty reference manual |
| Reference | [DP83848J datasheet](https://www.ti.com/product/DP83848J) |

Source: [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)

### NeTV2 — RMII Interface

| Parameter | Value |
|-----------|-------|
| Interface | RMII (Reduced MII) |
| Data width | 2-bit TX, 2-bit RX |
| Reference clock pin | D17 |
| Speed | 100 Mbps |
| Network | Independent of RPi Ethernet — the test needs a cable to a free USB Ethernet adapter on the Pi |

Source: [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)

### ButterStick — RGMII Interface (Planned)

| Parameter | Value |
|-----------|-------|
| Interface | RGMII (Reduced Gigabit MII) |
| Speed | 10/100/1000 Mbps |
| Status | Planned |

## Host-Side Test Commands

The whole test, as the Arty's boot check runs it (`verify/src/fpgas_online_verify/boards/arty.py`; the boot check
runs as root):

```bash
python3 test_ethernet.py --board arty --uart-port <serial port>
```

`--board netv2` is accepted too. `--uart-port` defaults to `/dev/ttyUSB1` for the Arty and `/dev/ttyAMA0` for the
NeTV2; `--interface` names the adapter when there is more than one free. `tests/test_ethernet_interface.py` runs
its `main()` and each step's verdict.

Its steps, by hand:

```bash
# Read MAC address from UART output
# (parsed from LiteX BIOS boot log)

# ARP test (as the script runs it)
arping -c 5 -w 10 -I <adapter> 192.168.1.50

# ICMP ping test (as the script runs it)
ping -c 10 -W 2 -I <adapter> 192.168.1.50

# TFTP transfer (not part of the test; not checked by anything of ours)
# Start TFTP server on host, then trigger FPGA netboot via UART
```

No test of ours checks the `arping` and `ping` command lines: they are the script's own
(`test_arp` and `test_ping` in `test_ethernet.py`), which send them out of the adapter with `-I`.

## References

- [LiteEth library](https://github.com/enjoy-digital/liteeth) — Ethernet MAC/PHY for LiteX
- [LiteX SoC builder](https://github.com/enjoy-digital/litex)
- [LiteX BIOS networking source](https://github.com/enjoy-digital/litex/blob/master/litex/soc/software/bios/net.c)
- [TI DP83848J datasheet](https://www.ti.com/product/DP83848J)
- [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
