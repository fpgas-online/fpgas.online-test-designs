# Ethernet Test

## Purpose

Verify Ethernet connectivity between the FPGA and the network. This test sends ARP requests and pings to the design, and checks that the ARP replies come from its own MAC address — establishing that the FPGA's Ethernet MAC and PHY are functional and the board can participate on the network.

## Target Boards

| Board | PHY Chip | Interface | Speed | Status |
|-------|----------|-----------|-------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | TI DP83848J | MII (4-bit) | 100 Mbps | Active |
| [Kosagi NeTV2](../hardware/netv2.md) (RPi5) | RMII PHY | RMII (2-bit) | 100 Mbps | Active |

### NeTV2 Network Independence

The NeTV2's FPGA Ethernet interface is independent of the Raspberry Pi's own Ethernet. The FPGA has its own RMII PHY with a separate RJ45 jack (or connection to a switch). The RPi communicates with the FPGA's Ethernet over the local network, not through an internal bus.

- RMII reference clock pin: D17
- RMII data bus: 2-bit

This means testing requires either:
- A separate Ethernet cable from the FPGA to the same switch/network as the RPi, or
- A direct Ethernet cable between the RPi and FPGA (requires static IP configuration on both ends)

## Prerequisites

- FPGA programmed with Ethernet test bitstream (LiteX SoC with LiteEth)
- Ethernet cable connected to the FPGA board's RJ45 jack
- Network connectivity between host and FPGA (same subnet)
- The board's UART reaches the host

## How It Works

### Step 1: FPGA Design with LiteEth

The FPGA is loaded with a LiteX SoC that includes the LiteEth core, providing:

- Ethernet MAC (Media Access Controller)
- PHY interface matching the board's hardware (MII, RMII, or RGMII)
- IP/UDP/ARP stack (built into LiteX BIOS)

Source: [LiteEth library](https://github.com/enjoy-digital/liteeth)

### Step 2: Is it this design?

The host script gets the LiteX BIOS prompt over the UART and asks for the design's identity. It must be the Ethernet test design for this board. Nothing is done to the network before that.

### Step 3: Link

The script gives the Pi's free USB Ethernet adapter the address 192.168.1.100/24, then waits up to 60 s for a link. Some adapters take many seconds.

### Step 4: ARP

The script sends ARP requests for the FPGA's address, 192.168.1.50. Every reply must come from the BIOS's MAC address, `10:e2:d5:00:00:00`. A reply from any other means something else on the link has that address.

### Step 5: Ping

The script sends 10 pings. At least 2 must be answered: the BIOS takes one packet at a time and can miss about half of them.

## Pass/Fail Criteria

| Criterion | Pass | Fail |
|-----------|------|------|
| Identity | The Ethernet test design for this board | No prompt, another design, or another board's |
| Link | Up within 60 s | No link: ARP and ping are then not tried |
| ARP | Answered by `10:e2:d5:00:00:00` | No reply, or a reply from another address |
| Ping | At least 2 of 10 answered | Fewer |

## LiteX Ethernet Configuration

### Build Flags

| Flag | Purpose |
|------|---------|
| `--with-ethernet` | Adds Ethernet with CPU access (for BIOS networking) |
| `--with-etherbone` | Adds Ethernet-to-Wishbone bridge (for host-side register access) |

### Default Network Configuration

| Parameter | Default Value |
|-----------|---------------|
| FPGA IP address | `192.168.1.50` (LiteX BIOS default) |
| Host IP address | `192.168.1.100` (expected TFTP server) |
| MAC address prefix | `0x10e2d5xxxxxx` (LiteX default range) |
| Subnet mask | `255.255.255.0` |

The IP addresses are configurable at build time via the `--eth-ip` and `--remote-ip` LiteX build flags. The MAC address uses a LiteX default prefix (`10:e2:d5:xx:xx:xx`).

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
| PHY address | Board-dependent (typically 0 or 1) |
| Reference | [DP83848J datasheet](https://www.ti.com/product/DP83848J) |

Source: [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)

### NeTV2 — RMII Interface

| Parameter | Value |
|-----------|-------|
| Interface | RMII (Reduced MII) |
| Data width | 2-bit TX, 2-bit RX |
| Reference clock pin | D17 |
| Speed | 100 Mbps |
| Network | Independent of RPi Ethernet — requires separate cable/switch |

Source: [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)

### ButterStick — RGMII Interface (Planned)

| Parameter | Value |
|-----------|-------|
| Interface | RGMII (Reduced Gigabit MII) |
| Speed | 10/100/1000 Mbps |
| Status | Planned |

## Host-Side Test Script

[`test_ethernet.py`](../../designs/ethernet-test/host/test_ethernet.py). How to run it and what it prints: [the Ethernet design's README](../../designs/ethernet-test/README.md#testing).

## References

- [LiteEth library](https://github.com/enjoy-digital/liteeth) — Ethernet MAC/PHY for LiteX
- [LiteX SoC builder](https://github.com/enjoy-digital/litex)
- [LiteX BIOS networking source](https://github.com/enjoy-digital/litex/blob/master/litex/soc/software/bios/net.c)
- [TI DP83848J datasheet](https://www.ti.com/product/DP83848J)
- [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
