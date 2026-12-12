#!/usr/bin/env python3
"""Trace which NeTV2 HDMI output is cabled to which HDMI input.

Runs on the Raspberry Pi. The FPGA runs the matching ``hdmi_loopback``
bitstream: every HDMI output TMDS pair continuously transmits its own FPGA
ball name (e.g. ``"W19\\r\\n"``) as 1200 baud 8N1 UART, and a reporter on
the RPi UART (FPGA E14 -> RPi GPIO15, 1200 baud) forwards the raw signal
seen on each HDMI input pair, in both polarities, one window at a time::

    #HDMI-LOOP netv2 v1
    #HPD U17=1 U18=1 V17=0
    L19+:W19\\r\\nW19\\r\\n...      <- input L19 sees output W19, straight
    L19-:
    K21+:
    K21-:W21\\r\\nW21\\r\\n...      <- input K21 sees output W21, inverted
    ...
    #END

This script reads one complete scan, decodes the label in every window and
turns that into a connector-level wiring verdict.

Usage:
    python3 trace_hdmi_loopback.py --port /dev/ttyAMA0 --expect out0:in0 --expect out1:in1
    python3 trace_hdmi_loopback.py --port /dev/ttyAMA0 --discover   # print only, no verdict

Exit: 0 for PASS (or with --discover), 1 for FAIL, 2 when no whole report arrived or the arguments are wrong.

Requirements:
    - FPGA programmed with the matching hdmi_loopback bitstream
    - pyserial (``python3-serial``)
    - The UART login console on the port stopped (serial-getty)
"""

import argparse
import collections
import re
import sys
import time

# -- Pin tables (from litex_boards.platforms.kosagi_netv2) ---------------------
#
# ball -> (LiteX resource, channel, Inverted() flag).  The ball is the pair's
# ``_p`` pin as listed in the platform file; the gateware drives / samples
# the ``_p``/``_n`` balls exactly as listed there, so the Inverted() flags are
# what turns an observed polarity into "as the platform file says".

OUTPUT_PAIRS = {
    "W19": ("hdmi_out 0", "clk", True),
    "W21": ("hdmi_out 0", "data0", False),
    "U20": ("hdmi_out 0", "data1", False),
    "T21": ("hdmi_out 0", "data2", False),
    "G21": ("hdmi_out 1", "clk", True),
    "E22": ("hdmi_out 1", "data0", True),
    "C22": ("hdmi_out 1", "data1", True),
    "B21": ("hdmi_out 1", "data2", True),
}

INPUT_PAIRS = {
    "L19": ("hdmi_in 0", "clk", True),
    "K21": ("hdmi_in 0", "data0", True),
    "J20": ("hdmi_in 0", "data1", True),
    "J22": ("hdmi_in 0", "data2", True),
    "Y18": ("hdmi_in 1", "clk", True),
    "AA18": ("hdmi_in 1", "data0", False),
    "AA19": ("hdmi_in 1", "data1", True),
    "AB21": ("hdmi_in 1", "data2", True),
}

# The order the gateware scans the inputs in.
INPUT_ORDER = ["L19", "K21", "J20", "J22", "Y18", "AA18", "AA19", "AB21"]

# HPD sense inputs reported by the gateware (all active-low after the
# board's 74AHC14 inverters).
HPD_PINS = {
    "U17": "HDMI_HPD_LL_N (hdmi_out 0 <-> hdmi_in 0 pass-through)",
    "U18": "TX1_HPD_LL (hdmi_out 1)",
    "V17": "OV0_HPD_LV (hdmi_in 1)",
}

BANNER = "#HDMI-LOOP netv2 v1\r\n"  # the board and the report's version: any other is not read
END_MARKER = "#END"
BAUD_RATE = 1200

# Connector shorthands accepted by --expect: out0:in0 etc.
_CONNECTOR_SHORT = {
    "out0": "hdmi_out 0",
    "out1": "hdmi_out 1",
    "in0": "hdmi_in 0",
    "in1": "hdmi_in 1",
}

Scan = collections.namedtuple("Scan", "hpd windows")
Connection = collections.namedtuple(
    "Connection",
    "out_connector in_connector pairs complete channels_straight polarity_ok rows",
)

_PREFIX_RE = re.compile(r"(?<![A-Z])([A-Z]{1,2}[0-9]{1,2})([+-]):")
_HPD_RE = re.compile(r"([A-Z][0-9]+)=([01])")


# -- Parsing -------------------------------------------------------------------


def parse_scan(text):
    """Parse the last complete scan in *text* into a :class:`Scan`.

    Returns None if no complete ``#HDMI-LOOP ... #END`` scan is present, or if
    an HPD level or a window's prefix is missing from it. An empty window is
    ``""``.
    """
    # The capture usually ends inside the *next* scan, so anchor on the last
    # end marker and take the last banner before it.
    end = text.rfind(END_MARKER)
    if end < 0:
        return None
    start = text.rfind(BANNER, 0, end)
    if start < 0:
        return None
    body = text[start:end]

    hpd = {}
    hpd_line = re.search(r"#HPD ([^\r\n]*)", body)
    if hpd_line:
        hpd = {name: int(val) for name, val in _HPD_RE.findall(hpd_line.group(1))}

    windows = {}
    matches = [m for m in _PREFIX_RE.finditer(body) if m.group(1) in INPUT_PAIRS]
    for i, m in enumerate(matches):
        nxt = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        raw = body[m.end() : nxt]
        # Strip the "\r\n" the gateware sends after each window.
        if raw.endswith("\r\n"):
            raw = raw[:-2]
        windows[(m.group(1), m.group(2))] = raw
    if set(hpd) != set(HPD_PINS) or set(windows) != {(ball, pol) for ball in INPUT_ORDER for pol in "+-"}:
        return None
    return Scan(hpd=hpd, windows=windows)


# A label is a ball name followed by its "\r" terminator (the "\n" may be cut
# off: the gateware stops forwarding at an arbitrary point), or by the end
# of the window.
_LABEL_RE = re.compile(r"([A-Z]{1,2}[0-9]{1,2})(?=\r|$)")


def decode_window(raw):
    """Return the output ball name repeated in a forwarded window, or None.

    Requires at least two occurrences of the same known output ball name so
    random noise that happens to spell a name once is not reported as a
    connection.
    """
    hits = collections.Counter(m for m in _LABEL_RE.findall(raw) if m in OUTPUT_PAIRS)
    if not hits:
        return None
    label, count = hits.most_common(1)[0]
    return label if count >= 2 else None


def build_mapping(scan):
    """Map every input ball to ``(output ball, polarity)`` or None.

    If both polarity windows of one input decode (which no real wiring can
    produce) the entry is ``("A/B", "?")`` so it shows up as a conflict.
    """
    mapping = {}
    for ball in INPUT_ORDER:
        plus = decode_window(scan.windows.get((ball, "+"), ""))
        minus = decode_window(scan.windows.get((ball, "-"), ""))
        if plus and minus:
            mapping[ball] = (f"{plus}/{minus}", "?")
        elif plus:
            mapping[ball] = (plus, "+")
        elif minus:
            mapping[ball] = (minus, "-")
        else:
            mapping[ball] = None
    return mapping


def expected_polarity(out_ball, in_ball):
    """Polarity a straight cable gives between two pairs, per the platform's
    ``Inverted()`` flags: equal flags cancel out ('+'), different flags don't ('-')."""
    out_inv = OUTPUT_PAIRS[out_ball][2]
    in_inv = INPUT_PAIRS[in_ball][2]
    return "+" if out_inv == in_inv else "-"


# -- Verdict -------------------------------------------------------------------


def summarise(mapping):
    """Group the per-pair mapping into connector-level :class:`Connection`s."""
    groups = collections.OrderedDict()
    for in_ball in INPUT_ORDER:
        seen = mapping.get(in_ball)
        if seen is None:
            continue
        out_ball, pol = seen
        in_conn, in_ch, _ = INPUT_PAIRS[in_ball]
        out_info = OUTPUT_PAIRS.get(out_ball)
        out_conn = out_info[0] if out_info else "?"
        groups.setdefault((out_conn, in_conn), []).append((in_ball, in_ch, out_ball, pol))

    conns = []
    for (out_conn, in_conn), rows in groups.items():
        complete = len(rows) == 4 and len({r[0] for r in rows}) == 4
        straight = all(r[2] in OUTPUT_PAIRS and OUTPUT_PAIRS[r[2]][1] == r[1] for r in rows)
        pol_ok = all(r[2] in OUTPUT_PAIRS and r[3] == expected_polarity(r[2], r[0]) for r in rows)
        conns.append(Connection(out_conn, in_conn, len(rows), complete, straight, pol_ok, rows))
    return conns


def _parse_expect(expect):
    pairs = set()
    for item in expect or []:
        try:
            o, i = item.split(":")
            pairs.add((_CONNECTOR_SHORT[o], _CONNECTOR_SHORT[i]))
        except (ValueError, KeyError):
            raise ValueError(f"bad --expect {item!r}; use e.g. out0:in0") from None
    return pairs


def evaluate(mapping, expect):
    """Return ``(passed, connections)``.

    PASS when the connections are exactly those of *expect* (a list like
    ``["out0:in0"]``) and each is complete (4 channels), channel-straight and
    has the polarity the platform file predicts.
    """
    conns = summarise(mapping)
    good = all(c.complete and c.channels_straight and c.polarity_ok for c in conns)
    got = {(c.out_connector, c.in_connector) for c in conns}
    return bool(conns) and good and got == _parse_expect(expect), conns


# -- Reporting -----------------------------------------------------------------


def print_report(scan, mapping, conns):
    print("\n=== HPD sense (active-low, 0 = plugged; for information, not judged) ===\n")
    for name, desc in HPD_PINS.items():
        level = scan.hpd[name]
        print("  {:<4s} = {}  {:<9s} {}".format(name, level, "unplugged" if level else "plugged", desc))

    print("\n=== HDMI pair mapping (input <- output) ===\n")
    print("| Input | Connector / channel | Output | Connector / channel | Pol | Expect | OK |")
    print("|-------|---------------------|--------|---------------------|-----|--------|----|")
    for in_ball in INPUT_ORDER:
        in_conn, in_ch, _ = INPUT_PAIRS[in_ball]
        seen = mapping.get(in_ball)
        if seen is None:
            out_ball, pol, out_desc, exp, ok = "(none)", "", "", "", ""
        else:
            out_ball, pol = seen
            info = OUTPUT_PAIRS.get(out_ball)
            out_desc = f"{info[0]} {info[1]}" if info else "?"
            exp = expected_polarity(out_ball, in_ball) if info else "?"
            ok = "yes" if (info and pol == exp and info[1] == in_ch) else "NO"
        print(
            "| {:<5s} | {:<19s} | {:<6s} | {:<19s} | {:<3s} | {:<6s} | {:<2s} |".format(
                in_ball, f"{in_conn} {in_ch}", out_ball, out_desc, pol, exp, ok
            )
        )

    print("\n=== Connections ===\n")
    if not conns:
        print("  No HDMI output label received on any HDMI input.")
    for c in conns:
        notes = []
        notes.append("complete" if c.complete else f"INCOMPLETE {c.pairs}/4 pairs")
        notes.append("channels straight" if c.channels_straight else "CHANNELS CROSSED")
        notes.append("polarity as platform file" if c.polarity_ok else "POLARITY MISMATCH")
        print("  {} -> {}: {}".format(c.out_connector, c.in_connector, ", ".join(notes)))


# -- Serial capture ------------------------------------------------------------


def _serial_class():
    """Return pyserial's ``Serial`` (imported lazily so the pure logic is testable without it)."""
    import serial

    return serial.Serial


def _open_serial(port, baud, timeout):
    """Open *port* and switch it to *baud*.

    Opened at another rate first and then switched: on rpi5-netv2 (RP1 PL011)
    a first open straight at 1200 baud occasionally kept a stale rate and
    delivered only framing garbage.
    """
    ser = _serial_class()(port, 9600 if baud != 9600 else 19200, timeout=timeout)
    ser.baudrate = baud
    return ser


def read_scan(port, baud=BAUD_RATE, timeout=30.0):
    """Read serial *port* until a complete scan is captured or *timeout* passes.

    If bytes keep arriving without a single ``<ball>[+-]:`` prefix, the baud
    rate is re-applied and the capture restarted (same UART quirk as in
    :func:`_open_serial`).
    """
    text = ""
    now = time.monotonic()
    deadline = now + timeout
    check_interval = min(3.0, timeout / 2)
    next_check = now + check_interval
    with _open_serial(port, baud, 0.5) as ser:
        ser.reset_input_buffer()
        while time.monotonic() < deadline:
            chunk = ser.read(256)
            if chunk:
                text += chunk.decode("ascii", errors="replace")
                scan = parse_scan(text)
                if scan is not None:
                    return scan, text
            if time.monotonic() >= next_check:
                next_check += check_interval
                if text and not _PREFIX_RE.search(text):
                    ser.baudrate = baud
                    ser.reset_input_buffer()
                    text = ""
    return None, text


def main(argv=None):
    parser = argparse.ArgumentParser(description="Trace NeTV2 HDMI out -> in cabling via the hdmi_loopback bitstream")
    parser.add_argument(
        "--port", default="/dev/ttyAMA0", help="serial port wired to FPGA E14/E13 (default /dev/ttyAMA0)"
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="seconds to wait for one complete scan (a scan is ~7 s)"
    )
    parser.add_argument(
        "--expect",
        action="append",
        metavar="OUTn:INm",
        help="a cable that is fitted, e.g. --expect out0:in0; repeat it for each one. PASS needs exactly these",
    )
    parser.add_argument("--discover", action="store_true", help="print the mapping without judging it")
    parser.add_argument("--raw", action="store_true", help="also dump the captured serial text")
    args = parser.parse_args(argv)
    if bool(args.expect) == args.discover:
        parser.error("give --expect OUTn:INm for each cable that is fitted, or --discover to only print what is found")

    try:
        _parse_expect(args.expect)
    except ValueError as e:
        parser.error(str(e))

    print("=== NeTV2 HDMI loopback trace ===")
    print(f"Port: {args.port}  Baud: {BAUD_RATE}  Waiting up to {args.timeout:.0f}s for a scan...")
    scan, text = read_scan(args.port, timeout=args.timeout)
    if args.raw:
        print("--- captured ---")
        print(repr(text))
        print("--- end ---")
    if scan is None:
        print(
            f"No whole report received ({len(text)} bytes captured), so nothing was judged. Is the hdmi_loopback"
            " bitstream loaded and the serial console stopped? --raw prints what arrived."
        )
        print("RESULT: ERROR")
        return 2

    mapping = build_mapping(scan)
    passed, conns = evaluate(mapping, expect=args.expect)
    print_report(scan, mapping, conns)
    print()
    if args.discover:
        print("RESULT: not judged (--discover)")
        return 0
    print("RESULT: {}".format("PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
