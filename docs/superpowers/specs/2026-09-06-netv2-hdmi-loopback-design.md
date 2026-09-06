# NeTV2 HDMI loopback tracing design

Date: 2026-09-06
Status: draft, decisions taken as defaults (user not available for questions)

## Problem

The fpgas.online netboot NeTV2 nodes (RPi 3B+ hosts `pi-sw1-p10`, `-p12`,
`-p14`, `-p16`, `-p18`) have had their HDMI input and output connectors
cabled together. Nobody has recorded which output feeds which input, or
whether the cabling is straight. We need a test design, in the style of the
existing `pmod-pin-id` "clock out the pin names" designs, that lets the RPi
host trace and confirm those connections without any HDMI source or sink
equipment.

## Hardware facts (from the NeTV2 PVT1 schematic, sheet 05io)

| Connector | Role | LiteX resource | TMDS path | Low-speed pins at FPGA |
|-----------|------|----------------|-----------|------------------------|
| J10H HDMI-A | source (TX0) | `hdmi_out 0` | FPGA -> series ESD -> EMI -> connector | HPD sensed on U17 via inverter (`HDMI_HPD_LL_N`, shared with RX0 pass-through) |
| J11H HDMI-A | sink (RX0) | `hdmi_in 0` | connector -> series ESD -> 51 R pull-ups to 3.3 V -> FPGA | DDC pass-through to TX0, HPD pass-through |
| J12H HDMI-A | sink (OV0, overlay) | `hdmi_in 1` | connector -> series ESD -> 51 R pull-ups to 3.3 V -> FPGA | HPD sensed on V17 via inverter, DDC on W17/R17 |
| P10H HDMI-D | source (TX1) | `hdmi_out 1` | FPGA -> series ESD -> connector | HPD sensed on U18 via inverter |

All TMDS pins are `TMDS_33` in bank 13/14 (3.3 V VCCO). Because the sinks
are terminated exactly as a real HDMI sink is, an FPGA OBUFDS driving an
FPGA IBUFDS through a cable is the normal HDMI electrical case; a 1200 baud
UART over a TMDS pair is trivially within spec.

The litex-boards platform marks some pairs `Inverted()`. LiteX only records
this flag on the signal (`ConstraintManager.request`), nothing in the build
acts on it, so the design works with the raw `_p`/`_n` balls and the host
derives the expected end-to-end polarity from the flags. Flags per pair
(`p` ball, inverted?):

| Resource | clk | data0 | data1 | data2 |
|----------|-----|-------|-------|-------|
| `hdmi_out 0` | W19 yes | W21 no | U20 no | T21 no |
| `hdmi_out 1` | G21 yes | E22 yes | C22 yes | B21 yes |
| `hdmi_in 0` | L19 yes | K21 yes | J20 yes | J22 yes |
| `hdmi_in 1` | Y18 yes | AA18 no | AA19 yes | AB21 yes |

With a straight cable, an output pair reaches an input pair with straight
polarity iff both `Inverted()` flags are equal.

## Design

New design directory `designs/hdmi-loopback/` (gateware + host + Makefile +
README), a test spec `docs/tests/hdmi-loopback.md`, a CI workflow
`hdmi-loopback-build.yml` (NeTV2 a7-35 and a7-100, openXC7), and a `hdmi`
entry in `verify_hardware.py` for the NeTV2 hosts.

### Gateware (pure, no CPU, 50 MHz `clk50` as `sys`)

1. **Transmit side.** Each of the 8 HDMI output pairs gets a
   `UARTTxIdentifier` (moved from `designs/pmod-pin-id/gateware/pmod_pin_id.py`
   to `designs/_shared/uart_tx_identifier.py`; the old module re-exports it)
   transmitting its `_p` ball name, e.g. `"W19\r\n"`, at 1200 baud 8N1, through
   a LiteX `DifferentialOutput` (OBUFDS) on the pair's `_p`/`_n` balls.
2. **Receive side.** Each of the 8 HDMI input pairs goes through a
   `DifferentialInput` (IBUFDS) and a two-flop synchroniser.
3. **Reporter.** One sequencer owns the RPi UART TX pin (E14, 1200 baud) and
   walks a constant script ROM. ROM words are 10 bits: op in [9:8], payload in
   [7:0]. Ops: `CHAR` (send ASCII byte), `HPD k` (send `'0'`/`'1'` for HPD
   sense input k), `FORWARD i,pol` (connect the pin to synchronised input i,
   XOR pol, for a fixed window, default 300 ms). The script is:

   ```
   \r\n#HDMI-LOOP netv2 v1\r\n
   #HPD U17=<h>U18=<h>V17=<h>\r\n
   for each input pair (L19 K21 J20 J22 Y18 AA18 AA19 AB21):
       for pol in + -:
           "<ball><pol>:"  FORWARD  "\r\n"
   #END\r\n
   ```

   One scan is about 6.5 s. The script repeats forever. The RPi UART RX pin
   (E13) is unused.

### Host script `designs/hdmi-loopback/host/test_hdmi_loopback.py`

Runs on the RPi with pyserial at 1200 baud on `/dev/ttyAMA0` (or `--port`).
It waits for a `#HDMI-LOOP` banner, collects text up to `#END`, splits it at
prefix tokens `<ball>[+-]:`, and in each window looks for the known output
ball names. Per input pair it records the output label seen and in which
polarity window. It then:

- prints a table: input ball / connector+channel, output ball /
  connector+channel, observed polarity, polarity expected from the
  `Inverted()` flags, and OK/mismatch;
- prints the HPD sense levels;
- summarises connector-level wiring, e.g. `hdmi_out 0 -> hdmi_in 0 (4/4 pairs,
  channels straight, polarity as platform file)`;
- exits 0 with `RESULT: PASS` when every input pair that received a label
  belongs to a fully connected connector pair (all 4 channels, one output
  connector, same-channel mapping) and at least one such connection exists.
  `--expect out0:in0` (repeatable) makes the check strict: exactly those
  connections must be seen. `--discover` prints the table and always exits 0.
  Anything else, including no signal at all, is `RESULT: FAIL`.

The parser is pure and unit-tested off-target (`test_hdmi_loopback.py` under
`host/` with pytest, like `pmod-pin-id`).

### Simulation test

`designs/hdmi-loopback/gateware/test_hdmi_loopback_sim.py` builds the
board-agnostic top with scaled-down timing (fast baud, short window), wires
outputs to inputs in the simulator in a chosen pattern including inverted
pairs, decodes the reporter's UART output in the testbench, and checks the
parsed mapping. Run with pytest.

## Verification plan

1. pytest: parser tests and migen simulation.
2. Vivado 2025.2 build for a7-100 (DRC on TMDS_33/OBUFDS legality).
3. openXC7 build for a7-35 and a7-100 as CI will do.
4. Hardware: load on `rpi5-netv2` (bare 100T, no HDMI cables) and run the
   host script; expect a clean scan with no labels and `RESULT: FAIL`
   (no connection), proving the report path and no false positives.
5. The netboot NeTV2 nodes are not SSH-reachable with the keys available in
   this session (see the session notes), so the positive end-to-end run on
   the actually cabled boards is left for the user.

## Out of scope

DDC, CEC and +5 V tracing; driving HPD overrides; HDMI video.
