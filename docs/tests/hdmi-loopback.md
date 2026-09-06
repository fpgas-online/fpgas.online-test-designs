# HDMI Loopback Tracing Test

## Purpose

Trace and confirm which HDMI output connector of a NeTV2 is cabled to which
HDMI input connector, pair by pair, including the polarity of every TMDS
pair. The fpgas.online NeTV2 nodes have their HDMI outputs cabled back into
their HDMI inputs; this test records that cabling and catches a missing,
swapped or crossed cable.

Same approach as [PMOD Pin ID](pmod-loopback.md): every FPGA output pin
continuously "clocks out" its own name as slow UART. Here the outputs are
differential TMDS pairs, the receivers are the FPGA's own HDMI inputs, and
the raw received signal is forwarded to the RPi UART for the host to decode.

No CPU, no firmware, no HDMI source or sink equipment.

## Target Boards

| Board | Interface | Pairs | Status |
|-------|-----------|-------|--------|
| [Kosagi NeTV2](../hardware/netv2.md) | `hdmi_out 0/1` -> `hdmi_in 0/1`, report on RPi UART (E14) | 8 out, 8 in | Active |

## Prerequisites

- NeTV2 with HDMI cables from its output connector(s) to its input connector(s)
- FPGA programmed with the matching `hdmi_loopback` bitstream
- RPi serial port `/dev/ttyAMA0` free (stop `serial-getty@ttyAMA0`, pm2/netv2-status on the stock image)
- `python3-serial` (pyserial) on the RPi

## How It Works

### Architecture

```
 ┌─────────────────────────────── FPGA ───────────────────────────────┐
 │  8x UART TX identifier ──OBUFDS──> HDMI out pair  ═══cable═══╗      │
 │        ("W19\r\n" @1200 baud)                                ║      │
 │                                                              ▼      │
 │  RPi UART TX (E14) <──mux──┬── reporter (script ROM)   HDMI in pair │
 │                            └── forwarded input <──IBUFDS──┘         │
 └─────────────────────────────────────────────────────────────────────┘
                     │ 1200 baud
                     ▼
              RPi /dev/ttyAMA0 ──> trace_hdmi_loopback.py ──> RESULT: PASS/FAIL
```

### Step 1: FPGA Gateware

- Each of the 8 HDMI output TMDS pairs (4 per connector: clk, data0, data1,
  data2) drives an OBUFDS with a `UARTTxIdentifier` transmitting the pair's
  `_p` ball name from the LiteX platform file, e.g. `"W19\r\n"`, 1200 baud 8N1,
  forever.
- Each of the 8 HDMI input TMDS pairs is received through an IBUFDS and
  synchronised.
- A reporter owns the RPi UART TX pin (E14) at 1200 baud and repeats this
  scan (about 6.5 s):

  ```
  #HDMI-LOOP netv2 v1
  #HPD U17=<0|1> U18=<0|1> V17=<0|1>
  L19+:<raw input L19 forwarded for 300 ms>
  L19-:<raw input L19, inverted, forwarded for 300 ms>
  K21+:...   K21-:...   J20+:...   ...   AB21-:...
  #END
  ```

  A pair that is cabled to an output therefore shows that output's ball name
  repeating inside its `+` window (straight polarity) or its `-` window
  (inverted polarity); an unconnected pair shows nothing (or noise).
- The three HPD sense inputs are reported as raw ball levels (the board's
  74AHC14 inverters make 0 = plugged / HPD asserted).

### Step 2: Host Decodes

`designs/hdmi-loopback/host/trace_hdmi_loopback.py` reads the serial port
until one complete scan has arrived, splits it at the `<ball>[+-]:` prefixes,
looks for a known output ball name repeated in each window, and reports:

1. the HPD sense levels;
2. one row per input pair: which output pair it received and in which
   polarity, the polarity a straight cable should give (from the platform
   file's `Inverted()` flags), and whether the channel matches (clk to clk,
   data0 to data0, ...);
3. connector-level connections, e.g. `hdmi_out 0 -> hdmi_in 0: complete,
   channels straight, polarity as platform file`.

### Expected Polarity

The gateware drives and samples the `_p`/`_n` balls exactly as the platform
file lists them and ignores the `Inverted()` flags (LiteX only records the
flag; nothing in the build acts on it). Through a straight HDMI cable, an
output pair lands on an input pair with straight polarity (`+`) exactly when
both flags are equal, otherwise inverted (`-`). This is what the host expects:

| Output pair (Inverted?) | -> `hdmi_in 0` (L19 y, K21 y, J20 y, J22 y) | -> `hdmi_in 1` (Y18 y, AA18 n, AA19 y, AB21 y) |
|-------------------------|---------------------------------------------|------------------------------------------------|
| `hdmi_out 0` clk W19 (y) | `+` | `+` |
| `hdmi_out 0` data0 W21 (n) | `-` | `+` |
| `hdmi_out 0` data1 U20 (n) | `-` | `-` |
| `hdmi_out 0` data2 T21 (n) | `-` | `-` |
| `hdmi_out 1` clk G21 (y) | `+` | `+` |
| `hdmi_out 1` data0 E22 (y) | `+` | `-` |
| `hdmi_out 1` data1 C22 (y) | `+` | `+` |
| `hdmi_out 1` data2 B21 (y) | `+` | `+` |

A pair observed with the other polarity means the cable, the connector or the
platform file's flag is wrong for that pair.

## Pass/Fail Criteria

A *connection* is a set of input pairs on one input connector that all
received labels from one output connector. It is good when it is:

| Criterion | Pass | Fail |
|-----------|------|------|
| Complete | all 4 channels of the input connector received a label from the same output connector | 1-3 channels only |
| Channels straight | clk->clk, data0->data0, data1->data1, data2->data2 | any channel crossed |
| Polarity | every pair's observed polarity equals the expected one above | any mismatch |

| Mode | `RESULT: PASS` when |
|------|---------------------|
| default | at least one connection exists and every connection is good |
| `--expect out0:in0 [--expect out1:in1]` | as default, and the set of connections is exactly the expected set |
| `--discover` | always (prints the mapping only) |

No signal on any input, no complete scan within `--timeout` (default 30 s),
or a conflict (both polarity windows decoding) is `RESULT: FAIL`.

## FPGA Design Requirements

| Component | Details |
|-----------|---------|
| Logic | 8 UART identifiers, 8 input synchronisers, one script-ROM reporter with a forward mux |
| Clock | `clk50` (50 MHz) as `sys` |
| IO | TMDS_33 OBUFDS/IBUFDS on the platform's `hdmi_out`/`hdmi_in` balls; LVCMOS33 inputs U17, U18, V17 (HPD sense, from the schematic, not in the platform file); LVCMOS33 output E14 |
| CPU / Firmware | None |
| Toolchain | openXC7 (yosys + nextpnr-xilinx), Vivado also works |

The core (`hdmi_loopback.py`) uses single-ended signals only and is simulated
with migen (`test_hdmi_loopback_sim.py`): outputs are wired to inputs in the
simulator with the straight-cable inversion pattern, the reporter's UART is
decoded by the testbench and the text is run through the real host parser.

## Host-Side Test Script

| Dependency | Purpose |
|------------|---------|
| `pyserial` | Read the RPi UART |
| Python 3.6+ | Script runtime (the netboot image has 3.11) |

### Usage

```bash
# Build gateware
make -C designs/hdmi-loopback gateware-netv2 VARIANT=a7-35

# Program (volatile) on the RPi
openFPGALoader --cable libgpiod --pins 27:22:4:17 top.bit

# Free the UART, then trace
sudo systemctl stop 'serial-getty@*'
python3 trace_hdmi_loopback.py --port /dev/ttyAMA0
python3 trace_hdmi_loopback.py --port /dev/ttyAMA0 --expect out0:in0 --expect out1:in1
python3 trace_hdmi_loopback.py --port /dev/ttyAMA0 --discover --raw

# Off-target tests
uv run pytest designs/hdmi-loopback
```

## Pin Mapping Reference

### NeTV2 HDMI connectors

| LiteX resource | Connector (schematic) | Role | TMDS path |
|----------------|-----------------------|------|-----------|
| `hdmi_out 0` | J10H HDMI-A | source (TX0) | FPGA -> series ESD -> EMI filter -> connector |
| `hdmi_out 1` | P10H HDMI-D (micro) | source (TX1) | FPGA -> series ESD -> connector |
| `hdmi_in 0` | J11H HDMI-A | sink (RX0) | connector -> series ESD -> 51 R pull-ups to 3.3 V -> FPGA |
| `hdmi_in 1` | J12H HDMI-A | overlay sink (OV0) | connector -> series ESD -> 51 R pull-ups to 3.3 V -> FPGA |

The sinks are terminated exactly as a real HDMI sink, so an OBUFDS driving an
IBUFDS through a cable is the normal HDMI electrical case; a 1200 baud UART
over a TMDS pair is far inside its bandwidth.

### TMDS pairs (labels transmitted / windows reported)

| Resource | clk (p/n) | data0 (p/n) | data1 (p/n) | data2 (p/n) |
|----------|-----------|-------------|-------------|-------------|
| `hdmi_out 0` | W19/W20 inv | W21/W22 | U20/V20 | T21/U21 |
| `hdmi_out 1` | G21/G22 inv | E22/D22 inv | C22/B22 inv | B21/A21 inv |
| `hdmi_in 0` | L19/L20 inv | K21/K22 inv | J20/J21 inv | J22/H22 inv |
| `hdmi_in 1` | Y18/Y19 inv | AA18/AB18 | AA19/AB20 inv | AB21/AB22 inv |

Source: [kosagi_netv2.py](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/kosagi_netv2.py); the build script reads these from the platform file at build time.

### HPD sense inputs

| Ball | Schematic net | Meaning (0 = asserted) |
|------|---------------|------------------------|
| U17 | HDMI_HPD_LL_N | HPD on the `hdmi_out 0` <-> `hdmi_in 0` pass-through |
| U18 | TX1_HPD_LL | sink present on `hdmi_out 1` |
| V17 | OV0_HDMI_HPD_LV | source present on `hdmi_in 1` (defaults to plugged) |

Source: NeTV2 PVT1 schematic, sheet 05io (`netv2-mainboard/netv2mvp-pvt1.pdf`).

## Verification Status (2026-09-06)

| Check | Result |
|-------|--------|
| Host parser/verdict unit tests | 22 pass (`uv run pytest designs/hdmi-loopback/host`) |
| Migen simulation, straight cables out0->in0 and out1->in1 | PASS, all 8 pairs with the expected polarity, HPD levels reported |
| Migen simulation, crossed data0/data1 and unwired `hdmi_in 1` | FAIL as required (`CHANNELS CROSSED`), unwired inputs `(none)` |
| Vivado 2025.2, a7-100 | builds, all timing constraints met, 0 critical warnings, 37 IOBs, ~270 LUTs |
| openXC7 (regymm/openxc7, nextpnr-xilinx 45a986b), a7-35 and a7-100 | both build `top.bit` (OBUFDS/IBUFDS with TMDS_33 accepted), nextpnr Fmax ~150 MHz against the 50 MHz constraint |
| rpi5-netv2 (bare 100T, no HDMI cables), Vivado bitstream | reporter verified end to end: banner, HPD line, all 16 windows and `#END` decode; every input `(none)`; `RESULT: FAIL` as expected |
| Welland NeTV2 pool (the cabled boards) | not run: sshd on `pi-sw1-p10..16` refuses the keys available to this session |

Host UART quirk: on rpi5-netv2 the first pyserial open straight at 1200
baud twice kept a stale rate and yielded only framing garbage; the script
therefore opens at 9600, switches to 1200, and re-applies the rate if bytes
arrive without any window prefix. Three consecutive runs then decoded a
full scan each.

## References

- [PMOD Pin ID / Loopback](pmod-loopback.md) — the single-ended pin-name design this follows
- [NeTV2 hardware reference](../hardware/netv2.md)
- [LiteX `DifferentialInput`/`DifferentialOutput`](https://github.com/enjoy-digital/litex/blob/master/litex/build/io.py) — OBUFDS/IBUFDS wrappers
- [NeTV2 mainboard schematics](https://github.com/AlphamaxMedia/netv2-mainboard)
