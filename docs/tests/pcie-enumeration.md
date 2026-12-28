# PCIe Enumeration Test

## Purpose

Verify that the PCIe link between the NeTV2 FPGA and the Raspberry Pi 5 trains successfully, and that the FPGA's PCIe endpoint is properly enumerated by the host operating system. This test confirms the PCIe hard IP block, physical link, and Linux kernel enumeration are all working.

## Target Boards

| Board | PCIe Generation | Lane Width | Host | Status |
|-------|----------------|------------|------|--------|
| [Kosagi NeTV2](../hardware/netv2.md) | Gen2 | x1 | RPi5 only | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | Gen2 | x1 (the card is x4-capable) | RPi5 (M.2 HAT) | Active |
| [LiteFury](../hardware/acorn.md) | Gen2 | x1 (the card is x4-capable) | RPi5 / CM4 / CM5 | Active |

The Acorn and LiteFury cards have four lanes ([acorn.md](../hardware/acorn.md)), but this design requests one
(`pcie_x1`, `designs/pcie-enumeration/gateware/pcie_soc_acorn.py`), and the test expects x1: a Pi 5, CM4 or CM5
gives one lane (`EXPECTED_LINK_WIDTH` in `host/test_pcie_enumeration.py`). On a Pi 5 the Acorn sits on an M.2 HAT
([acorn.md](../hardware/acorn.md)).

### Why RPi5 Only

- **RPi3:** No accessible PCIe interface.
- **RPi4:** Has PCIe internally (used for the USB3 controller VL805) but it is not exposed for user devices.
- **RPi5:** Exposes PCIe Gen2 x1 via an FPC (Flat Printed Circuit) connector, which connects to the NeTV2's PCIe edge connector via an adapter.
  Our files name no such adapter: [netv2.md](../hardware/netv2.md) says only "Gen2 x1 via RPi5 PCIe connector".

Source: [Raspberry Pi 5 PCIe documentation](https://www.raspberrypi.com/documentation/computers/raspberry-pi-5.html)

## Prerequisites

- NeTV2 board connected to RPi5 via PCIe FPC adapter (which adapter is not in our files; see above)
- FPGA programmed with PCIe endpoint test bitstream (LiteX SoC with LitePCIe)
- RPi5 running a Linux kernel with PCIe support enabled
- Root access on RPi5 (required for `lspci`, `setpci`, and PCIe rescan)

## How It Works

### Step 1: FPGA Design with LitePCIe

The FPGA is loaded with a LiteX SoC that includes a LitePCIe endpoint:

- Uses the Xilinx 7-Series integrated hard PCIe block (no soft logic required for the PHY)
- Configured as a PCIe endpoint with vendor ID `10ee`, and a device ID that depends on the PCIe core the flow builds in: `7011` from the open-source pcie_7x core (the yosys-nextpnr and yosys-vivado flows; CI builds the NeTV2's on yosys-nextpnr), `7021` from Xilinx's IP (vivado-vivado). See [Expected Vendor/Device ID](#expected-vendordevice-id). The commands below use `7011`, the ID of the bitstream CI builds.
- Includes BARs (Base Address Registers) for host access to FPGA resources

Source: [LitePCIe library](https://github.com/enjoy-digital/litepcie)

### Step 2: PCIe Bus Rescan

After programming the FPGA (which resets the PCIe endpoint), the host must rescan the PCIe bus to detect the new device:

```bash
echo 1 | sudo tee /sys/bus/pci/rescan
```

This triggers Linux to re-enumerate all PCIe devices.

### Step 3: Device Detection

The host checks for the FPGA device using `lspci`:

```bash
sudo lspci -vvv -d 10ee:7011
```

Expected output includes:
- Device identified as a Xilinx Corporation device
- Link capabilities and status (speed, width)
- BAR allocation details
- Power management state

### Step 4: Link Verification

The host verifies PCIe link training parameters:

```bash
# Check link status register
sudo lspci -vvv -d 10ee:7011 | grep -E "LnkCap|LnkSta"
```

Expected values:
- **Link Capability:** Speed 5GT/s (Gen2), Width x1. The script prints this line but does not check it.
- **Link Status:** Speed 2.5GT/s or 5GT/s (Gen1 or Gen2), Width x1. The script checks these. When `lspci` shows neither a
  `LnkCap` nor a `LnkSta` line, it reads `current_link_speed` and `current_link_width` from sysfs instead; with a
  `LnkCap` line but no `LnkSta` line, the speed and width are unknown and the test fails.

### Step 5: BAR Verification

Confirm that every BAR `lspci` lists is allocated (a non-zero address), and that it lists at least one:

```bash
sudo lspci -vvv -d 10ee:7011 | grep "Region"
```

## Pass/Fail Criteria

These are the checks `host/test_pcie_enumeration.py` makes, in its order:

| Criterion | Pass | Fail |
|-----------|------|------|
| PCIe bus rescan | Writing `1` to `/sys/bus/pci/rescan` succeeds | It fails (for example, not root): the test stops |
| Device detection | `10ee:<device ID>` appears in `lspci` within about 4 s (20 tries, 0.2 s apart) | Device not found: the test lists every PCIe device and stops |
| Config space | `setpci` reads back the vendor ID `10ee` and the expected device ID | Either differs |
| Link speed | The Link Status speed (or sysfs's) contains `2.5` or `5` | Anything else, or none |
| Link width | `x1` (or `1`, from sysfs) | Anything else, or none |
| BAR allocation | Every region `lspci` lists has a non-zero address | Any one region unallocated, or no region listed |

The device ID is `7011` or `7021`, from the flow that built the bitstream ([Expected Vendor/Device ID](#expected-vendordevice-id)).
The script prints `=== Results: N/M passed ===`, then `PASS` and exits 0, or the failures and exits 1. A failed
rescan exits 1 after the results line alone; a failed `--program` exits 1 before it; a usage error exits 2.

## Host-Side Commands

### Full Test Sequence

```bash
# 1. Rescan PCIe bus after FPGA programming
echo 1 | sudo tee /sys/bus/pci/rescan

# 2. Check device presence
sudo lspci -d 10ee:7011
# Expected: one line for the device (the script needs only that it is there)

# 3. Detailed device info
sudo lspci -vvv -d 10ee:7011

# 4. Verify config space (the script reads VENDOR_ID and DEVICE_ID)
# Get the device's address from `lspci -D -n -d 10ee:7011` (domain included), then:
sudo setpci -s <BDF> VENDOR_ID.w   # Should return 10ee
sudo setpci -s <BDF> DEVICE_ID.w   # Should return 7011
sudo setpci -s <BDF> COMMAND.w     # Check command register (the script does not read it)

# 5. Check link status via sysfs (the script's fallback when lspci shows neither LnkCap nor LnkSta)
cat /sys/bus/pci/devices/<BDF>/current_link_speed
cat /sys/bus/pci/devices/<BDF>/current_link_width
```

`<BDF>` is the address as `lspci -D` prints it, with its domain: on a Pi 5 the PCIe slot's domain is `0001`, not
`0000` (the Acorn appears at `0001:01:00.0`, [acorn.md](../hardware/acorn.md)).

### The Script

```bash
sudo uv run python host/test_pcie_enumeration.py --flow yosys-nextpnr
sudo uv run python host/test_pcie_enumeration.py --program \
    --bitstream build/netv2-a7-35-yosys-nextpnr/gateware/kosagi_netv2.bit
```

These are the script's own usage lines. `--board` is `netv2` (the default) or `acorn`; `--program` loads the
bitstream with OpenOCD first (the NeTV2's JTAG configuration); `--skip-rescan` leaves out the rescan; `--device-id`
overrides the flow's ID. Given no `--flow`, no flow in `--bitstream`'s path and no `--device-id`, it stops with a
usage error rather than guess: `test_main_exits_with_a_usage_error_when_the_flow_is_unknown` in
`tests/test_pcie_enumeration_ids.py` runs that case. No test runs a whole pass, which needs a board.

### Expected Vendor/Device ID

| Field | Value | Meaning |
|-------|-------|---------|
| Vendor ID | `10ee` | Xilinx Corporation |
| Device ID | `7011` | the open-source pcie_7x core's `CFG_DEV_ID` default (regymm/pcie_7x `src/pcie_7x.v:11` at fbf8111): the yosys-nextpnr and yosys-vivado flows |
| Device ID | `7021` | LitePCIe's `Device_ID` for Xilinx's IP, 7020 + lanes (`litepcie/phy/s7pciephy.py` lines 556 and 577 at aceef74): the vivado-vivado flow |

`host/test_pcie_enumeration.py` picks the one to expect from `--flow`, or from the build directory in `--bitstream`'s path, or takes `--device-id`; given none of them it stops rather than guess. No NeTV2 has been read on a Pi 5 yet ([fpgas.online-test-designs issue 246: NeTV2 on a Raspberry Pi 5: run the load-and-detach procedure and confirm the PCIe endpoint](https://github.com/fpgas-online/fpgas.online-test-designs/issues/246)).

## LiteX PCIe Details

### LitePCIe Architecture

```
┌─────────────────────────────┐
│         LiteX SoC           │
│                             │
│  ┌───────────┐              │
│  │ LitePCIe  │              │
│  │ Endpoint  │              │
│  │           │              │
│  │ ┌───────┐ │  ┌────────┐  │
│  │ │ MSI   │ │  │Wishbone│  │
│  │ │       │ │  │ Bridge │  │
│  │ └───────┘ │  └────────┘  │
│  │ ┌───────┐ │              │
│  │ │ DMA   │ │              │
│  │ │ S-G   │ │              │
│  │ └───────┘ │              │
│  └─────┬─────┘              │
│        │                    │
│  ┌─────┴─────┐              │
│  │ 7-Series  │              │
│  │ Hard IP   │              │
│  │ PCIe PHY  │              │
│  └─────┬─────┘              │
└────────┼────────────────────┘
         │ PCIe x1
    ┌────┴────┐
    │  FPC    │
    │ to RPi5 │
    └─────────┘
```

### Configuration

| Parameter | Value |
|-----------|-------|
| PHY | Xilinx 7-Series integrated hard IP block |
| Max lanes | x1 (NeTV2), configurable up to x4 in LitePCIe |
| Max speed | Gen2 (5 GT/s) |
| BAR size | Configurable (default varies by design) |
| DMA | Scatter-gather DMA engine (optional) |
| Interrupts | MSI (Message Signaled Interrupts) |

Source: [LitePCIe library](https://github.com/enjoy-digital/litepcie)

### Linux Driver

LitePCIe includes a Linux kernel module that provides:

- Character device interface (`/dev/litepcie*`)
- MMAP access to FPGA BARs
- Scatter-gather DMA for high-throughput data transfer
- Interrupt handling via MSI

For this enumeration test, the kernel module is not required — the test only checks that Linux's built-in PCIe enumeration detects the device.

Source: [LitePCIe Linux driver](https://github.com/enjoy-digital/litepcie/tree/master/software/kernel)

## NeTV2 PCIe "Hax" Pins

The NeTV2 repurposes unused PCIe connector pins for additional interfaces. These auxiliary signals share the physical PCIe connector but are not part of the PCIe protocol.

Our files place only one interface on them: a secondary UART, TX on B17 (hax7) and RX on A18 (hax8), usable when
the NeTV2 is connected via PCIe ([netv2.md](../hardware/netv2.md), "Secondary UART"). JTAG and the LiteX BIOS's
UART are not on the hax pins: they come from the Pi's 40-pin GPIO header ([netv2.md](../hardware/netv2.md)).

| Signal | Purpose | Notes |
|--------|---------|-------|
| JTAG | FPGA programming | On the RPi GPIO header, not a hax pin |
| UART | Serial console | The BIOS console is on the RPi GPIO header; a secondary UART is on hax7/hax8 |
| SPI | Flash programming | Not in our files: we write the flash through JTAG |
| I2C | Auxiliary communication | Not in our files: our only NeTV2 I2C is the HDMI EDID |

The SPI and I2C rows come from this page's source below, the NeTV2 FPGA repository, which we have not checked.

Source: [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)

## References

- [LitePCIe library](https://github.com/enjoy-digital/litepcie)
- [LitePCIe Linux driver](https://github.com/enjoy-digital/litepcie/tree/master/software/kernel)
- [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)
- [Raspberry Pi 5 PCIe documentation](https://www.raspberrypi.com/documentation/computers/raspberry-pi-5.html)
- [PCI Express specification (overview)](https://pcisig.com/specifications)
- [Xilinx 7-Series Integrated Block for PCIe (PG054)](https://docs.amd.com/r/en-US/pg054-7series-pcie)
