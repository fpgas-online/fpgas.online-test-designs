# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow==12.3.0"]
# ///
# SPDX-License-Identifier: Apache-2.0
"""Measure the HAT photo the sheets draw on (wiring.toml [carriers.pi5.hat] `photo`), in photo pixels.

The photo is Waveshare's dimension drawing of the PoE M.2 HAT+ (B), cut and turned by prep_photos.py: header
on the right edge, pin 1 at the top. Everything wiring.toml says about where things are in it comes from here:

* the scale, from the four HAT mounting holes, whose 58.00 × 49.00 mm pitch the drawing prints: one down the
  photo from the 58.00 mm and one across it from the 49.00 mm, refused if they are more than 1 % apart. The pixel
  values are worked out with the one down the photo; the millimetres use each along its own axis;
* which way up it is, proved and not assumed: the holes are 3.50 mm in from one end of the 85.00 mm board and
  23.50 mm in from the other (the drawing's figures), and pin 1 is at the 3.50 mm end (Raspberry Pi's header);
* the header: every pad of its 2 × 20 pins found in the photo, and the two column centres, the first row's
  centre and the pitch fitted to them. The pitch is checked against 2.54 mm at the holes' scale, and the odd
  column (pin 1's) against the board edge: on a Raspberry Pi it is the inner one;
* the M.2 socket, a grey moulding on the black board, boxed where it is;
* the four M.2 standoffs, silver discs in a line down the board, for 2230, 2242, 2260 and 2280 cards: found by
  their spacing, 12, 18 and 20 mm (the difference between those lengths), and the one farthest from the socket,
  2280's, boxed;
* from those, the boxes the drawings use: `pin1_box` (pins 1 to 26 on the wiring sheet), `crop` (the strip of
  the header the cable pictures show), `m2_slot` and `card_standoff`.

Run: uv run docs/wiring/acorn/measure_hat.py           prints the values, as wiring.toml has them
     uv run docs/wiring/acorn/measure_hat.py --mm      prints the figures geometry.toml has, in millimetres
     uv run docs/wiring/acorn/measure_hat.py --check   fails unless wiring.toml has exactly these
     (--mm and --check together: the millimetres are printed, then wiring.toml is checked)
test_wiring.py runs the check too.
"""

import itertools
import pathlib
import sys

import tomllib
from PIL import Image, ImageFilter

HERE = pathlib.Path(__file__).parent

# What Waveshare print on the (B)'s dimension drawing, in millimetres.
HOLE_PITCH_LONG, HOLE_PITCH_SHORT = 58.00, 49.00
HOLE_EDGE, BOARD_LONG = 3.50, 85.00
PIN_PITCH = 2.54  # the Raspberry Pi 40-pin header's
STANDOFF_GAPS = (12, 18, 20)  # 2230 to 2242 to 2260 to 2280, in mm
ROWS = 20
PAD = 62  # blurred, a pad is brighter than this and the board between two pads darker


def blobs(mask, w, h, min_px):
    """Connected True regions of `mask` (a flat list, row by row): [(x0, y0, x1, y1, size)]."""
    seen = bytearray(w * h)
    out = []
    for start in range(w * h):
        if not mask[start] or seen[start]:
            continue
        seen[start] = 1
        stack, size = [start], 0
        x0, y0, x1, y1 = w, h, 0, 0
        while stack:
            i = stack.pop()
            size += 1
            x, y = i % w, i // w
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            for j in (i - 1 if x else -1, i + 1 if x < w - 1 else -1, i - w, i + w):
                if 0 <= j < w * h and mask[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
        if size >= min_px:
            out.append((x0, y0, x1, y1, size))
    return out


def centre(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def fit_line(points):
    """Least squares a + b·i over [(i, v)]: (a, b, worst residual)."""
    n = len(points)
    si = sum(i for i, _ in points)
    sv = sum(v for _, v in points)
    sii = sum(i * i for i, _ in points)
    siv = sum(i * v for i, v in points)
    b = (n * siv - si * sv) / (n * sii - si * si)
    a = (sv - b * si) / n
    return a, b, max(abs(a + b * i - v) for i, v in points)


def check_pin1_is_inner(path, columns, left, right):
    """Refuse a header whose odd column (pin 1's) is not the inner one, as it is on a Raspberry Pi.

    `columns` holds the two columns' centres as photo pixel coordinates, pin 1's first: the order `measure` returns
    and the drawings use. `left` and `right` are the board's first and last dark pixel across the photo. Each
    column's distance is to the nearer of the board's two edges, so a header at the other edge, its columns in the
    same order (mirrored), has its first column nearer an edge and is refused. Distances are between pixel
    boundaries, as in `measure`: a column's centre is the middle of its pixel, the right edge one past the last dark
    pixel.

    In `measure` this check does not catch a mirrored photo: the pads are searched for only by the right-hand edge,
    so `measure` stops first, with "the header is not on the right", and the two columns it does find are both
    nearer that edge, pin 1's the inner one. The check holds the order `measure` returns to the Raspberry Pi's, and
    test_wiring.py calls it with wiring.toml's columns mirrored to show that it can fail."""
    edge = [min(x + 0.5 - left, right + 1 - (x + 0.5)) for x in columns]
    if not edge[0] > edge[1]:
        raise SystemExit(
            f"{path}: the odd column (pin 1's) is {edge[0]:.1f} px from the board's nearer edge and the even one "
            f"{edge[1]:.1f}: on a Raspberry Pi the odd column is the inner one (is the photo mirrored?)"
        )


def measure(path):
    im = Image.open(path).convert("L")
    w, h = im.size
    lum = list(im.get_flattened_data())

    # The four mounting holes: white silkscreen rings about 6 mm across on the black board, each round a hole the
    # paper shows through (white at its centre, where an M.2 standoff of the same size is dark).
    rings = [
        b
        for b in blobs([v > 200 for v in lum], w, h, 400)
        if 40 <= b[2] - b[0] <= 62
        and 40 <= b[3] - b[1] <= 62
        and lum[round(centre(b)[1]) * w + round(centre(b)[0])] > 230
    ]
    if len(rings) != 4:
        raise SystemExit(f"{path}: {len(rings)} mounting-hole rings found, not 4: {rings}")
    holes = sorted(centre(b) for b in rings)
    (lt, lb), (rt, rb) = sorted(holes[:2], key=lambda p: p[1]), sorted(holes[2:], key=lambda p: p[1])
    long_px = ((lb[1] - lt[1]) + (rb[1] - rt[1])) / 2  # down the photo: the 58.00 mm pitch
    short_px = ((rt[0] - lt[0]) + (rb[0] - lb[0])) / 2  # across it: the 49.00 mm pitch
    scale = long_px / HOLE_PITCH_LONG  # down the photo (y); what every pixel value below is worked out with
    scale_x = short_px / HOLE_PITCH_SHORT  # across it (x)
    if abs(scale_x - scale) / scale > 0.01:
        raise SystemExit(f"{path}: the holes give {scale:.3f} px/mm down and {scale_x:.3f} across")
    top_holes, bottom_holes = (lt[1] + rt[1]) / 2, (lb[1] + rb[1]) / 2

    # The header: pads brighter than the board, in the strip between the right-hand holes' column and the edge.
    # A pad is solder round a pin, bright in patches: blurred over about half a millimetre, each is one blob.
    soft = list(im.filter(ImageFilter.GaussianBlur(0.5 * scale)).get_flattened_data())
    x_from = round(rt[0] - 5 * scale)
    strip = [soft[y * w + x] > PAD if x >= x_from else False for y in range(h) for x in range(w)]
    size = PIN_PITCH * scale
    pads = [
        centre(b)
        for b in blobs(strip, w, h, 12)
        if 0.2 * size <= b[2] - b[0] <= 0.85 * size and 0.2 * size <= b[3] - b[1] <= 0.85 * size
    ]
    pads = [p for p in pads if top_holes < p[1] < bottom_holes]
    # The two columns: the two most crowded half-pitch-wide bins of the pads' x; a pad more than a quarter pitch off
    # its column's line is something else on the board.
    bins = {}
    for x, _ in pads:
        bins[round(x / (size / 2))] = bins.get(round(x / (size / 2)), 0) + 1
    lines = sorted(sorted(bins, key=bins.get)[-2:])
    if len(lines) != 2:
        # The prepared photo has the header at its right-hand edge, which is the only place searched; a mirrored or
        # turned photo has it at the left, and nothing is found here.
        raise SystemExit(
            f"{path}: {len(pads)} header pads found by the right-hand edge, in {len(lines)} columns, not 2: the "
            f"header is not on the right (is the photo mirrored or turned?)"
        )
    found = []
    for k in lines:
        near = [p for p in pads if abs(p[0] - k * size / 2) <= size / 2]
        mid = sorted(x for x, _ in near)[len(near) // 2]
        found.append(sorted((y, x) for x, y in near if abs(x - mid) <= size / 4))
    first = min(col[0][0] for col in found)  # pin 1's row: where the first pad of either column is
    columns, fits, worst = [], [], 0.0
    for col in found:
        index = {}
        for y, x in col:
            index.setdefault(round((y - first) / size), []).append((y, x))
        single = [(i, v[0]) for i, v in index.items() if len(v) == 1 and 0 <= i < ROWS]  # one pad to a row, or none
        if len(single) < ROWS - 4:
            raise SystemExit(f"{path}: a header column with {len(single)} of its {ROWS} pads found")
        a, b, r = fit_line([(i, y) for i, (y, _x) in single])
        worst = max(worst, r)
        columns.append(sum(x for _i, (_y, x) in single) / len(single))
        fits.append((a, b, len(single)))
    row0 = sum(a for a, _b, _n in fits) / 2
    pitch = sum(b for _a, b, _n in fits) / 2
    if abs(pitch - size) / size > 0.02:
        raise SystemExit(f"{path}: the pads are {pitch:.2f} px apart; 2.54 mm at the holes' scale is {size:.2f}")
    if abs(row0 + (ROWS - 1) / 2 * pitch - (top_holes + bottom_holes) / 2) > scale:
        raise SystemExit(f"{path}: the header is not centred between the mounting holes: a row is missed at an end")

    # Which way up: pin 1's end has its holes 3.50 mm in from the board's end, the other end 23.50 mm.
    # Distances are between boundaries of pixels, not between pixels. An edge of the board is the boundary where
    # it starts or stops: the first dark pixel's own coordinate at the left and top, the last dark pixel's plus one
    # at the right and bottom (so a board dark from pixel 15 to pixel 709 is 695 px long, not 694). A centre found
    # as a pixel's coordinate (a hole's, a pad's) is in the middle of that pixel: its coordinate plus a half.
    def board_end(x, rows):
        return next(y for y in rows if lum[y * w + round(x)] < 200)

    top = board_end(columns[0], range(h))
    bottom = board_end(columns[0], range(h - 1, -1, -1))
    ends = ((top_holes + 0.5 - top) / scale, (bottom + 1 - (bottom_holes + 0.5)) / scale)
    if abs(ends[0] - HOLE_EDGE) > 1 or abs(ends[1] - (BOARD_LONG - HOLE_EDGE - HOLE_PITCH_LONG)) > 1:
        raise SystemExit(
            f"{path}: the holes are {ends[0]:.2f} and {ends[1]:.2f} mm from the board's ends: upside down?"
        )
    if abs((bottom + 1 - top) / scale - BOARD_LONG) > 1:
        raise SystemExit(f"{path}: the board is {(bottom + 1 - top) / scale:.2f} mm long, not {BOARD_LONG}")
    right = next(x for x in range(w - 1, -1, -1) if lum[round(row0) * w + x] < 200)
    # The left edge the same way, from x = 0; the median over the header's 20 rows, so that one row crossing a
    # silkscreen mark or a notch cannot move it.
    lefts = sorted(next(x for x in range(w) if lum[round(row0 + i * pitch) * w + x] < 200) for i in range(ROWS))
    left = lefts[ROWS // 2 - 1 : ROWS // 2 + 1]
    left = sum(left) / 2
    if lefts[-1] - lefts[0] > 2:
        raise SystemExit(f"{path}: the board's left edge is not straight along the header's rows: {lefts}")
    check_pin1_is_inner(path, columns, left, right)

    # The M.2 socket: grey moulding on the black board, between the left-hand holes and the header, above the
    # top holes' line plus 8 mm.
    x0, x1 = round(lt[0] + 3.5 * scale), round(columns[0] - 15 * scale)
    y1 = round(top_holes + 8 * scale)
    grey = [x0 <= x < x1 and y < y1 and 66 < lum[y * w + x] < 200 for y in range(h) for x in range(w)]
    socket = max(blobs(grey, w, h, 500), key=lambda b: b[4])
    long_mm = (socket[2] + 1 - socket[0]) / scale_x
    if not 18 <= long_mm <= 26:
        raise SystemExit(f"{path}: the M.2 socket found is {long_mm:.1f} mm long, not about 22")

    # The standoffs: silver discs about 5.5 mm across, each a ring of grey brighter than the board and darker than
    # the paper (the 2280 one hangs over the board's end onto the paper). Four of them in a line down the board,
    # from the socket's end: 2230, 2242, 2260 and 2280, the card lengths 12, 18 and 20 mm apart.
    discs = [
        b
        for b in blobs([140 < v < 240 for v in lum], w, h, 1000)
        if 4 <= (b[2] - b[0]) / scale <= 7 and 4 <= (b[3] - b[1]) / scale <= 7
    ]
    line = []
    for d in discs:
        same = sorted((e for e in discs if abs(centre(e)[0] - centre(d)[0]) <= scale), key=lambda e: centre(e)[1])
        if len(same) > len(line):
            line = same
    gaps = [round((centre(b)[1] - centre(a)[1]) / scale, 2) for a, b in itertools.pairwise(line)]
    if len(line) != len(STANDOFF_GAPS) + 1 or any(abs(g - s) > 0.5 for g, s in zip(gaps, STANDOFF_GAPS, strict=True)):
        raise SystemExit(f"{path}: standoffs {line} are {gaps} mm apart, not {STANDOFF_GAPS} (2230 to 2280)")
    if not line[0][1] > socket[3]:
        raise SystemExit(f"{path}: the 2230 standoff is not below the M.2 socket: the photo is not the way round")
    # The 2280 disc meets the board's edge across its width: its height, along the line, is its size; boxed square.
    cx, cy = centre(line[-1])
    r = sum(b[3] - b[1] for b in line) / len(line) / 2

    half = pitch / 2
    last26 = row0 + 12 * pitch  # the row of pins 25 and 26
    return {
        "scale_px_per_mm": [round(scale_x, 3), round(scale, 3)],  # across the photo (x), down it (y)
        "holes_from_ends_mm": tuple(round(e, 2) for e in ends),
        "board_mm": round((bottom + 1 - top) / round(scale, 3), 2),
        "pads_found": [n for _a, _b, n in fits],
        "pad_fit_worst_px": round(worst, 2),
        "columns": [round(x, 1) for x in columns],
        "row": round(row0, 1),
        "pitch": round(pitch, 2),
        "pin1_box": [
            round(v) for v in (columns[0] - 1.2 * half, row0 - 1.8 * half, columns[1] + 1.5 * half, last26 + half)
        ],
        "crop": [
            round(columns[0] - 22.1 * scale),
            round(row0 - 5.2 * scale),
            w,
            min(h, round(row0 + (ROWS - 1) * pitch + 2.8 * scale)),
        ],
        "m2_slot": [socket[0], socket[1], socket[2] + 1, socket[3] + 1],
        "socket_mm": (round(long_mm, 2), round((socket[3] + 1 - socket[1]) / scale, 2)),
        "board_px": (left, top, right, bottom),  # the first and the last dark pixel each way
        "standoff_gaps_mm": gaps,
        "card_standoff": [round(v) for v in (cx - r, cy - r, cx + r, cy + r)],
    }


def measure_mm(path):
    """The HAT in millimetres, origin at the top left corner of the board in the photo: what geometry.toml holds.

    Every figure is a distance between pixel boundaries (see `measure`): the board runs from its first dark pixel
    to one past its last; `m2_slot` already ends one past the socket's last pixel; the centre of pin 1 is the
    middle of the pixel `columns` and `row` name."""
    m = measure(path)
    sx, sy = m["scale_px_per_mm"]  # x at the scale the holes' 49.00 mm gives, y at the one their 58.00 mm gives
    left, top, right, bottom = m["board_px"]

    def x(px):
        return round((px - left) / sx, 2)

    def y(px):
        return round((px - top) / sy, 2)

    x0, y0, x1, y1 = m["m2_slot"]
    return {
        "size": [x(right + 1), y(bottom + 1)],
        "px_per_mm": [sx, sy],
        "origin": [left, top],
        "pin1": [x(m["columns"][0] + 0.5), y(m["row"] + 0.5)],
        "m2_slot": [x(x0), y(y0), x(x1), y(y1)],
    }


STORED = ("columns", "row", "pitch", "pin1_box", "crop", "m2_slot", "card_standoff")


def main(argv):
    hat = tomllib.loads((HERE / "wiring.toml").read_text())["carriers"]["pi5"]["hat"]
    got = measure(HERE / "photos" / hat["photo"])
    shown = measure_mm(HERE / "photos" / hat["photo"]) if "--mm" in argv else got
    for k, v in shown.items():
        print(f"{k} = {list(v) if isinstance(v, tuple) else v}")
    if "--check" in argv:
        wrong = [f"{k}: wiring.toml {hat[k]}, measured {got[k]}" for k in STORED if hat[k] != got[k]]
        if wrong:
            raise SystemExit("wiring.toml [carriers.pi5.hat] is not what the photo measures:\n  " + "\n  ".join(wrong))
        print("wiring.toml matches the photo")


if __name__ == "__main__":
    main(sys.argv[1:])
