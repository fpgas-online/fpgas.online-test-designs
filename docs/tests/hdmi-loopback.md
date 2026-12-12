# HDMI Loopback Tracing Test

## Purpose

Trace and confirm which HDMI output connector of a NeTV2 is cabled to which
HDMI input connector, pair by pair, including the polarity of every TMDS
pair. It is for a NeTV2 whose HDMI outputs are cabled back into its HDMI inputs: it
shows that cabling and, told which cables to expect, fails on one that is missing, swapped or crossed.

Same approach as [PMOD Pin ID](pmod-loopback.md): every FPGA output pin
continuously "clocks out" its own name as slow UART. Here the outputs are
differential TMDS pairs, the receivers are the FPGA's own HDMI inputs, and
the raw received signal is forwarded to the RPi UART for the host to decode.

No CPU, no firmware, no HDMI source or sink equipment.

## Target Boards

| Board | Interface | Pairs | Status |
|-------|-----------|-------|--------|
| [Kosagi NeTV2](../hardware/netv2.md) | `hdmi_out 0/1` -> `hdmi_in 0/1`, report on RPi UART (E14) | 8 out, 8 in | Written and simulated; never run with cables |

## Run it

You need a NeTV2 on a Raspberry Pi, and one or both of these cables. Both ends go into the NeTV2; no monitor or player
is connected.

| Cable | From | To | `--expect` |
|---|---|---|---|
| HDMI to HDMI | J10H, output 0 | J11H, input 0 | `out0:in0` |
| **Micro**-HDMI to HDMI | P10H, output 1 (the micro socket) | J12H, input 1 | `out1:in1` |

1. Get the bitstream for the board's FPGA, which is printed on the chip: XC7A35T or XC7A100T. It is not in the apt
   packages. From a computer with the [GitHub CLI](https://cli.github.com/), in a clone of this repository (use your
   Pi's user name and address in the last line):

   ```bash
   run=$(gh run list --workflow hdmi-loopback-build.yml --branch main --status success --limit 1 --json databaseId --jq '.[0].databaseId')
   gh run download "$run" --name hdmi-loopback-netv2-a7-35t        # or hdmi-loopback-netv2-a7-100t
   scp kosagi_netv2.bit designs/hdmi-loopback/host/trace_hdmi_loopback.py pi@<the Pi>:
   ```

   GitHub keeps a build for a limited time. If the first command prints nothing, or the second says the artifact has
   expired, [build the bitstream yourself](#usage).

2. Find the header's serial port on the Pi:

   - **Raspberry Pi 5:** it is `/dev/ttyAMA0`, and needs `dtoverlay=uart0-pi5` in `config.txt`.
   - **Raspberry Pi 3 or 4:** run `readlink -f /dev/serial0`.
     - `/dev/ttyAMA0`: use it as the steps below say.
     - `/dev/ttyS0`: Bluetooth is on and has `/dev/ttyAMA0`. Write `ttyS0` for `ttyAMA0` in every step below.
     - `/dev/serial0`: the serial port is off. Put `enable_uart=1` in `config.txt`, restart the Pi and look again.

   Let the boot check finish, or it would load its own design over this one, and free the port:

   ```bash
   systemctl is-active fpgas-verify       # wait until it no longer says "activating"
   sudo systemctl stop serial-getty@ttyAMA0
   ```

3. **On a Raspberry Pi 5, first run `lspci -d 10ee:`.** If it prints a line, the FPGA is on the Pi's PCIe bus, and loading
   any design under it can crash the Pi:
   [detach it first](https://docs.fpgas.online/en/latest/boards/netv2/setup/load-pi-5.html) (steps 1 and 2).

   Load the design. It is gone again after a power cycle.

   ```bash
   sudo openFPGALoader --cable libgpiod --pins 27:22:4:17 kosagi_netv2.bit    # Raspberry Pi 3 or 4
   sudo openFPGALoader -c rp1pio --pins 27:22:4:17 kosagi_netv2.bit           # Raspberry Pi 5
   ```

   A Raspberry Pi 5 needs the openFPGALoader of
   [fpgas.online-fpga-tools](https://github.com/fpgas-online/fpgas.online-fpga-tools): Debian's has no `rp1pio` cable.

4. The first time on a board, look before you judge: `--raw` also prints the text as it arrived.

   ```bash
   python3 trace_hdmi_loopback.py --port /dev/ttyAMA0 --discover --raw
   ```

5. Then test, naming every cable you fitted:

   ```bash
   python3 trace_hdmi_loopback.py --port /dev/ttyAMA0 --expect out0:in0 --expect out1:in1
   ```

6. Put the login console back: `sudo systemctl start serial-getty@ttyAMA0`.

| It prints | Meaning |
|---|---|
| `RESULT: PASS` | exactly the cables you named are there, and all four pairs of each arrive |
| `(none)` in every row | no cable, or none that reaches an input: check both ends |
| `INCOMPLETE n/4 pairs` | a pair does not arrive: reseat the cable, then try another. If it stays, the socket or its wiring is at fault |
| `CHANNELS CROSSED` or `POLARITY MISMATCH` | the pairs are wired another way than the [platform file](#expected-polarity) says. With more than one cable that shows it, the board or the platform file is at fault, not the cable |
| `RESULT: FAIL` with only good connections | the cables are in other sockets than you named: compare the Connections list |
| `RESULT: ERROR` | no whole report arrived, so nothing was judged: the design is not loaded, a login console holds the port, or it is not the header's port (step 2) |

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
file lists them and ignores the `Inverted()` flags (they
are only a record in the platform file; this design does not act on them). Through a straight HDMI cable, an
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
| `--expect out0:in0 [--expect out1:in1]` | the connections are exactly the ones named, and every one is good |
| `--discover` | never: it prints the mapping and judges nothing |

One of the two is required: without the cables it should find, the test could not tell a wrong one.

No signal on any input, or a conflict (both polarity windows decoding), is `RESULT: FAIL`. No whole report within
`--timeout` is `RESULT: ERROR`. The HPD levels are printed for information and not judged.

## FPGA Design Requirements

| Component | Details |
|-----------|---------|
| Logic | 8 UART identifiers, 8 input synchronisers, one script-ROM reporter with a forward mux |
| Clock | `clk50` (50 MHz) as `sys` |
| IO | TMDS_33 OBUFDS/IBUFDS on the platform's `hdmi_out`/`hdmi_in` balls; LVCMOS33 inputs U17, U18, V17 (HPD sense, from the schematic, not in the platform file); LVCMOS33 output E14 |
| CPU / Firmware | None |
| Toolchain | openXC7 (yosys + nextpnr-xilinx), or Vivado |

The core (`hdmi_loopback.py`) uses single-ended signals only and is simulated
with migen (`test_hdmi_loopback_sim.py`): outputs are wired to inputs in the
simulator with the straight-cable inversion pattern, the reporter's UART is
decoded by the testbench and the text is run through the real host parser.
The simulation cannot show two things, so the first run with cables must: that the platform file's `Inverted()` flags
match the board, and that a real UART finds the start of a character when a window opens in the middle of one.

## Host-Side Test Script

| Dependency | Purpose |
|------------|---------|
| `pyserial` | Read the RPi UART |

### Usage

```bash
# Build the bitstream yourself, instead of taking CI's (--variant a7-100 for an XC7A100T)
uv run --extra build python designs/hdmi-loopback/gateware/hdmi_loopback_netv2.py --variant a7-35 --build

# Tests without a board
uv run --extra build --with pytest pytest designs/hdmi-loopback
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

## What has been tried

| Check | Result |
|-------|--------|
| Simulation: straight cables, crossed channels, an input with no cable | The scan and the verdict are right |
| A NeTV2 with no HDMI cables | Not recorded for this version: an earlier build reported `(none)` on every input in September 2026, and its output was not kept |
| A NeTV2 with its HDMI outputs cabled to its inputs | **Not tried yet** |

`fpgas-verify` does not run this test. It cannot until the cabling of each NeTV2 is known ([#234](https://github.com/fpgas-online/fpgas.online-test-designs/issues/234)).

## References

- [PMOD Pin ID / Loopback](pmod-loopback.md) — the single-ended pin-name design this follows
- [NeTV2 hardware reference](../hardware/netv2.md)
- [LiteX `DifferentialInput`/`DifferentialOutput`](https://github.com/enjoy-digital/litex/blob/master/litex/build/io.py) — OBUFDS/IBUFDS wrappers
- [NeTV2 mainboard schematics](https://github.com/AlphamaxMedia/netv2-mainboard)
