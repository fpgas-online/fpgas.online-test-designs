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
`hdmi-loopback-build.yml` (NeTV2 a7-35 and a7-100, openXC7, plus a job that
runs the design's pytest suite and ruff), and a `hdmi` entry in
`verify_hardware.py`.

Files:

| Path | Purpose |
|------|---------|
| `designs/_shared/uart_tx_identifier.py` | `UARTTxIdentifier`, moved out of `pmod-pin-id` (which re-exports it) |
| `designs/hdmi-loopback/gateware/hdmi_loopback.py` | board-agnostic core: identifiers, reporter sequencer; single-ended signals only, so it runs in the migen simulator |
| `designs/hdmi-loopback/gateware/hdmi_loopback_netv2.py` | NeTV2 top: raw `_p`/`_n` pin extensions, `DifferentialOutput`/`DifferentialInput` (OBUFDS/IBUFDS), HPD sense pins U17/U18/V17 added via `add_extension` as LVCMOS33 inputs, build entry point |
| `designs/hdmi-loopback/gateware/test_hdmi_loopback_sim.py` | pytest migen simulation of the core |
| `designs/hdmi-loopback/host/trace_hdmi_loopback.py` | self-contained host script (the runner uploads it as one file) |
| `designs/hdmi-loopback/host/test_trace_hdmi_loopback.py` | pytest for the parser/verdict logic |

Pytest invocation: `uv run pytest designs/hdmi-loopback`. The repo root
`pytest` also collects hardware host scripts named `test_*.py` in other
designs and fails on them; that is pre-existing and not changed here.

CI artifacts: `hdmi-loopback-netv2-a7-35t/top.bit` and
`hdmi-loopback-netv2-a7-100t/top.bit` (pure-gateware builds name the top
`top`, as `pmod-loopback` does), so the runner's `-a7-35t`/`-a7-100t` variant
lookup works.

### Gateware (pure, no CPU, 50 MHz `clk50` as `sys`)

1. **Transmit side.** Each of the 8 HDMI output pairs gets a
   `UARTTxIdentifier` transmitting its `_p` ball name, e.g. `"W19\r\n"`, at
   1200 baud 8N1, through a LiteX `DifferentialOutput` (OBUFDS) on the pair's
   `_p`/`_n` balls.
2. **Receive side.** Each of the 8 HDMI input pairs goes through a
   `DifferentialInput` (IBUFDS) and a two-flop synchroniser.
3. **Reporter.** One sequencer owns the RPi UART TX pin (E14, 1200 baud) and
   walks a constant script ROM. ROM words are 10 bits: op in [9:8], payload in
   [7:0]. Ops: `CHAR` (send ASCII byte), `HPD k` (send `'0'`/`'1'`, the raw
   ball level of HPD sense input k; the board's inverters make 0 = plugged),
   `FORWARD i,pol` (connect the pin to synchronised input i, XOR pol, for a
   fixed window, default 300 ms, then hold the pin idle-high for one character
   time so a window cut mid-character cannot corrupt the trailing `\r\n`).
   The script is:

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

Runs on the RPi with pyserial at 1200 baud on `/dev/ttyAMA0` (or `--port`),
Python 3.6+ (the netboot image is bookworm/3.11; the stock `rpi3-netv2`
image with Python 3.5 has no loopback cabling and is not a target). Bytes
are decoded tolerantly (framing-error `0x00`s are expected in the
wrong-polarity window). It waits up to `--timeout` (default 30 s, about four
scans) for a `#HDMI-LOOP` banner followed by `#END`, splits the scan at
prefix tokens `<ball>[+-]:`, and in each window looks for a known output
ball name repeated at least twice. Per input pair it records the output label
seen and in which polarity window. It then:

- prints the HPD sense levels;
- prints a table: input ball / connector+channel, output ball /
  connector+channel, observed polarity, polarity expected from the
  `Inverted()` flags, and OK/NO;
- summarises connector-level connections, e.g. `hdmi_out 0 -> hdmi_in 0:
  complete, channels straight, polarity as platform file`. Connector names
  are the LiteX resource names; `--expect` uses the shorthands `out0`,
  `out1`, `in0`, `in1`;
- verdict. A connection is *good* when it is complete (all 4 channels of one
  output connector seen on one input connector), same-channel (clk to clk,
  data0 to data0, ...), and every pair's observed polarity equals the one the
  `Inverted()` flags predict. Default mode: `RESULT: PASS` iff at least one
  connection exists and every connection is good; a polarity mismatch, a
  crossed channel, an incomplete connection, or no signal at all is
  `RESULT: FAIL`. `--expect out0:in0` (repeatable): additionally the set of
  connections must be exactly the expected set. `--discover`: print and exit 0.

### `verify_hardware.py`

`generate_tests()` expands a board entry to every host with that board, which
would run this test on `rpi5-netv2` (no cables) and `rpi3-netv2` (capture
dongle) and fail forever. Add an optional `hosts` allow-list to a design's
board config, honoured by `generate_tests()`, and list only the Welland
NeTV2 pool hosts. The pool hosts' `pre_test` copies the `uart` entry's
getty/pm2/pinctrl sequence. The pool host addresses in `HOSTS` are stale
(the lab moved to 10.21.<switch>.<port> / `pi-sw<s>-p<p>` on 2026-08-23);
update the five NeTV2 rows to `10.21.1.<port>` with a comment, leave the
other rows alone.

The parser and verdict logic are pure functions unit-tested off-target with
pytest (`host/test_trace_hdmi_loopback.py`).

### Simulation test

`designs/hdmi-loopback/gateware/test_hdmi_loopback_sim.py` builds the
board-agnostic top with scaled-down timing (fast baud, short window), wires
outputs to inputs in the simulator in a chosen pattern including inverted
pairs, decodes the reporter's UART output in the testbench, and checks the
parsed mapping. Run with pytest.

## Verification plan (status 2026-09-06 in brackets)

1. pytest: parser tests and migen simulation. [done: 22 + 2 pass]
2. Vivado 2025.2 build for a7-100 (DRC on TMDS_33/OBUFDS legality).
   [done: timing met, no critical warnings]
3. openXC7 build for a7-35 and a7-100 as CI will do. [a7-35 done in the
   regymm/openxc7 container; a7-100 see docs/tests/hdmi-loopback.md]
4. Hardware: load on `rpi5-netv2` (bare 100T, no HDMI cables) and run the
   host script; expect a clean scan with no labels and `RESULT: FAIL`
   (no connection), proving the report path and no false positives.
   [done; surfaced a first-open UART baud quirk, worked around in the host]
5. The netboot NeTV2 nodes are not SSH-reachable with the keys available in
   this session (see the session notes), so the positive end-to-end run on
   the actually cabled boards is left for the user. [still open]

## Out of scope

DDC, CEC and +5 V tracing; driving HPD overrides; HDMI video.
