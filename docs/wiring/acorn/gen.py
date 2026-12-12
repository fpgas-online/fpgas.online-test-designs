# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow==12.3.0", "fonttools==4.65.0"]
# ///
# SPDX-License-Identifier: Apache-2.0
"""Acorn wiring sheets and pin tables, all from wiring.toml.

Run:  uv run gen.py           (writes generated/; --check compares instead, for CI)
The sheets are generated/acorn-wiring-*.svg, the tables generated/*.md (tables.py). See GOALS.md for
what the sheets have to show, and sheetlib.py for the layout checks that fail the build. Pillow and
fontTools are pinned, and the fonts are in docs/diagrams/fonts/, so the output is the same on every machine.

Wires whose pad is in the header column AWAY from the plugs reach it through the gap between two
rows of pins, the way a trace escapes a connector. That keeps every wire to two bends outside the
header and removes the long loops around it.
"""

import hashlib
import itertools
import random
import sys

import palette
import sheetlib
import tables
import wiring
from palette import role
from PIL import Image
from sheetlib import (
    BODY,
    BOX,
    FAINT,
    GOLD,
    GREY,
    HERE,
    INK,
    MUTED,
    OUT,
    P1_PINS,
    P2_PINS,
    PAPER,
    RED,
    SIGNALS,
    H,
    Sheet,
    W,
    label_of,
)

# The header placement each sheet was laid out with: the one with the fewest crossings, found by
# `gen.py --search`, which tries every nudge again (a few minutes).
NUDGE = {"pi5": 8, "blade": 8}

MARK = role("mark")  # highlight on photos: not a wire colour
MARK_EDGE, ON_MARK = role("mark-edge"), role("on-mark")  # its dark edge, and the words on a yellow tag
# A socket a picture is not about (issue 267): its outline in this light grey, which reads on the dark board of the
# photo. Its name sits above the photo on the paper, where this grey would not read (about 1.5:1 on the light
# theme), so the name is in MUTED, the grey of secondary text.
GREY_PART = role("render-muted")
LANE = 22
WIRE, HALO = 4.5, 9
CLEAR = 18  # a crossing stays this far from any corner; parallel runs stay this far apart


# ----------------------------------------------------------------------------------------------
# Routing
# ----------------------------------------------------------------------------------------------
def segments(path):
    return list(zip(path, path[1:], strict=False))


def crossings(paths):
    """(crossings, tracks two wires share, crossings too near a corner or runs too close) over every pair of wires."""
    cross = shared = tight = 0
    for a, b in itertools.combinations(paths, 2):
        for (p0, p1), (q0, q1) in itertools.product(segments(a), segments(b)):
            p_h, q_h = p0[1] == p1[1], q0[1] == q1[1]
            if p_h != q_h:
                (h0, h1), (v0, v1) = ((p0, p1), (q0, q1)) if p_h else ((q0, q1), (p0, p1))
                if min(h0[0], h1[0]) < v0[0] < max(h0[0], h1[0]) and min(v0[1], v1[1]) < h0[1] < max(v0[1], v1[1]):
                    cross += 1
                    # a crossing has to be two straight runs: not inside either wire's corner
                    clear = min(
                        v0[0] - min(h0[0], h1[0]),
                        max(h0[0], h1[0]) - v0[0],
                        h0[1] - min(v0[1], v1[1]),
                        max(v0[1], v1[1]) - h0[1],
                    )
                    if clear < CLEAR:
                        tight += 1
                continue
            axis, other = (0, 1) if p_h else (1, 0)
            apart = abs(p0[other] - q0[other])
            if apart < CLEAR:
                lo = max(min(p0[axis], p1[axis]), min(q0[axis], q1[axis]))
                hi = min(max(p0[axis], p1[axis]), max(q0[axis], q1[axis]))
                if hi - lo > -14:  # overlapping, or end to end with less than 14 px between them
                    if apart < HALO:
                        shared += 1
                    else:
                        tight += 1
    return cross, shared, tight


def route(wires, lanes):
    """Two bends per wire: out of the plug, along a lane of its own, into the header. Returns (paths, stats)."""

    def build(order):
        return [
            [w["start"], (lane, w["start"][1]), (lane, w["end"][1]), w["end"]]
            for w, lane in zip(wires, order, strict=True)
        ]

    def cost(order):
        paths = build(order)
        c, s, t = crossings(paths)
        return s * 1000 + t * 40 + c * 10 + sum(abs(p[1][0] - p[0][0]) for p in paths) / 5000

    rng = random.Random(1)
    best = None
    for _ in range(80):
        order = list(lanes)
        rng.shuffle(order)
        order = order[: len(wires)]
        spare = [x for x in lanes if x not in order]
        score, improved = cost(order), True
        while improved:
            improved = False
            for i, j in itertools.combinations(range(len(order)), 2):
                order[i], order[j] = order[j], order[i]
                s2 = cost(order)
                if s2 < score - 1e-9:
                    score, improved = s2, True
                else:
                    order[i], order[j] = order[j], order[i]
            for i in range(len(order)):
                for k, x in enumerate(spare):
                    old = order[i]
                    order[i] = x
                    s2 = cost(order)
                    if s2 < score - 1e-9:
                        score, improved, spare[k] = s2, True, old
                    else:
                        order[i] = old
        if best is None or score < best[0]:
            best = (score, list(order))
    paths = build(best[1])
    return paths, crossings(paths)


def rounded(path, r=9):
    d = [f"M{path[0][0]:.1f},{path[0][1]:.1f}"]
    for prev, cur, nxt in zip(path, path[1:], path[2:], strict=False):

        def toward(a, b, dist):
            length = abs(b[0] - a[0]) + abs(b[1] - a[1])
            t = min(dist, length / 2) / length if length else 0
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t

        a, b = toward(cur, prev, r), toward(cur, nxt, r)
        d.append(f"L{a[0]:.1f},{a[1]:.1f} Q{cur[0]:.1f},{cur[1]:.1f} {b[0]:.1f},{b[1]:.1f}")
    d.append(f"L{path[-1][0]:.1f},{path[-1][1]:.1f}")
    return " ".join(d)


def draw_wires(sh, wires, paths, wire=WIRE, halo=HALO):
    """Every wire, then every VERTICAL run again over a paper-coloured gap: verticals always pass over horizontals.

    A path is any run of horizontal and vertical pieces; `wire` and `halo` are the widths of the line and of the gap.
    """
    for p in paths:
        sh.wire_segments += [(a[0], a[1], b[0], b[1]) for a, b in segments(p)]
    for w, p in zip(wires, paths, strict=True):
        sh.add(
            f'<path d="{rounded(p)}" fill="none" stroke="{w["colour"]}" stroke-width="{wire}" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
        )
    for w, p in zip(wires, paths, strict=True):
        for (x, y0), (x1, y1) in segments(p):
            if x != x1 or abs(y1 - y0) < 40:
                continue
            lo, hi = min(y0, y1) + 11, max(y0, y1) - 11
            sh.add(f'<line x1="{x}" y1="{lo}" x2="{x}" y2="{hi}" stroke="{PAPER}" stroke-width="{halo}"/>')
            sh.add(
                f'<line x1="{x}" y1="{lo - 2}" x2="{x}" y2="{hi + 2}" stroke="{w["colour"]}" stroke-width="{wire}"/>'
            )


def arrow(sh, x, y, colour, direction):
    s = 7 * direction
    sh.add(
        f'<polygon points="{x - s:.1f},{y - 6} {x + s:.1f},{y} {x - s:.1f},{y + 6}" fill="{colour}" '
        f'stroke="{PAPER}" stroke-width="1.5"/>'
    )


# ----------------------------------------------------------------------------------------------
# Pieces
# ----------------------------------------------------------------------------------------------
def title_block(sh, kicker, title, subtitle, pins, numbering):
    sh.text(30, 34, kicker, 12, "bold", role("kicker"))
    sh.text(30, 66, title, 30, "bold")
    sh.text(30, 88, subtitle, 13, "regular", MUTED)
    w = sh.width(pins, 19, "mono") + 36
    sh.rect(W - 30 - w, 22, w, 38, fill=BODY, rx=7)
    sh.text(W - 30 - w / 2, 48, pins, 19, "mono", role("on-body"), "middle", box=(W - 30 - w, 22, W - 30, 60))
    sh.text(W - 30, 76, numbering, 12, "bold", INK, "end")
    sh.text(
        W - 30, 92, "openFPGALoader --cable libgpiod, in the order TDI : TDO : TCK : TMS", 11.5, "regular", MUTED, "end"
    )
    sh.add(f'<line x1="30" y1="102" x2="{W - 30}" y2="102" stroke="{INK}" stroke-width="1.5"/>')


def footer(sh, credit):
    msg = "Cut the VCC wire (pin 6) of BOTH cables: the Acorn's 3.3 V must never reach the host's header."
    w = sh.width(msg, 14, "bold") + 40
    sh.rect(30, H - 52, w, 30, fill=role("warn-fill"), stroke=RED, sw=1.5, rx=6)
    sh.text(50, H - 32, msg, 14, "bold", RED, box=(30, H - 52, 30 + w, H - 22))
    sh.text(W - 30, H - 38, "Every wire in the Molex cables is black: count from pin 1.", 12, "bold", INK, "end")
    sh.text(W - 30, H - 22, credit, 10, "regular", MUTED, "end")


def highlight(sh, rect):
    x, y, w, h = rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]
    sh.rect(x, y, w, h, stroke=MARK_EDGE, sw=5.5, rx=4)
    sh.rect(x, y, w, h, stroke=MARK, sw=3, rx=4)


def wedge(sh, a, b, down=False, under=False):
    """Zoom cone from rect a to rect b, kept faint so nothing oblique competes with the wires.

    down: a's bottom edge to b's top edge. under: a's bottom edge to b's left edge, for a b that is below
    and to the right of a, where the other two would cut across whatever sits between them.
    """
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    if under:
        pts = [(ax0, ay1), (bx0, by1), (bx0, by0), (ax1, ay1)]
    elif down:
        pts = [(ax0, ay1), (bx0, by0), (bx1, by0), (ax1, ay1)]
    elif bx0 >= ax1:
        pts = [(ax1, ay0), (bx0, by0), (bx0, by1), (ax1, ay1)]
    elif bx1 <= ax0:
        pts = [(ax0, ay0), (bx1, by0), (bx1, by1), (ax0, ay1)]
    elif by0 >= ay1:
        pts = [(ax0, ay1), (bx0, by0), (bx1, by0), (ax1, ay1)]
    else:
        pts = [(ax0, ay0), (bx0, by1), (bx1, by1), (ax1, ay0)]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    sh.add(f'<polygon points="{poly}" fill="{INK}" opacity="0.07"/>')
    sh.add(
        f'<path d="M{pts[0][0]:.1f},{pts[0][1]:.1f} L{pts[1][0]:.1f},{pts[1][1]:.1f} M{pts[3][0]:.1f},{pts[3][1]:.1f} '
        f'L{pts[2][0]:.1f},{pts[2][1]:.1f}" stroke="{INK}" stroke-width="1" opacity="0.3"/>'
    )


def plug_box(sh, x, y, w, name, what, pins, wire_side, pin1_at_top, note, row=31, head=50, unused=()):
    """Pico-EZmate plug, pins in physical order. `unused`: wires cut back on this carrier.

    Returns ({signal: attach point}, box rect).
    """
    h = head + 6 * row + 10
    sh.rect(x, y, w, h, fill=BOX, stroke=FAINT, sw=1.5, rx=8)
    sh.text(x + 14, y + 22, name, 15, "bold", box=(x, y, x + w, y + head))
    sh.text(x + 14 + sh.width(name, 15, "bold") + 8, y + 22, what, 13, "regular", MUTED, box=(x, y, x + w, y + head))
    sh.text(
        x + w - 14,
        y + 22,
        "pin 1 = the end nearest the M.2 edge",
        11,
        "regular",
        MUTED,
        "end",
        box=(x, y, x + w, y + head),
    )
    sh.text(x + 14, y + 40, note, 11.5, "regular", MUTED, box=(x, y, x + w, y + head))
    order = pins if pin1_at_top else pins[::-1]
    shell_x = x + 8 if wire_side == "left" else x + w - 8 - 40
    sh.rect(shell_x, y + head - 2, 40, 6 * row + 4, fill=BODY, rx=4)
    attach = {}
    for i, sig in enumerate(order):
        cy = y + head + row * i + row / 2
        n = pins.index(sig) + 1
        sh.rect(shell_x + 6, cy - 9, 28, 18, fill=GOLD, rx=2)
        sh.text(
            shell_x + 20,
            cy + 4.5,
            str(n),
            12.5,
            "bold",
            role("on-gold"),
            "middle",
            box=(shell_x + 6, cy - 9, shell_x + 34, cy + 9),
        )
        edge = x if wire_side == "left" else x + w
        inner = shell_x + 50 if wire_side == "left" else shell_x - 10
        anchor = "start" if wire_side == "left" else "end"
        rowbox = (x, cy - row / 2, x + w, cy + row / 2)
        if sig == "VCC":
            a, b = sh.tag(inner, cy, "VCC", RED, anchor=anchor)
            sh.text(
                b + 8 if wire_side == "left" else a - 8,
                cy + 4,
                "3.3 V: cut this wire",
                12,
                "bold",
                RED,
                anchor,
                box=rowbox,
            )
            stub = edge - 26 if wire_side == "left" else edge + 26
            sh.add(f'<line x1="{edge}" y1="{cy}" x2="{stub}" y2="{cy}" stroke="{RED}" stroke-width="4"/>')
            sh.add(
                f'<path d="M{stub - 7},{cy - 7} L{stub + 7},{cy + 7} M{stub - 7},{cy + 7} L{stub + 7},{cy - 7}" '
                f'stroke="{RED}" stroke-width="3"/>'
            )
            continue
        colour, _, desc = SIGNALS[sig]
        if sig in unused:
            a, b = sh.tag(inner, cy, label_of(sig), GREY, anchor=anchor)
            sh.text(
                b + 8 if wire_side == "left" else a - 8,
                cy + 4,
                f"{desc}: cut back, not connected",
                12,
                "regular",
                MUTED,
                anchor,
                box=rowbox,
            )
            stub = edge - 26 if wire_side == "left" else edge + 26
            sh.add(f'<line x1="{edge}" y1="{cy}" x2="{stub}" y2="{cy}" stroke="{GREY}" stroke-width="4"/>')
            sh.add(
                f'<path d="M{stub - 7},{cy - 7} L{stub + 7},{cy + 7} M{stub - 7},{cy + 7} L{stub + 7},{cy - 7}" '
                f'stroke="{MUTED}" stroke-width="3"/>'
            )
            continue
        a, b = sh.tag(inner, cy, label_of(sig), colour, anchor=anchor)
        sh.text(b + 8 if wire_side == "left" else a - 8, cy + 4, desc, 12, "regular", INK, anchor, box=rowbox)
        attach[sig] = (edge, cy)
    return attach, (x, y, x + w, y + h)


class Header:
    """A pin header, drawn once. `numbers[row]` = the pins of that row, left to right, as printed on the board."""

    def __init__(self, sh, x, y, numbers, pitch, pad, plugs_side):
        self.sh, self.x, self.y, self.pitch, self.pad, self.numbers = sh, x, y, pitch, pad, numbers
        self.cols = len(numbers[0])
        self.body = (x, y, x + self.cols * pitch, y + len(numbers) * pitch)
        self.near_col = 0 if plugs_side == "left" else self.cols - 1
        self.near_x = self.body[0] if plugs_side == "left" else self.body[2]
        self.far_x = self.body[2] if plugs_side == "left" else self.body[0]
        self.out = -1 if plugs_side == "left" else 1  # x direction pointing away from the header on the plug side
        self.where = {n: (r, c) for r, row in enumerate(numbers) for c, n in enumerate(row)}

    def centre(self, n):
        r, c = self.where[n]
        return self.x + self.pitch * c + self.pitch / 2, self.y + self.pitch * r + self.pitch / 2

    def is_near(self, n):
        return self.where[n][1] == self.near_col

    def draw_body(self, used, danger, housings):
        sh, pad = self.sh, self.pad
        sh.rect(self.body[0], self.body[1], self.body[2] - self.body[0], self.body[3] - self.body[1], fill=BODY, rx=6)
        for n in self.where:
            cx, cy = self.centre(n)
            rect = (cx - pad / 2, cy - pad / 2, cx + pad / 2, cy + pad / 2)
            sh.contain.append((rect, self.body, f"pad {n}"))
            fill = GOLD if n in used else (role("pad-danger") if n in danger else role("pad-unused"))
            sh.rect(rect[0], rect[1], pad, pad, fill=fill, rx=3, stroke=RED if n in danger else "none", sw=2)
            sh.text(
                cx,
                cy + pad * 0.17,
                str(n),
                pad * 0.5,
                "bold",
                role("on-gold") if n in used or n in danger else role("on-pad-unused"),
                "middle",
                box=rect,
            )
        for r0, r1 in housings:
            x0, y0 = self.body[0] - 7, self.y + self.pitch * r0 + 7
            w, h = self.cols * self.pitch + 14, self.pitch * (r1 - r0 + 1) - 14
            sh.rect(x0, y0, w, h, stroke=PAPER, sw=5, rx=9)
            sh.rect(x0, y0, w, h, stroke=INK, sw=2.5, rx=9, extra='stroke-dasharray="8 5"')

    def side_x(self, n, gap=13):
        """x just outside the body on pin n's own side, and the text anchor to use there.

        A single-column header has no sides of its own, so its notes go on the side away from the plugs.
        """
        left = self.out > 0 if self.cols == 1 else self.where[n][1] == 0
        return (self.body[0] - gap, "end") if left else (self.body[2] + gap, "start")

    def empty_mark(self, n):
        x, _ = self.side_x(n, 22)
        _, cy = self.centre(n)
        k = 6
        self.sh.add(
            f'<path d="M{x - k},{cy - k} L{x + k},{cy + k} M{x - k},{cy + k} L{x + k},{cy - k}" stroke="{RED}" '
            f'stroke-width="2.6"/>'
        )
        self.sh.keepouts.append(((x - k, cy - k, x + k, cy + k), f"the empty mark on pin {n}"))
        return x

    def note(self, n, text, colour=MUTED, face="regular", after_mark=False):
        x, anchor = self.side_x(n, 36 if after_mark else 13)
        _, cy = self.centre(n)
        self.sh.text(x, cy + 4, text, 11.5, face, colour, anchor)


def terminate(sh, hdr, wires):
    """Give every wire its end point on the header's plug side, and draw the run inside the header to the pad."""
    by_pin = {}
    for w in wires:
        by_pin.setdefault(w["pin"], []).append(w)
    inside = []
    for pin, group in by_pin.items():
        group.sort(key=lambda w: w["start"][1])
        cx, cy = hdr.centre(pin)
        offs = [0] if len(group) == 1 else [-1, 1]
        for w, o in zip(group, offs, strict=True):
            if hdr.is_near(pin):
                y = cy + o * 11
                w["end"] = (hdr.near_x, y)
                pad_edge = cx + hdr.out * hdr.pad / 2
                inside.append((w, [(hdr.near_x, y), (pad_edge + hdr.out * 6, y), (pad_edge, cy + o * 6)]))
            else:
                gy = cy - hdr.pitch / 2 + o * 11
                w["end"] = (hdr.near_x, gy)
                xm = (hdr.body[0] + hdr.body[2]) / 2 + o * hdr.out * 7  # the upper wire turns down nearer its pad
                pad_edge = cx + hdr.out * hdr.pad / 2
                inside.append((w, [(hdr.near_x, gy), (xm, gy), (xm, cy + o * 6), (pad_edge, cy + o * 6)]))
    return inside


def draw_inside(sh, inside):
    for w, pts in inside:
        d = rounded(pts, r=5)
        halo = role("halo-on-body")
        sh.add(f'<path d="{d}" fill="none" stroke="{halo}" stroke-width="{WIRE + 4}" stroke-linejoin="round"/>')
        sh.add(f'<path d="{d}" fill="none" stroke="{w["colour"]}" stroke-width="{WIRE}" stroke-linejoin="round"/>')


def wire_ends(sh, hdr, wires, names, plugs_side):  # names: {signal: what the host calls that pin}
    """On every wire: signal tag at the header, the host's name for that pin, the resistor, the direction arrow."""
    for w in wires:
        ex, ey = w["end"]
        side = hdr.out
        anchor = "end" if side < 0 else "start"
        a, b = sh.tag(ex + side * 13, ey, label_of(w["sig"]), w["colour"], anchor=anchor, on_wire=True, h=18, size=11.5)
        edge = a if side < 0 else b
        if names.get(w["sig"]):
            a, b = sh.tag(
                edge + side * 5,
                ey,
                names[w["sig"]],
                BOX,
                anchor=anchor,
                on_wire=True,
                h=18,
                size=10.5,
                fg=INK,
                stroke=role("box-edge"),
                pad=5,
            )
            edge = a if side < 0 else b
        if w["resistor"]:
            rw = sh.width(w["resistor"], 11, "bold") + 14
            rx0 = edge - 12 - rw if side < 0 else edge + 12
            sh.rect(rx0, ey - 9, rw, 18, fill=BOX, stroke=w["colour"], sw=2.5, rx=3)
            sh.text(
                rx0 + rw / 2,
                ey + 4,
                w["resistor"],
                11,
                "bold",
                w["colour"],
                "middle",
                box=(rx0, ey - 9, rx0 + rw, ey + 9),
                on_wire=True,
            )
        sx, sy = w["start"]
        step = 1 if plugs_side == "left" else -1
        ax = sx + step * 22
        if w["drive"] == "fpga":
            arrow(sh, ax, sy, w["colour"], step)
        elif w["drive"] == "pi":
            arrow(sh, ax, sy, w["colour"], -step)
        elif w["drive"] == "both":
            arrow(sh, ax - 7, sy, w["colour"], -1)
            arrow(sh, ax + 7, sy, w["colour"], 1)


def make_wires(plug_attach, mapping, carrier):
    """One dict per wire; "resistor" is the value printed on it, or None."""
    return [
        {
            "sig": sig,
            "pin": pin,
            "colour": SIGNALS[sig][0],
            "drive": SIGNALS[sig][1],
            "start": plug_attach[sig],
            "resistor": carrier.resistor_value if sig in carrier.resistors else None,
        }
        for sig, pin in mapping.items()
    ]


def legend(sh, x, y, resistor):  # resistor: the value to show in the key, or "" for none
    sh.text(x, y, "Reading the wires", 13, "bold")
    grey = MUTED  # a sample wire, of no colour of its own
    yy = y + 24
    sh.add(f'<line x1="{x}" y1="{yy}" x2="{x + 64}" y2="{yy}" stroke="{grey}" stroke-width="{WIRE}"/>')
    arrow(sh, x + 32, yy, grey, 1)
    sh.text(x + 76, yy + 4, "signal travels this way", 12)
    yy += 24
    sh.add(f'<line x1="{x}" y1="{yy}" x2="{x + 64}" y2="{yy}" stroke="{grey}" stroke-width="{WIRE}"/>')
    arrow(sh, x + 25, yy, grey, -1)
    arrow(sh, x + 39, yy, grey, 1)
    sh.text(x + 76, yy + 4, "either end may drive it", 12)
    yy += 24
    sh.add(
        f'<path d="M{x + 26},{yy - 6} L{x + 38},{yy + 6} M{x + 26},{yy + 6} L{x + 38},{yy - 6}" stroke="{RED}" '
        f'stroke-width="2.6"/>'
    )
    sh.text(x + 76, yy + 4, "nothing goes on this pin", 12)
    yy += 24
    sh.add(
        f'<rect x="{x + 4}" y="{yy - 9}" width="56" height="18" rx="7" fill="none" stroke="{INK}" '
        f'stroke-width="2.5" stroke-dasharray="8 5"/>'
    )
    sh.text(x + 76, yy + 4, "one Dupont housing", 12)
    if resistor:
        yy += 24
        rw = sh.width(resistor, 11, "bold") + 14
        sh.rect(x + 32 - rw / 2, yy - 9, rw, 18, fill=BOX, stroke=grey, sw=2.5, rx=3)
        sh.text(x + 32, yy + 4, resistor, 11, "bold", grey, "middle")
        sh.text(x + 76, yy + 4, "resistor in that wire,", 12)
        sh.text(x + 76, yy + 19, "at the housing end", 12)


ACORN_CONNECTORS = {
    "cw": (94, 550),
    "ccw": (550, 1006),
}  # photo rows from the top of the upper connector to the bottom of the lower


# The two sockets in acorn-cw.jpg, in photo pixels. A cable is plugged into P1 there, its wires leaving to the right.
ACORN_CW = {"P1": (6, 336, 128, 550), "P2": (10, 94, 128, 304)}


def acorn_photo_down(sh, x, y, w, size, crop=(0, 60, 290, 590), subject=None):
    """The connector end of the card turned so that the sockets are along the top and a plug's wires leave
    downwards: acorn-cw.jpg a quarter turn clockwise, so pin 1 of each socket and the M.2 edge are on the left.

    For a picture whose cable hangs down from the plug (steps.py). All the words are above the photo, at
    `size`, so that a zoom cone can leave a socket downwards without crossing any. `crop` is in acorn-cw.jpg's
    own pixels. `subject`: the one socket the picture is about. It is highlighted, with its pin 1, and the other
    is only a grey outline and its name, so the two are not confused (issue 267). With no subject, the picture
    is about both and both are highlighted. Each socket is drawn in a `socket-<name>` group. Returns
    ({socket: its rect}, the photo's (x, y, w, h)).
    """
    if subject is not None and subject not in ACORN_CW:
        raise ValueError(f"no socket {subject!r} on the card: the sockets are {sorted(ACORN_CW)}")
    (px, py, pw, ph), k = sh.photo("acorn-cw.jpg", x, y, w, crop=crop, turn=Image.Transpose.ROTATE_270)
    row = size * 1.45  # the height of a line of tags
    sockets = {}
    for name, (x0, y0, x1, y1) in ACORN_CW.items():
        # a quarter turn clockwise takes (x, y) of the crop to (crop height - y, x)
        rect = (px + (crop[3] - y1) * k, py + (x0 - crop[0]) * k, px + (crop[3] - y0) * k, py + (x1 - crop[0]) * k)
        sockets[name] = rect
        sh.add(f'<g id="socket-{name}">')  # test_steps.py reads this back
        if subject in (None, name):
            highlight(sh, rect)
            _, b = sh.tag(rect[0], py - row / 2 - 5, "pin 1", BOX, size=size, h=row, fg=INK, stroke=INK, pad=5)
            sh.tag(b + 6, py - row / 2 - 5, name, MARK, size=size, h=row, fg=ON_MARK, stroke=MARK_EDGE, pad=7)
            sh.add(f'<path d="M{rect[0] + 4},{py - 5} v9" stroke="{INK}" stroke-width="2.5"/>')  # pin 1 is at this end
        else:
            sh.rect(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], stroke=GREY_PART, sw=2.5, rx=4)
            sh.text(rect[0], py - row / 2 - 5 + size * 0.35, name, size, "bold", MUTED)
        sh.add("</g>")
    ty = py - row - 14
    sh.add(f'<path d="M{px},{ty - size * 0.32} l{size * 0.7},{-size * 0.4} l0,{size * 0.8} z" fill="{MUTED}"/>')
    sh.text(px + size, ty, "M.2 edge connector", size, "bold", MUTED)
    sh.text(px + pw, ty, "Acorn underside", size, "bold", INK, "end")
    return sockets, (px, py, pw, ph)


def acorn_photo(sh, x, centre_y, w, rotation):
    """The connector end of the card, connectors facing the plugs, the pair centred on `centre_y`.

    Returns the two highlight rects (P1, P2).
    """
    top, bottom = ACORN_CONNECTORS[rotation]
    k = w / Image.open(HERE / "photos" / f"acorn-{rotation}.jpg").width
    (ax, ay, _aw, ah), k = sh.photo(f"acorn-{rotation}.jpg", x, centre_y - (top + bottom) / 2 * k, w)
    if rotation == "cw":  # connectors on the left edge, P2 on top, pin 1 at the bottom, M.2 edge below
        p1, p2 = ((ax + x0 * k, ay + y0 * k, ax + x1 * k, ay + y1 * k) for x0, y0, x1, y1 in ACORN_CW.values())
        sh.text(x + w / 2, ay - 25, "Acorn underside, the end", 12.5, "bold", INK, "middle")
        sh.text(x + w / 2, ay - 10, "away from the M.2 edge", 12.5, "bold", INK, "middle")
        sh.text(x + w / 2, ay + ah + 17, "M.2 edge connector this way", 11.5, "bold", MUTED, "middle")
        sh.add(f'<path d="M{x + w / 2 - 7},{ay + ah + 24} l14,0 l-7,10 z" fill="{MUTED}"/>')
    else:  # connectors on the right edge, P1 on top, pin 1 at the top, M.2 edge above
        p1 = (ax + 394 * k, ay + 550 * k, ax + 516 * k, ay + 764 * k)
        p2 = (ax + 394 * k, ay + 796 * k, ax + 512 * k, ay + 1006 * k)
        sh.text(x + w / 2, ay + ah + 17, "Acorn underside, the end", 12.5, "bold", INK, "middle")
        sh.text(x + w / 2, ay + ah + 17 + 15, "away from the M.2 edge", 12.5, "bold", INK, "middle")
        sh.text(x + w / 2, ay - 10, "M.2 edge connector this way", 11.5, "bold", MUTED, "middle")
        sh.add(f'<path d="M{x + w / 2 - 7},{ay - 26} l14,0 l-7,-10 z" fill="{MUTED}"/>')
    for rect, name in ((p1, "P1"), (p2, "P2")):
        highlight(sh, rect)
        inward = rect[2] + 5 if rotation == "cw" else rect[0] - 5
        anchor = "start" if rotation == "cw" else "end"
        sh.tag(inward, (rect[1] + rect[3]) / 2, name, MARK, size=12, h=19, anchor=anchor, fg=ON_MARK, stroke=MARK_EDGE)
        pin1_y = rect[3] - 9 if rotation == "cw" else rect[1] + 9
        sh.tag(inward, pin1_y, "1", BOX, size=10, h=15, anchor=anchor, fg=INK, stroke=INK, pad=4)
    return p1, p2


# Where each header of the blade is, in photo pixels: in blade.jpg (the whole board) and in blade-port.jpg.
BLADE_BOARD = {"ext": (2388, 334, 2484, 494), "uart": (2494, 336, 2546, 470)}
BLADE_HEADERS = {"ext": (1228, 100, 1466, 488), "uart": (1484, 120, 1566, 408)}


def blade_photos(sh, x, y, w, inset, only=None, title=12.5, beside=False):
    """The Compute Blade from above at (x, y), `w` wide, and under it a close-up of its two headers at
    `inset` = (x, y, width), with the headers highlighted.

    only: highlight just this header, on the board and in the close-up. title: the size of the words above
    the board, or 0 for none. beside: the close-up is beside the board, not under it. Returns ({header key:
    highlight rect in the close-up}, the close-up's (x, y, w, h)).
    """
    (px, py, _pw, _ph), k = sh.photo("blade.jpg", x, y, w)
    if title:
        sh.text(x, y - 12, "Compute Blade, from above", title, "bold")
    x0, y0, x1, y1 = (2378, 336, 2530, 496) if only is None else BLADE_BOARD[only]  # both headers, or the one
    strip_hl = (px + x0 * k, py + y0 * k, px + x1 * k, py + y1 * k)
    highlight(sh, strip_hl)
    # Only the two headers and the numbers printed round them. The legends above them are left out: cropped,
    # the UART legend ("1 5V 2 GND 3 TX 4 RX") would sit over the Extension Port and read as its pinout.
    crop = (1215, 40, 1640, 500)
    (ix, iy, iw, ih), ki = sh.photo("blade-port.jpg", *inset, crop=crop)
    hl = {
        key: (
            ix + (x0 - crop[0]) * ki,
            iy + (y0 - crop[1]) * ki,
            ix + (x1 - crop[0]) * ki,
            iy + (y1 - crop[1]) * ki,
        )
        for key, (x0, y0, x1, y1) in BLADE_HEADERS.items()
        if only in (None, key)
    }
    for rect in hl.values():
        highlight(sh, rect)
    wedge(sh, strip_hl, (ix, iy, ix + iw, iy + ih), down=not beside)
    return hl, (ix, iy, iw, ih)


# The photo credits of each carrier's pictures: the sheets' footers and the step pictures.
CREDITS = {
    "pi5": f"Photos: {wiring.CARRIERS['pi5'].hat.credit}, RHS Research (LiteFury underside; the Acorn is the same PCB)",
    "blade": "Photos: Uptime Lab (Compute Blade), RHS Research (LiteFury underside; the Acorn is the same PCB)",
}


# ----------------------------------------------------------------------------------------------
# From wiring.toml to the drawing
# ----------------------------------------------------------------------------------------------
def pin_label(name):
    return name.replace("3.3V", "3.3 V").replace("5V", "5 V")


def is_5v(name):
    return pin_label(name) == "5 V"


def draw_header(hdr, carrier, key, drawn):
    """Body, housings, empty marks and pin notes for header `key`, from the carrier's data.

    A pin gets an empty mark if it is 5 V, or inside a housing with no wire on it. Every marked pin, and
    every 3.3 V pin, is named beside it.
    """
    data = carrier.headers[key]
    used = set(carrier.mapping(key).values())
    danger = {n for n in drawn if is_5v(data.pins.get(n, {}).get("name", ""))}
    row = {n: r for r, pins in enumerate(hdr.numbers) for n in pins}
    housings = [(row[a], row[b]) for a, b in data.housings]
    hdr.draw_body(used, danger, housings)
    in_housing = {n for a, b in data.housings for n in range(a, b + 1)}
    for n in sorted(drawn):
        name = data.pins.get(n, {}).get("name")
        if n in used or name is None:
            continue
        marked = n in danger or n in in_housing
        if marked:
            hdr.empty_mark(n)
        if marked or pin_label(name) == "3.3 V":
            hdr.note(
                n,
                pin_label(name),
                RED if n in danger else MUTED,
                "bold" if n in danger else "regular",
                after_mark=marked,
            )


def housing_note(carrier, connector):
    """ "to a 2×3 Dupont housing on header pins 5 to 10": the housing the connector's wires go into."""
    for s in wiring.CONNECTORS[connector]["pins"]:
        if s in carrier.wires:
            key, pin = carrier.wires[s]
            data = carrier.headers[key]
            a, b = next((a, b) for a, b in data.housings if a <= pin <= b)
            return f"to a {data.columns}×{(b - a + 1) // data.columns} Dupont housing on {data.short} pins {a} to {b}"
    raise wiring.WiringError(f"{carrier.key}: nothing on {connector} is wired")


# ----------------------------------------------------------------------------------------------
# The two sheets
# ----------------------------------------------------------------------------------------------
def pi5(nudge=0):
    c = wiring.CARRIERS["pi5"]
    hat = c.hat
    sh = Sheet()
    title_block(
        sh,
        "ACORN WIRING  ·  RASPBERRY PI 5",
        "SQRL Acorn to Raspberry Pi 5",
        f"{hat.name} on a Pi 5. An Acorn needs PCIe, which a Pi 4 or older does not have.",
        f"--pins {c.jtag_pins}",
        "These are GPIO numbers, not header pin numbers",
    )

    # As wide as fits 380 px, and no taller than 470: the legend is below it.
    im_w, im_h = Image.open(HERE / "photos" / hat.photo).size
    (px, py, _pw, ph), k = sh.photo(hat.photo, 30, 150, min(380, 470 * im_w / im_h))
    sh.text(30, 138, f"Pi 5 with the {hat.name}, from above", 12.5, "bold")
    sh.text(30, py + ph + 18, "The header pins come up through the HAT along this edge", 11.5, "regular", MUTED)
    sh.text(30, py + ph + 33, "(shown here without the stacking header fitted).", 11.5, "regular", MUTED)
    hl = tuple(v * k + (px, py)[i % 2] for i, v in enumerate(hat.pin1_box))
    highlight(sh, hl)
    sh.tag(hl[0] - 5, hl[1] + 10, "pin 1", BOX, size=10, h=15, anchor="end", fg=INK, stroke=INK, pad=4)

    pitch, pad, rows = 48, 26, 13
    numbers = [(2 * r + 1, 2 * r + 2) for r in range(rows)]
    mapping = c.mapping("gpio")
    hdr = Header(sh, 556, 170 + nudge, numbers, pitch, pad, "right")
    wedge(sh, hl, hdr.body)
    draw_header(hdr, c, "gpio", {n for pair in numbers for n in pair})
    sh.text(hdr.x + pitch, hdr.y - 12, "40-pin header, pins 1 to 26", 12, "bold", INK, "middle")
    sh.text(hdr.x + pitch, hdr.body[3] + 18, "pins 27 to 40: not used", 11, "regular", MUTED, "middle")

    p1_hl, p2_hl = acorn_photo(
        sh, 1400, (176 + 716) / 2, 172, "cw"
    )  # midway between the P2 box's top and the P1 box's bottom
    p2_at, p2_box = plug_box(
        sh, 1076, 176, 300, "P2", "I/O", P2_PINS, "left", False, housing_note(c, "P2"), unused=c.unused("P2")
    )
    p1_at, p1_box = plug_box(
        sh, 1076, 470, 300, "P1", "JTAG", P1_PINS, "left", False, housing_note(c, "P1"), unused=c.unused("P1")
    )
    wedge(sh, p2_hl, p2_box)
    wedge(sh, p1_hl, p1_box)

    wires = make_wires({**p2_at, **p1_at}, mapping, c)
    inside = terminate(sh, hdr, wires)
    lanes = [hdr.body[2] + 164 + 18 * i for i in range(12)]
    paths, (cross, shared, tight) = route(wires, lanes)
    assert shared == 0, f"pi5: {shared} shared tracks"
    draw_wires(sh, wires, paths)
    draw_inside(sh, inside)
    wire_ends(sh, hdr, wires, {s: c.tag(s) for s in mapping}, "right")

    legend(sh, 40, 700, c.resistor_value if c.resistors else "")
    footer(sh, CREDITS["pi5"])
    sh.check("pi5")
    return sh.svg(), cross + 3 * tight


def blade(nudge=0):
    c = wiring.CARRIERS["blade"]
    sh = Sheet()
    title_block(
        sh,
        "ACORN WIRING  ·  COMPUTE BLADE",
        "SQRL Acorn to Compute Blade",
        "Pins carry the numbers printed on the blade: Extension Port 1 to 5 left, 6 to 10 right; UART 1 to 4.",
        f"--pins {c.jtag_pins}",
        "These are GPIO (IO) numbers, not the printed pin numbers",
    )

    hl, (_ix, iy, _iw, ih) = blade_photos(sh, 30, 142, 500, (30, 250, 360))
    port_hl, uart_hl = hl["ext"], hl["uart"]

    pitch, pad = 64, 32
    p1_map, p2_map = c.mapping("ext"), c.mapping("uart")
    uart = Header(sh, 640, 150, c.headers["uart"].grid(*c.headers["uart"].housings[0]), pitch, pad, "right")
    port = Header(sh, 560, 470 + nudge, c.headers["ext"].grid(*c.headers["ext"].housings[0]), pitch, pad, "right")
    wedge(sh, uart_hl, uart.body)
    wedge(sh, port_hl, port.body, under=True)
    sh.tag(
        (port_hl[0] + port_hl[2]) / 2,
        iy + ih + 14,
        "Extension Port",
        BOX,
        size=10.5,
        h=17,
        anchor="middle",
        fg=INK,
        stroke=INK,
        pad=6,
    )
    sh.tag(uart_hl[2], iy + ih + 14, "UART", BOX, size=10.5, h=17, anchor="end", fg=INK, stroke=INK, pad=6)
    # Full-length housings (wiring.toml): a shorter one fits shifted along the header, and shifted,
    # a GND wire meets 5 V.
    draw_header(uart, c, "uart", set(c.headers["uart"].pins))
    draw_header(port, c, "ext", set(c.headers["ext"].pins))
    sh.text(uart.x + pitch / 2, uart.y - 12, c.headers["uart"].name, 12, "bold", INK, "middle")
    sh.text(port.x + pitch, port.y - 12, c.headers["ext"].name, 12, "bold", INK, "middle")

    p1_hl, p2_hl = acorn_photo(
        sh, 1400, (176 + 716) / 2, 172, "cw"
    )  # midway between the P2 box's top and the P1 box's bottom
    p2_at, p2_box = plug_box(
        sh, 1076, 176, 300, "P2", "I/O", P2_PINS, "left", False, housing_note(c, "P2"), unused=c.unused("P2")
    )
    p1_at, p1_box = plug_box(
        sh, 1076, 470, 300, "P1", "JTAG", P1_PINS, "left", False, housing_note(c, "P1"), unused=c.unused("P1")
    )
    wedge(sh, p2_hl, p2_box)
    wedge(sh, p1_hl, p1_box)

    p1_wires = make_wires(p1_at, p1_map, c)
    p2_wires = make_wires(p2_at, p2_map, c)
    inside = terminate(sh, port, p1_wires) + terminate(sh, uart, p2_wires)
    wires = p1_wires + p2_wires
    lanes = [max(uart.body[2], port.body[2]) + 170 + 18 * i for i in range(9)]
    paths, (cross, shared, tight) = route(wires, lanes)
    assert shared == 0, f"blade: {shared} shared tracks"
    draw_wires(sh, wires, paths)
    draw_inside(sh, inside)
    wire_ends(sh, port, p1_wires, {s: c.tag(s) for s in p1_map}, "right")
    wire_ends(sh, uart, p2_wires, {s: c.tag(s) for s in p2_map}, "right")

    sh.text(1076, 752, "Mark pin 1 on both housings.", 12.5, "bold", RED)
    sh.text(1076, 769, "Turned round, either one puts 5 V on a signal wire.", 12, "regular", RED)
    legend(sh, 40, 700, c.resistor_value if c.resistors else "")
    footer(sh, CREDITS["blade"])
    sh.check("blade")
    return sh.svg(), cross + 3 * tight


SHEETS = {"pi5": ("acorn-wiring-pi5.svg", pi5), "blade": ("acorn-wiring-computeblade.svg", blade)}


def build(search=False):
    """{file name: contents} for everything in generated/ except the PNGs (render.py makes those)."""
    out = {}
    for name, (fname, fn) in SHEETS.items():
        # A plug row and a header row at nearly the same height would share a track. --search nudges the
        # header down a few pixels at a time and keeps the placement with the fewest crossings.
        best = None
        for nudge in range(0, 24, 2) if search else [NUDGE[name]]:
            try:
                svg, score = fn(nudge)
            except AssertionError as e:
                print(f"  {name} nudge {nudge}: {e}")
                continue
            print(f"  {name} nudge {nudge}: score {score} (crossings + 3 x tight spots)")
            if best is None or score < best[1]:
                best = (svg, score, nudge)
        if best is None:
            raise SystemExit(f"{name}: no header placement routes without two wires sharing a track")
        out[fname] = best[0]
        print(f"{fname}: {len(best[0]) // 1024} KiB, routing score {best[1]}, header nudged {best[2]} px")
    out.update(tables.build())
    import steps  # here, not at the top: steps draws with the pieces above, so it imports this module

    out.update(steps.build())
    import check  # the same: it shows steps' cavity pictures again and draws with their pieces

    out.update(check.build())
    return themed(out)


def themed(files):
    """Every drawing twice: its light SVG under its own name, its dark SVG beside it as <name>-dark.svg.

    The drawings come with their colours as palette.py's tokens; the two differ only in the colours and in
    the words for the dark sheet only."""
    out = {}
    for name, text in files.items():
        if name.endswith(".svg"):
            out[name] = palette.resolve(text, "light")
            out[palette.dark_name(name)] = palette.resolve(text, "dark")
        else:
            out[name] = text
    return out


def light_report():
    """The text of the LIGHT sheets short of 4.5:1, one line per colour pair: reported, not a failure.

    The dark sheets are held to their contrast by Sheet.check(); the light ones keep the colours they were drawn
    with before there was a dark sheet, and changing those is a change of its own."""
    pairs = {}
    for name, s, _size, fill, bg, ratio, _need in sheetlib.LIGHT_SHORT:
        pair = pairs.setdefault((round(ratio, 2), fill, bg), [0, set(), s])
        pair[0] += 1
        pair[1].add(name)
    if not pairs:
        return
    print(f"light sheets: text under {sheetlib.TEXT_SMALL}:1 (reported, not a failure):")
    for (ratio, fill, bg), (count, names, example) in sorted(pairs.items()):
        print(f"  {ratio:5.2f}  {fill} on {bg}: {count} texts in {len(names)} drawings, e.g. {example!r}")


def stale_pngs(files, out):
    """What is wrong with the PNGs in `out`, a line each: png-sources.sha256 (render.py) must hold the hash of every
    SVG of `files` and of the PNG rendered from it, and the committed PNG must be that file. No other PNG belongs."""
    listed = out / "png-sources.sha256"
    recorded = {}
    for line in listed.read_text().splitlines() if listed.exists() else ():
        digest, name = line.split()
        recorded[name] = digest
    svgs = [f for f in files if f.endswith(".svg")]
    bad = []
    for svg in svgs:
        png = svg[:-4] + ".png"
        if recorded.get(svg) != hashlib.sha256(files[svg].encode()).hexdigest():
            bad.append(f"{png} (rendered from an older {svg}; run render.py)")
        elif not (out / png).exists():
            bad.append(f"{png} (missing; run render.py)")
        elif recorded.get(png) != hashlib.sha256((out / png).read_bytes()).hexdigest():
            bad.append(f"{png} (not the file render.py wrote; run render.py)")
    expected = {svg[:-4] + ".png" for svg in svgs}
    bad += [f"{p.name} (no drawing of that name)" for p in out.glob("*.png") if p.name not in expected]
    unknown = sorted(recorded.keys() - expected - set(svgs))
    bad += [f"png-sources.sha256 (lists {name}, which is no drawing; run render.py)" for name in unknown]
    return bad


def main(argv):
    files = build(search="--search" in argv)
    light_report()
    if "--check" in argv:
        stale = [f for f, text in files.items() if not (OUT / f).exists() or (OUT / f).read_text() != text]
        stale += [p.name for p in OUT.glob("*") if p.suffix in (".svg", ".md") and p.name not in files]
        stale += stale_pngs(files, OUT)
        if stale:
            raise SystemExit(
                "generated/ is out of date with wiring.toml or the generator; run `uv run gen.py` and commit:\n  "
                + "\n  ".join(sorted(stale))
            )
        print("generated/ is up to date")
        return
    OUT.mkdir(exist_ok=True)
    for f, text in files.items():
        (OUT / f).write_text(text)
    print(f"wrote {len(files)} files to {OUT.relative_to(HERE)}/; run render.py for the PNGs")


if __name__ == "__main__":
    main(sys.argv[1:])
