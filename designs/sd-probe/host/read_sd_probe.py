#!/usr/bin/env python3
"""Read the NeTV2 SD-bus activity probe over the FPGA UART.

The FPGA runs the matching ``sd_probe`` bitstream: it watches the six SD-card
bus lines (CLK, CMD, DAT0-3) as inputs and, once per window, transmits a
9-byte frame at 115200 baud on the FPGA UART (E14 -> RPi GPIO15):

    0x55 0xAA <clk> <cmd> <dat0> <dat1> <dat2> <dat3> <levels>

Each ``<line>`` byte is a saturating count of the signal edges seen on that
line during the window — i.e. how much that SD line is being driven. A board
with something actively driving its SD bus (an SD card being clocked, or an
external device cabled into the SD pins) shows high counts; an empty slot
sits quiet (all zero, lines idle-high). ``<levels>`` is a bitmask of the
current line levels (bit0=clk .. bit5=dat3), a static fallback signal.

Usage (on the RPi, FPGA already programmed):
    sudo python3 read_sd_probe.py --port /dev/serial0 --seconds 4

Compare the printed activity across the pool: the board with the SD card
cabled in is the one that is not quiet.
"""

import argparse
import sys
import time

MARKER = b"\x55\xaa"
FRAME_LEN = 9  # marker(2) + 7 payload
BAUD = 115200
FIELDS = ("clk", "cmd", "d0", "d1", "d2", "d3", "levels")
BUS_LINES = ("clk", "cmd", "d0", "d1", "d2", "d3")  # edge-counted lines (levels excluded)


# -- Parsing ---------------------------------------------------------------------


def parse_frames(data):
    """Return the list of complete frames in *data*, in order.

    A frame is ``0x55 0xAA`` followed by 7 payload bytes. Bytes equal to the
    marker values may occur inside a payload; the parser only ever advances by
    a whole frame after a successful match, and otherwise by one byte, so a
    stray ``0x55`` cannot desync the real frames that follow.
    """
    frames = []
    i = 0
    n = len(data)
    while i + FRAME_LEN <= n:
        if data[i] == 0x55 and data[i + 1] == 0xAA:
            payload = data[i + 2 : i + FRAME_LEN]
            frames.append(dict(zip(FIELDS, payload)))
            i += FRAME_LEN
        else:
            i += 1
    return frames


def activity_score(frame):
    """Total edge count across the six SD bus lines in one frame."""
    return sum(frame[line] for line in BUS_LINES)


def summarise(per_host):
    """Classify hosts into active / quiet from their captured frames.

    A host is *active* if any captured frame shows a non-zero edge count on
    the SD bus (the driver may be bursty, so the max frame wins). Returns a
    dict with ``active`` (sorted list), ``quiet`` (sorted list) and ``scores``
    (host -> peak activity score).
    """
    scores = {}
    for host, frames in per_host.items():
        scores[host] = max((activity_score(f) for f in frames), default=0)
    active = sorted(h for h, s in scores.items() if s > 0)
    quiet = sorted(h for h, s in scores.items() if s == 0)
    return {"active": active, "quiet": quiet, "scores": scores}


def levels_str(frame):
    lv = frame["levels"]
    return " ".join(f"{name}={'H' if (lv >> i) & 1 else 'L'}" for i, name in enumerate(BUS_LINES))


# -- Serial capture --------------------------------------------------------------


def _open_serial(port, baud):
    import serial  # pyserial; imported here so the parser is testable without it

    return serial.Serial(port, baud, timeout=0.5)


def capture(port, seconds=4.0, baud=BAUD):
    """Capture serial for *seconds* and return the parsed frames."""
    data = bytearray()
    deadline = time.monotonic() + seconds
    with _open_serial(port, baud) as ser:
        ser.reset_input_buffer()
        while time.monotonic() < deadline:
            chunk = ser.read(256)
            if chunk:
                data += chunk
    return parse_frames(bytes(data))


def print_report(frames):
    if not frames:
        print("No probe frames received. Is the sd_probe bitstream loaded and the console freed?")
        return None
    peak = max(frames, key=activity_score)
    score = activity_score(peak)
    print(f"frames={len(frames)}  peak activity score={score}")
    print("  peak edge counts: " + "  ".join(f"{ln}={peak[ln]}" for ln in BUS_LINES))
    print(f"  line levels:      {levels_str(peak)}")
    print("VERDICT: " + ("ACTIVE — SD bus is being driven here" if score > 0 else "quiet — SD bus idle"))
    return score


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read the NeTV2 SD-bus activity probe")
    parser.add_argument("--port", default="/dev/serial0", help="FPGA UART (default /dev/serial0)")
    parser.add_argument("--seconds", type=float, default=4.0, help="capture duration")
    args = parser.parse_args(argv)

    print(f"=== SD-bus probe on {args.port} ({args.seconds:.0f}s) ===")
    frames = capture(args.port, seconds=args.seconds)
    score = print_report(frames)
    return 0 if score else 1


if __name__ == "__main__":
    sys.exit(main())
