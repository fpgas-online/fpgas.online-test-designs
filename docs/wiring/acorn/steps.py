# SPDX-License-Identifier: Apache-2.0
"""A picture for each step of building the two cables, from wiring.toml, on the sheets' canvas and photos.

cable(): "which wire goes in which cavity" for one cable of one carrier. Top to bottom, the half cable as
the reader holds it: the card with the socket and its pin 1, the Pico-EZmate plug with its six wires
hanging down, and the Dupont housing seen from the wire side, large, with in each cavity the number of
the wire that goes in it.

The pictures are narrower than a sheet and their text larger, so that at a page's text width (700 px on
screen, 180 mm on paper) nothing is smaller than about 15 px. gen.py's build() calls build() here, so they
are part of generated/ and of `gen.py --check`.
"""

import itertools
import math
import re
from dataclasses import dataclass

import pages
import palette
import tables
import wiring
from gen import (
    BLADE_BOARD,
    CREDITS,
    acorn_photo_down,
    blade_photos,
    crossings,
    draw_wires,
    highlight,
    pin_label,
    wedge,
)
from palette import role
from sheetlib import BODY, BOX, GOLD, GREY, INK, MUTED, PAPER, RED, SIGNALS, Sheet, label_of

W = 780  # canvas width; the height follows from what the cable needs
T = 17  # body text: 15 px where the picture is shown 700 px wide
LINE = 22  # from one line of body text to the next
PITCH = 60  # between two wires at the plug, as drawn: a whole number of lanes, so a wire is on a lane or well off it
LANE = 20  # between two wires running side by side
CAV_W, CAV_H, ROWS = 118, 44, 52  # a cavity, and from one row of cavities to the next
WIRE, HALO = 5.5, 11
BLACK_WIRE = role("black-wire")  # a real black wire, or the black probe lead
ON_GOLD, ON_BODY = role("on-gold"), role("on-body")  # the words on a gold token, and on black plastic

# (carrier, connector) of every cable picture.
CABLES = [("blade", "P1"), ("blade", "P2"), ("pi5", "P1"), ("pi5", "P2")]

# What every picture rests on that nobody has yet checked with the parts in the hand. One list: when a
# photograph or a built cable settles a line, remove it here and it leaves every picture.
# What to do when the ground check proves nothing: in the step's words only. Its picture, on the same printed sheet,
# says NOT_TOLD_APART, so that the step and its picture fit one sheet (and the picture, shared by both carriers,
# names no one to send readings to).
NEITHER = (
    "If neither wire beeps, strip about {strip} mm from wires 1 and {last} and try again. If still neither beeps, "
    "stop: the ground point is not confirmed."
)
# The NiteFury's schematic (uEVB.pdf), whose board the Acorn is: pin 6 of both sockets is on its +3V3 net
# (wiring.toml, the sources).
SCHEMATIC = "https://github.com/RHSResearchLLC/NiteFury-and-LiteFury/blob/master/Hardware/uEVB.pdf"
# The other result that proves nothing: the reader stops, and sends what the meter reads.
BOTH = (
    "If both wires beep, first see that the two probes do not touch each other. See also that the cut faces of "
    "wires 1 and {last} do not touch. If both still beep, stop and cut nothing: the check cannot tell the wires "
    "apart. Leave the flags on and take the plug out. Wire {last} is the card's 3.3 V by "
    "[the NiteFury schematic]({schematic}). "
    "It is expected to stay silent to ground on a card with no power. Set the meter to ohms. "
    "Write down what each of the two wires reads to the pad. Send both readings to {contact}."
)
# The items of the wire 1 check's list that the reader does again after renumbering: wire 1 to the pad (item 1),
# then the last wire (item 2). test_steps.py reads them back from the list.
REDO = (1, 2)
NOT_TOLD_APART = "If neither wire beeps, or both do, cut nothing: the step's words above say what to do in each case."

# The note on every cavity picture: the step as its page shows it. A picture cannot link, so it names the task,
# never a page's title. It holds before and after the cut.
# What the picture assumes of the cable in the hand is an item of the carrier's bench-run
# issue (BENCH_RUN), not words on the picture.
WIRE_ONE_NOTE = "Wire 1 is the one the meter check found: step {n} of preparing this cable's wires."
BOX_LINE = 20  # from line to line in the box of assumptions
ACORN_PAD = (188, 0, 308, 80)  # the plated half-round mounting pad at the end of the card, in acorn-cw.jpg


@dataclass
class Housing:
    """The Dupont housing one cable ends in."""

    header: str  # key of the header it sits on
    first: int  # the header pins it covers, first to last
    last: int
    cavities: dict  # header pin -> the signal whose wire goes in that cavity, or None: stays empty
    cut: list  # the connector's signals that go in no cavity: cut back


def housing(c, connector):
    """Which wire of `connector` goes in which cavity of its housing on carrier `c`."""
    pins = wiring.CONNECTORS[connector]["pins"]
    wired = {s: c.wires[s] for s in pins if s in c.wires}
    headers = {h for h, _ in wired.values()}
    if len(headers) != 1:
        raise wiring.WiringError(f"{c.key}: the wires of {connector} go to {len(headers)} headers, not one")
    key = headers.pop()
    spans = {span for _, pin in wired.values() for span in c.headers[key].housings if span[0] <= pin <= span[1]}
    if len(spans) != 1:
        raise wiring.WiringError(f"{c.key}: the wires of {connector} go to {len(spans)} housings, not one")
    first, last = spans.pop()
    cavities = dict.fromkeys(range(first, last + 1))
    for s, (_, pin) in wired.items():
        cavities[pin] = s
    return Housing(key, first, last, cavities, [s for s in pins if s not in wired])


def turned(c, plan):
    """{signal: the name of the pin its wire sits on when the housing is turned end for end}.

    Turned by half a turn, the cavity of pin n sits on pin first + last - n, however the numbers run.
    """
    pins = c.headers[plan.header].pins
    return {s: pin_label(pins[plan.first + plan.last - n]["name"]) for n, s in plan.cavities.items() if s}


def turned_rails(c, plan):
    """{supply rail: the signals whose wires land on it when the housing is turned end for end}."""
    rails = {}
    for s, name in turned(c, plan).items():
        if name in ("5 V", "3.3 V"):
            rails.setdefault(name, []).append(s)
    return rails


def turned_effect(c, plan):
    """What turning the housing round does, as the words after "the housing"; a rail only if a wire lands on one."""
    rails = turned_rails(c, plan)
    if rails:
        hits = " and ".join(
            f"{rail} on the {' and '.join(label_of(s) for s in sigs)} wire{'s' if len(sigs) > 1 else ''}"
            for rail, sigs in rails.items()
        )
        return f"puts {hits}"
    return "puts its wires on the wrong pins"


def turned_warning(c, plan):
    """What turning the housing round does, in a sentence; it names a supply rail only if a wire lands on one."""
    return f"Turned round, the housing {turned_effect(c, plan)}."


def turned_harms(c, plan):
    """Whether turning the housing round puts a supply rail on a wire that reaches an FPGA pin."""
    return any(label_of(s) != "GND" for sigs in turned_rails(c, plan).values() for s in sigs)


def silent_ground(c, check):
    """What a contact 1 that stays silent in the bench check can mean: the housing turned round first, where that puts
    its GND wire on a pin that is not ground, then the wire itself. `check`: the step of the bench check."""
    off = [k for k, conn in wiring.CONNECTORS.items() if turned(c, housing(c, k))[conn["pins"][0]] != "GND"]
    wire = "the cable's ground wire is open or in the wrong cavity. "
    if not off:
        return f"A contact 1 that does not beep means {wire}"
    which = "a housing" if len(off) == len(wiring.CONNECTORS) else f"the {' or '.join(off)} housing"
    return (
        f"A contact 1 that does not beep can mean that {which} is turned round: look at its marked corner first. If "
        f"it was turned, turn it and do step {check} again. With the corner in its place, {wire}"
    )


def flag_wrong(c, connector, cut):
    """What a beep on a cut-back wire means, for the housing page's "If it fails". `cut`: the step that cuts it back.
    The check of wire 1 cannot be done again here: the last wire is a covered stub, the others are in the housing."""
    part, _ = GUIDE[connector]
    pins, gone = wiring.CONNECTORS[connector]["pins"], housing(c, connector).cut
    cut_n = [n for n, s in enumerate(pins, 1) if s in gone]
    kept = number_list([n for n, s in enumerate(pins, 1) if s not in gone])
    one = len(cut_n) == 1
    long, back = (
        (f"{number_list(cut_n)} is still long too", number_list(cut_n))
        if one
        else (f"any of {number_list(cut_n)} is still long too", "that wire")
    )
    return (
        "Count the contacts again: contact 1 is at the end where the wire with flag 1 leaves the plug. If a contact of "
        "a cut-back wire still beeps, 3.3 V from the card could reach the host. Take the terminals out of the housing "
        f"and look at the plug, counting from flag 1. If {kept} are all long and {long}, cut {back} back as in step "
        f"{cut} of {pages.link(c.key, f'{part}-1')}, then fill the housing again from step 1 of this page. In any "
        "other case this half is spoiled: make the cable again."
    )


def ground_shows_way_round(c):
    """What the bench check's ground beep says about which way round each housing is, from the wiring: it shows it
    where the housing turned round puts its GND wire on a pin that is not ground."""
    lands = {k: turned(c, housing(c, k))[conn["pins"][0]] for k, conn in wiring.CONNECTORS.items()}
    if set(lands.values()) == {"GND"}:
        return (
            "The beep does not show which way round either housing is. Turned round, its GND wire still sits on a "
            "ground pin, so look at each marked corner."
        )
    out = [
        f"The beep does not show which way round the {connector} housing is. Turned round, its GND wire still sits "
        "on a ground pin, so look at its marked corner."
        for connector, on in lands.items()
        if on == "GND"
    ]
    off = [f"the {connector} housing's GND wire would sit on {on}" for connector, on in lands.items() if on != "GND"]
    if off:  # said once, however many housings it is true of
        out.append(
            f"Turned round, {' and '.join(off)}, not a ground pin: a contact 1 that stays silent can mean a turned "
            f"housing. A beep alone does not prove the way round: look at {'its' if len(off) == 1 else 'each'} "
            "marked corner too."
        )
    return " ".join(out)


# Said after a warning that names a rail on a signal wire.
HARM = (
    "That is above the most AMD's Artix 7 data sheet allows on an FPGA pin (DS181, Table 1). The most it allows is "
    "VCCO + 0.55 V, with VCCO at most 3.6 V. Exceeding it can destroy the FPGA pin on the Acorn that wire reaches."
)


# The cable's wires are all black (the note on the cable in wiring.toml's parts): the drawn colours are the signals'.
COLOURS = "Wire colours are for this picture only: the real wires are all black. Count from the plug's pin 1 end."
# How the card lies in the turned photo (gen.acorn_photo_down), for the reader holding it.
CARD_WAY_UP = "Acorn turned underside up, M.2 edge to your left."


def host_pin(c, name):
    """A pin's name with the host before it where the name alone does not say whose it is: "blade TX"."""
    if name in ("GND", "5 V", "3.3 V") or re.fullmatch(r"(GPIO|IO)\d+", name):
        return name
    return f"{c.host} {name}"


def file_name(c, connector):
    return f"acorn-cable-{c.key}-{connector.lower()}.svg"


# ----------------------------------------------------------------------------------------------
# Text
# ----------------------------------------------------------------------------------------------
def wrap(sh, text, width, size=T, face="regular"):
    lines, line = [], ""
    for word in text.split(" "):
        trial = f"{line} {word}".strip()
        if line and sh.width(trial, size, face) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return [*lines, line]


def para(sh, x, y, text, width, face="regular", fill=INK, size=T, dark_tail=""):
    """`text` in lines no wider than `width`, the first with its baseline at y. Returns the next baseline.

    dark_tail: words shown on the dark sheet only, after the text: on its last line where they fit, else on a line
    of their own (which the light sheet leaves empty)."""
    lines = wrap(sh, text, width, size, face)
    for line in lines:
        sh.text(x, y, line, size, face, fill)
        y += LINE
    if dark_tail:
        after = x + sh.width(lines[-1] + " ", size, face)
        fits = after + sh.width(dark_tail, size, face) <= x + width
        with sh.dark_only():
            sh.text(after if fits else x, y - LINE if fits else y, dark_tail, size, face, fill)
        y += 0 if fits else LINE
    return y


# On the dark sheet a black wire or plug is drawn light, so a caption that calls them black says so there.
DRAWN_LIGHT = "(Black is drawn light on this dark page.)"


def token(sh, cx, cy, n, s=30):
    """A wire's number, as it is shown wherever that wire is: in its place in the plug and in its cavity."""
    box = (cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2)
    sh.rect(box[0], box[1], s, s, fill=GOLD, stroke=ON_GOLD, sw=1.5, rx=4)
    sh.text(cx, cy + s * 0.25, str(n), s * 0.7, "bold", ON_GOLD, "middle", box=box, on_wire=True)


# ----------------------------------------------------------------------------------------------
# Pieces
# ----------------------------------------------------------------------------------------------
def wire_one_note(sh, x, y, w, c, connector):
    """The boxed note that sends the reader to the meter check of wire 1, for the cable of `connector` on carrier
    `c`. Returns its bottom."""
    pad = 8
    h = BOX_LINE + 2 * pad - 2
    box = (x, y, x + w, y + h)
    sh.rect(x, y, w, h, fill=role("note-fill"), stroke=INK, sw=1.5, rx=8)
    sh.text(x + pad, y + pad + T * 0.8, assumed_check(c, connector), T, "bold", INK, box=box)
    return y + h


def plug(sh, x1, y, pins, numbers=True, flip=False, pitch=PITCH, size=30):
    """The Pico-EZmate plug seen from above as it sits in the card's socket, its wires leaving downwards.

    Sketched from the plug seated in P1 in the card photo (the block, the row of contacts showing through
    its top, the wires out of one long side): no latch or key is drawn, because none is established.
    x1: the x of wire 1. numbers: number the contacts. flip: the wires leave upwards.
    Returns ({signal: where its wire leaves}, the body's rect).
    """
    body = (x1 - 34, y, x1 + 5 * pitch + 34, y + 58)
    sh.rect(body[0], body[1], body[2] - body[0], 58, fill=BODY, rx=7)
    sh.rect(
        body[0] + 8, y + (0 if flip else 46), body[2] - body[0] - 16, 12, fill=role("body-strip")
    )  # where the wires leave
    out = {}
    for i, sig in enumerate(pins):
        if numbers:
            token(sh, x1 + i * pitch, y + 24, i + 1, size)
        out[sig] = (x1 + i * pitch, y + (0 if flip else 58))
    return out, body


def cut_ends(sh, c, pins, out, cut, y, right, notes_y=0, length=0, mark=True):
    """The wires that go in no cavity: each a short stub ending in a piece of heat-shrink tube, with why.

    Neighbours cut for the same reason share one note. The notes are in a column to the right of the last
    wire, each naming its wires. Returns (the bottom of the stubs, the bottom of the notes, the notes' x).
    """
    groups = []  # [[signals], reason], from the right
    for sig in reversed(cut):
        what = wiring.SIGNALS[sig]["what"]
        why = f"{what}: it must never reach the host." if sig == "VCC" else f"{what}: not used on a {c.name}."
        if groups and groups[-1][1] == why and pins.index(groups[-1][0][-1]) == pins.index(sig) + 1:
            groups[-1][0].append(sig)
        else:
            groups.append([[sig], why])
    x, ty = max(out[s][0] for s in cut) + 20, max(y, notes_y) + 15  # the notes: below whatever is above them
    if length and mark:  # a dimension mark beside the last stub: this much of the wire is left at the plug
        top = out[cut[-1]][1]
        sh.add(
            f'<path d="M{x - 6},{top} h8 M{x - 6},{y + 28} h8 M{x - 2},{top} V{y + 28}" stroke="{INK}" '
            'stroke-width="1.5"/>'
        )
        x += 12
    for sigs, why in groups:
        colour = RED if "VCC" in sigs else GREY
        for sig in sigs:
            wx, y0 = out[sig]
            sh.add(f'<line x1="{wx}" y1="{y0}" x2="{wx}" y2="{y + 6}" stroke="{colour}" stroke-width="{WIRE}"/>')
            sh.rect(wx - 8, y, 16, 28, fill=colour, stroke=INK, sw=1.5, rx=5)
        numbers = sorted(pins.index(s) + 1 for s in sigs)
        who = f"wire {numbers[0]}" if len(numbers) == 1 else "wires " + " and ".join(str(n) for n in numbers)
        fill = RED if "VCC" in sigs else INK
        how = f"cut off about {length} mm from the plug" if length else "cut back"
        ty = para(sh, x, ty, f"{who}: {how}, heat shrink over the end", right - x, "bold", fill)
        ty = para(sh, x, ty, why, right - x, "regular", fill) + 6
    return y + 28, ty - LINE, x


def choose_lanes(wires):
    """Give each wire a lane: the order with the fewest crossings, on the way to the lanes and at the cavities.

    A wire is {"row": its cavity's row, "side": -1 if it turns left into its cavity, 1 if right}, in the
    order of the plug. Returns ((crossings, crossings on the way to the lanes), the lane of each wire).
    """
    best = None
    for order in itertools.permutations(range(len(wires))):
        swaps = sum(1 for i, j in itertools.combinations(range(len(wires)), 2) if order[i] > order[j])
        over = 0  # a wire turning into its cavity crosses each lane on that side whose wire goes further down
        for (a, la), (b, lb) in itertools.permutations(zip(wires, order, strict=True), 2):
            if (lb < la if a["side"] < 0 else lb > la) and b["row"] > a["row"]:
                over += 1
            if a["row"] == b["row"] and a["side"] < b["side"] and la > lb:
                over += 100  # two cavities of one row: their wires would meet between them
        if best is None or (swaps + over, swaps) < best[0]:
            best = ((swaps + over, swaps), order)
    return best


def route(wires, lanes, top, cavity_edge):
    """Each wire down from the plug, across to its lane at a level of its own, down the lane and into its cavity.

    Returns (paths, (crossings, shared tracks, tight spots)), as gen.py's route().
    """
    order = choose_lanes(wires)[1]
    levels = [top + LANE * k for k in range(len(wires))]

    def build(level_of):
        paths = []
        for w, lane, level in zip(wires, order, level_of, strict=True):
            x, y = w["start"]
            lx = lanes[lane]
            path = [(x, y), (x, level), (lx, level), (lx, w["cy"]), (cavity_edge(w), w["cy"])]
            paths.append(path if x != lx else [path[0], path[3], path[4]])
        return paths

    def cost(level_of):
        cross, shared, tight = crossings(build(level_of))
        return shared * 1000 + tight * 40 + cross * 10

    best = min(itertools.permutations(levels), key=cost)
    paths = build(best)
    return paths, crossings(paths)


def view_sketch(sh, x, y):
    """ "Seen from the wire side", side on: a housing on header pins, its wires out of the top, and the eye
    above them. The same on every picture. Returns its bottom."""
    sh.rect(x + 6, y + 100, 112, 7, fill=role("sketch-board"), stroke=MUTED, sw=1)  # the board
    sh.rect(x + 30, y + 90, 64, 10, fill=BODY)  # the header's plastic base
    for px in (46, 62, 78):
        sh.rect(x + px - 2, y + 72, 4, 18, fill=GOLD)
    sh.rect(x + 28, y + 46, 68, 36, fill=role("body-strip"), stroke=INK, sw=1.5, rx=3)  # the housing
    sh.rect(x + 91, y + 62, 6, 12, fill=PAPER, stroke=INK, sw=1)  # a window in its side
    for px, bend in ((46, -1), (78, 1)):
        sh.add(
            f'<path d="M{x + px},{y + 46} v-12 q0,-12 {12 * bend},-16 l{10 * bend},-4" fill="none" '
            f'stroke="{BLACK_WIRE}" '
            f'stroke-width="4.5" stroke-linecap="round"/>'
        )
    ex, ey = x + 62, y + 9
    sh.add(f'<path d="M{ex - 15},{ey} q15,-13 30,0 q-15,13 -30,0 z" fill="{BOX}" stroke="{INK}" stroke-width="1.8"/>')
    sh.add(f'<circle cx="{ex}" cy="{ey}" r="4" fill="{INK}"/>')
    sh.add(f'<path d="M{ex},{ey + 11} v20" stroke="{INK}" stroke-width="2.5"/>')
    sh.add(f'<path d="M{ex - 6},{ey + 27} l6,10 l6,-10 z" fill="{INK}"/>')
    for ly, label in ((26, "wires"), (52, "housing"), (74, "window"), (96, "pins")):
        sh.add(f'<path d="M{x + 100},{y + ly - 5} h10" stroke="{MUTED}" stroke-width="1.2"/>')
        sh.text(x + 114, y + ly, label, T, "regular", MUTED)
    sh.text(x, y + 132, "You are looking down", T, "bold")
    sh.text(x, y + 132 + LINE, "on the wires.", T, "bold")
    return y + 132 + LINE + 6


# ----------------------------------------------------------------------------------------------
# Where the housing goes on each host: a block `w` wide from (x, y), its words on the left and the close-up
# the housing is drawn like on the right. Returns its bottom.
# ----------------------------------------------------------------------------------------------
def host_blade(sh, c, plan, x, y, w):
    data = c.headers[plan.header]
    close = 150  # the close-up's width
    tw = w - close - 14
    ty = para(sh, x, y + 14, f"{c.name}, from above", tw, "bold")
    hl, (_ix, iy, _iw, ih) = blade_photos(
        sh, x, ty - 8, tw, (x + tw + 14, y, close), only=plan.header, title=0, beside=True
    )
    # narrower than the board: the cone from the header on the board to the close-up passes on the right
    ty = para(sh, x, ty + tw * 521 / 3120 + 26, "Housing drawn as in the close-up.", tw * 0.8)
    rect = hl[plan.header]
    name_w = sh.width(data.name, T, "bold") + 12
    centre = min((rect[0] + rect[2]) / 2, x + w - name_w / 2)
    sh.tag(centre, iy + ih + 17, data.name, BOX, size=T, h=24, anchor="middle", fg=INK, stroke=INK, pad=6)
    return max(ty - LINE + 8, iy + ih + 31)


def host_pi5(sh, c, plan, x, y, w):
    data, hat = c.headers[plan.header], c.hat
    crop, (left, right) = hat.crop, hat.columns
    photo = 119  # the photo's width
    tw = w - photo - 62  # the pin numbers are either side of the header, which is at the photo's right edge
    (px, py, _pw, ph), k = sh.photo(hat.photo, x + tw + 22, y, photo, crop=crop)
    rows = data.grid(1, data.count)
    r0, r1 = (next(r for r, row in enumerate(rows) if n in row) for n in (plan.first, plan.last))
    if rows[0][0] != 1 or len(rows[0]) != 2:
        raise wiring.WiringError(f"{c.key}: the photo of the {data.name} is of two columns with pin 1 top left")

    def row_y(r):
        return py + (hat.row + hat.pitch * r - crop[1]) * k

    half = hat.pitch * k / 2
    frame = (px + (left - crop[0]) * k - half, row_y(r0) - half, px + (right - crop[0]) * k + half, row_y(r1) + half)
    highlight(sh, frame)
    # the housing's first pin beside its first row, its last pin beside its last row, and pin 1 if there is room
    style = {"size": T, "h": 20, "fg": INK, "stroke": INK, "pad": 4}
    sh.tag(frame[0] - 5, row_y(r0), str(plan.first), BOX, anchor="end", **style)
    sh.tag(frame[2] + 5, row_y(r1), str(plan.last), BOX, **style)
    if r0 >= 2:
        # above its row, clear of the housing's own number, with a line to the pin
        sh.tag(frame[0] - 5, row_y(0) - 12, "pin 1", BOX, anchor="end", **style)
        pin1 = px + (left - crop[0]) * k
        sh.add(
            f'<path d="M{frame[0] - 5:.1f},{row_y(0) - 12:.1f} L{pin1:.1f},{row_y(0):.1f}" stroke="{INK}" '
            'stroke-width="2"/>'
        )
    ty = para(sh, x, y + 14, f"Pi 5 with the {hat.name}, from above", tw, "bold")
    ty = para(
        sh,
        x,
        ty + 4,
        f"Pins {plan.first} to {plan.last} are rows {r0 + 1} to {r1 + 1} of {len(rows)}, counted from pin 1.",
        tw,
    )
    ty = para(sh, x, ty + 4, "The photo shows the HAT without its stacking header.", tw, fill=MUTED)
    return max(ty - LINE + 8, py + ph)


HOSTS = {"blade": host_blade, "pi5": host_pi5}


# ----------------------------------------------------------------------------------------------
# The picture
# ----------------------------------------------------------------------------------------------
def cable(c, connector):
    """The picture for one cable. Returns (svg, (crossings, shared tracks, tight spots))."""
    conn = wiring.CONNECTORS[connector]
    pins = conn["pins"]
    plan = housing(c, connector)
    data = c.headers[plan.header]
    grid = data.grid(plan.first, plan.last)
    cols = data.columns
    if cols > 2:
        raise wiring.WiringError(f"{c.key}: a housing of {cols} columns is not drawn yet")
    shape = f"{cols}×{len(grid)}"
    sh = Sheet(W, 100)  # the height is set once everything is placed

    sh.text(30, 34, f"{connector} cable ({conn['what']}) for a {c.name}:", 26, "bold")
    sh.text(30, 58, f"which wire goes in which cavity of the {shape} Dupont housing", 19, "bold", MUTED)
    sh.add(f'<line x1="30" y1="70" x2="{W - 10}" y2="70" stroke="{INK}" stroke-width="1.5"/>')

    # The card, and under its socket the plug the same way round; beside the card, where the housing will go.
    sockets, (px, py, pw, ph) = acorn_photo_down(sh, 30, 132, 360, T, crop=(0, 60, 134, 590), subject=connector)
    host_bottom = HOSTS[c.key](sh, c, plan, px + pw + 20, 84, W - 10 - (px + pw + 20))
    x1 = 164
    out, body = plug(sh, x1, max(py + ph + 30, host_bottom - 30), pins)
    # the cone is as wide on the plug as the socket it leaves, so it never spreads into the words beside it
    half = (sockets[connector][2] - sockets[connector][0]) / 2
    middle = (body[0] + body[2]) / 2
    wedge(sh, sockets[connector], (middle - half, body[1], middle + half, body[3]), down=True)
    tag_y, stubs_bottom, cut_bottom, cut_x = plug_notes(
        sh, c, pins, plan, out, body, max(body[1] + 20, host_bottom + 24), wiring.LENGTHS["cut_back"], mark=False
    )

    # The housing: where its cavities and the wires' lanes are.
    wired = [s for s in pins if s not in plan.cut]
    where = {n: (r, col) for r, row in enumerate(grid) for col, n in enumerate(row)}
    names = {n: host_pin(c, pin_label(data.pins[n]["name"])) for n in plan.cavities}
    resistors = [s for s in wired if s in c.resistors]
    if resistors and cols > 1:
        raise wiring.WiringError(f"{c.key}: a series resistor at a housing of two columns is not drawn yet")
    r_w = sh.width(c.resistor_value, T, "bold") + 16 if resistors else 0
    gap = r_w + 60 if resistors else 16  # between the lanes and a single column: room for the resistor
    wires = []
    for sig in wired:
        n = next(pin for pin, s in plan.cavities.items() if s == sig)
        wires.append({"sig": sig, "pin": n, "colour": SIGNALS[sig][0], "start": out[sig], "row": where[n][0]})
    # The way each wire turns into its cavity. Two columns: outwards from the channel between them. One
    # column: the wires come down on whichever side of it gives fewer crossings.
    for w in wires:
        w["side"] = -1 if where[w["pin"]][1] == 0 else 1
    if cols == 1 and choose_lanes([{**w, "side": -1} for w in wires])[0] < choose_lanes(wires)[0]:
        for w in wires:
            w["side"] = -1
    # The lanes are on the grid the plug's wires are on (PITCH is a whole number of lanes), so that a wire
    # coming down from the plug is either on a lane or well clear of the next one.
    if cols == 2 or wires[0]["side"] > 0:
        centre = x1 + 2.5 * PITCH if cols == 2 else sum(out[s][0] for s in wired) / len(wired)
        first_lane = x1 + LANE * math.floor((centre - x1) / LANE - (len(wired) - 1) / 2)
    else:  # the column is at the left margin, behind the names of its pins, and the lanes beyond it
        cav = 30 + max(sh.width(name, T, "bold") for name in names.values()) + 26
        first_lane = x1 + LANE * math.ceil((cav + CAV_W + gap + LANE - x1) / LANE)
    lanes = [first_lane + LANE * i for i in range(len(wired))]
    if cols == 2:
        cav_x = (lanes[0] - LANE - CAV_W, lanes[-1] + LANE)
    else:
        cav_x = (lanes[-1] + LANE + gap,) if wires[0]["side"] > 0 else (cav,)
    body_x = (cav_x[0] - 10, cav_x[-1] + CAV_W + 10)
    level0 = stubs_bottom + 10  # the first level a wire may cross to its lane at: below the cut ends
    hy = level0 + LANE * (len(wired) - 1) + 32
    if body_x[1] + 80 > cut_x:  # the housing reaches under the notes of the cut wires
        hy = max(hy, cut_bottom + 40)

    def cavity(n):
        r, col = where[n]
        return cav_x[col], hy + 10 + r * ROWS

    for w in wires:
        w["cy"] = cavity(w["pin"])[1] + CAV_H / 2
    paths, score = route(wires, lanes, level0, lambda w: cavity(w["pin"])[0] + (CAV_W if w["side"] < 0 else 0))
    if score[1]:
        raise SystemExit(f"{file_name(c, connector)}: {score[1]} wires share a track")

    body_h = len(grid) * ROWS + 10
    sh.rect(body_x[0], hy, body_x[1] - body_x[0], body_h, fill=role("housing"), stroke=INK, sw=3, rx=10)
    draw_wires(sh, wires, paths, WIRE, HALO)
    for w, path in zip(wires, paths, strict=True):  # where each wire ends, as drawn: test_steps.py reads it back
        number = pins.index(w["sig"]) + 1
        sh.add(f'<circle id="wire-{number}-end" cx="{path[-1][0]}" cy="{path[-1][1]}" r="0"/>')
    wire_tags(sh, out, wired, tag_y)

    for n, sig in plan.cavities.items():
        x, y = cavity(n)
        col = where[n][1]
        cy = y + CAV_H / 2
        box = (x, y, x + CAV_W, y + CAV_H)
        name = names[n]
        rail = name in ("5 V", "3.3 V")
        # the side of the housing this cavity is on: its own column's, or the side away from the wires
        outer = (-1 if col == 0 else 1) if cols == 2 else wires[0]["side"]
        edge = body_x[0] if outer < 0 else body_x[1]
        sh.rect(edge - 4, cy - 9, 8, 18, fill=INK, rx=2)  # its window
        sh.add(f'<g id="cavity-{n}">')  # what is in the cavity, as one group: test_steps.py reads it back
        if sig:
            sh.rect(x, y, CAV_W, CAV_H, fill=BOX, stroke=SIGNALS[sig][0], sw=4, rx=6)
            token(sh, x + 24, cy, pins.index(sig) + 1)
            sh.tag(x + 46, cy + 9, label_of(sig), SIGNALS[sig][0], size=T, h=23, pad=5)
            sh.contain.append((sh.boxes[-1][0], box, f"the {label_of(sig)} tag of cavity {n}"))
        else:
            danger = name == "5 V"
            sh.rect(
                x, y, CAV_W, CAV_H, fill=role("warn-fill" if danger else "empty"), stroke=RED if danger else MUTED,
                sw=3 if danger else 1.5, rx=6, extra="" if danger else 'stroke-dasharray="5 4"',
            )  # fmt: skip
            sh.text(x + 9, cy + 6, "empty", T, "bold" if danger else "regular", RED if danger else MUTED, box=box)
            if danger:
                sh.text(x + CAV_W - 8, cy + 17, name, T, "bold", RED, "end", box=box)
        sh.text(x + CAV_W - 8, cy - 9, str(n), T, "regular", MUTED, "end", box=box)
        sh.add("</g><!--/cavity-->")
        note_fill, face = (RED, "bold") if name == "5 V" else (INK, "regular") if sig or rail else (MUTED, "regular")
        sh.text(edge + outer * 12, cy + 6, name, T, face, note_fill, "end" if outer < 0 else "start")
    for sig in resistors:  # in the wire's last run, beside its cavity, under heat shrink
        w = next(w for w in wires if w["sig"] == sig)
        near = lanes[-1] + LANE if w["side"] > 0 else lanes[0] - LANE  # where the lanes end, on the housing's side
        cx, cy = (near + (body_x[0] if w["side"] > 0 else body_x[1])) / 2, w["cy"]
        resistor(sh, c, cx, cy, w["colour"])
    kx, ky = body_x[0] + 3, hy + 3  # pin `first` is the top left cavity (Header.grid): its corner is the one to mark
    if where[plan.first] != (0, 0):
        raise wiring.WiringError(f"{c.key}: pin {plan.first} is not the top left cavity of its housing")
    sh.add(f'<polygon points="{kx},{ky} {kx + 20},{ky} {kx},{ky + 20}" fill="{RED}"/>')
    sh.text(body_x[0], hy - 9, "mark this corner", T, "bold", RED)

    # Beside the housing, how it is seen.
    side_x = W - 10 - 185
    side_y = view_sketch(sh, side_x, max(hy - 4, cut_bottom + 16))
    on = data.name if (plan.first, plan.last) == (1, data.count) else f"{data.name} pins {plan.first} to {plan.last}"
    view = (
        f"{shape} Dupont housing, seen from the wire side,",
        f"as it will sit on the {on} with the {c.name} seen from above.",
    )
    y = hy + body_h
    if cols == 2:
        y += LINE + 2
        sh.text(body_x[0], y, "The two columns are drawn apart to let the wires through.", T, "regular", MUTED)
    # the view in words: under the sketch if that ends about level with the housing, else under the housing
    lines = sum(len(wrap(sh, text, 185, face="bold")) for text in view)
    if side_y + lines * LINE <= y + 24:
        tx, ty, tw = side_x, side_y + LINE, 185
    else:
        tx, ty, tw = 30, max(y, side_y) + LINE - 2, W - 40
    for text in view:
        ty = para(sh, tx, ty, text, tw, "bold")
    # the next line: a full line below words that span the picture, a little less below words at the side
    y = max(y + 12, side_y + 12, ty - LINE + 21 if tx == side_x else ty + 2)

    # What the marks mean, the warnings, what is not yet checked, and whose photos these are.
    y = para(sh, 30, y, COLOURS, W - 40) + 2
    token(sh, 43, y - 6, "n", 26)
    x = 64 + sh.text(64, y, "wire number: its place in the plug", T) + 28
    sh.text(x, y, "n", T, "regular", MUTED)
    how = "printed beside the header" if data.printed else "counted on the header"
    sh.text(x + 18, y, f"pin number, {how}", T)
    ty = y + LINE + 4
    sh.rect(39, ty - 15, 8, 18, fill=INK, rx=2)
    ty = para(sh, 64, ty, "a small window in the side of the housing: a terminal's latch will face it", W - 74)
    for sig in resistors:
        ty = para(
            sh,
            30,
            ty + 6,
            f"{c.resistor_value} resistor: soldered into wire {pins.index(sig) + 1} ({label_of(sig)}), "
            "heat shrink over it and both joints.",
            W - 40,
            "bold",
        )
    ty = para(
        sh,
        30,
        ty + 8,
        f"Mark the pin {plan.first} corner first. {turned_warning(c, plan)}",
        W - 40,
        "bold",
        RED,
    )
    ty = para(sh, 30, ty + 4, PHOTO_CABLE, W - 40, fill=MUTED)
    ty = wire_one_note(sh, 30, ty - LINE + 5, W - 40, c, connector) + LINE
    sh.h = math.ceil(ty - LINE + 4)
    sh.check(file_name(c, connector))
    return sh.svg(), score


# ----------------------------------------------------------------------------------------------
# Pieces the cavity picture and the step pictures share
# ----------------------------------------------------------------------------------------------
def plug_notes(sh, c, pins, plan, out, body, y, length=0, mark=True):
    """Beside the plug: how it is seen and how the card lies; under it, the cut-back wires with why.

    Returns (the y of the wires' signal tags, the bottom of the cut stubs, of their notes, the notes' x).
    """
    note_x = body[2] + 14
    ty = para(sh, note_x, y, "The plug, seen from above", W - 10 - note_x, "bold")
    ty = para(sh, note_x, ty, "as it sits in the socket.", W - 10 - note_x, "bold")
    ty = para(sh, note_x, ty, CARD_WAY_UP, W - 10 - note_x)
    tag_y = body[3] + 24
    return (tag_y, *cut_ends(sh, c, pins, out, plan.cut, tag_y + 18, W - 10, ty - LINE + 8, length, mark))


def wire_tags(sh, out, wired, tag_y):
    """The signal's tag on every wire as it leaves the plug: over the wires, so drawn after them."""
    for sig, (x, _y) in out.items():
        colour = RED if sig == "VCC" else SIGNALS[sig][0] if sig in wired else GREY
        sh.tag(x, tag_y, label_of(sig), colour, size=T, h=24, anchor="middle", pad=5, on_wire=True)


def resistor(sh, c, cx, cy, colour, label=None):
    """The series resistor in a wire, under its heat shrink, centred on (cx, cy). label: (x, y, anchor) of its words."""
    r_w = sh.width(c.resistor_value, T, "bold") + 16
    sh.rect(cx - r_w / 2 - 12, cy - 19, r_w + 24, 38, fill=BOX, stroke=INK, sw=1.5, rx=12, extra='opacity="0.9"')
    sh.rect(cx - r_w / 2, cy - 12, r_w, 24, fill=BOX, stroke=colour, sw=3, rx=3)
    sh.text(cx, cy + 6, c.resistor_value, T, "bold", colour, "middle", on_wire=True)
    if label is False:
        return
    lx, ly, anchor = label or (cx, cy - 26, "middle")
    sh.text(lx, ly, "in heat shrink", T, "regular", INK, anchor)


TERMINAL = role("brass")  # a crimp terminal's brass
COPPER = role("copper")  # bare wire


def terminal_down(sh, x, y, colour):
    """A wire end at (x, y) pointing down: the bare tip, and a crimped terminal on it, its latch tab to the right.

    Returns the bottom."""
    sh.add(f'<line x1="{x}" y1="{y}" x2="{x}" y2="{y + 8}" stroke="{COPPER}" stroke-width="3"/>')
    sh.rect(x - 5, y + 2, 10, 12, fill=TERMINAL, stroke=INK, sw=1.2, rx=2)  # the crimp
    sh.rect(x - 7, y + 14, 14, 30, fill=TERMINAL, stroke=INK, sw=1.2, rx=2)  # the box that takes the pin
    sh.add(f'<path d="M{x + 7},{y + 22} l5,3 v9 l-5,0 z" fill="{TERMINAL}" stroke="{INK}" stroke-width="1.2"/>')
    sh.add(f'<line x1="{x}" y1="{y - 3}" x2="{x}" y2="{y}" stroke="{colour}" stroke-width="{WIRE}"/>')
    return y + 44


def title(sh, first, second):
    sh.text(30, 34, first, 26, "bold")
    sh.text(30, 58, second, 19, "bold", MUTED)
    sh.add(f'<line x1="30" y1="70" x2="{W - 10}" y2="70" stroke="{INK}" stroke-width="1.5"/>')


SKETCHED = "Sketched, not from a photograph."
# Said under every picture that shows the card's photograph: the photograph is of a card with a cable in P1, and the
# reader's card has none there until the plug goes in.
PHOTO_CABLE = (
    "The photograph has a cable already in P1 and nothing in P2. Your card has nothing in either until you press a "
    "plug in."
)


# ----------------------------------------------------------------------------------------------
# Step pictures
# ----------------------------------------------------------------------------------------------
FLAGS = (
    f"Put a numbered tape flag on each wire, 1 to 6, about {wiring.LENGTHS['flag_back']} mm from the cut end, "
    "clear of the end that will be cut and stripped later."
)


def number_list(numbers):
    """ "wire 6", "wires 4 and 5", "wires 1, 2 and 3"; a run of four or more as "wires 1 to 5"."""
    numbers = [int(n) for n in numbers]
    if len(numbers) == 1:
        return f"wire {numbers[0]}"
    if len(numbers) > 3 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"wires {numbers[0]} to {numbers[-1]}"
    return "wires " + ", ".join(str(n) for n in numbers[:-1]) + f" and {numbers[-1]}"


def prepare(c, connector):
    """One cable's wires made ready: where wire 1 is, which wires are cut back and sleeved, which get a terminal."""
    conn = wiring.CONNECTORS[connector]
    pins = conn["pins"]
    plan = housing(c, connector)
    wired = [s for s in pins if s not in plan.cut]
    lengths = wiring.LENGTHS
    sh = Sheet(W, 100)
    title(sh, f"{connector} cable ({conn['what']}) for a {c.name}:", "which wires are cut back, which get a terminal")
    # The card and its socket, as at the top of the cavity picture: this is how wire 1 is found.
    sockets, (px, py, pw, ph) = acorn_photo_down(sh, 30, 132, 360, T, crop=(0, 60, 160, 590), subject=connector)
    tx = px + pw + 20
    ty = para(sh, tx, 98, f"The plug is drawn under socket {connector} to show which wire is which.", W - 10 - tx)
    ty = para(sh, tx, ty + 2, "Card underside up, M.2 edge to your left: wire 1 is the leftmost.", W - 10 - tx, "bold")
    ty = para(
        sh,
        tx,
        ty + 2,
        "Each wire at full length keeps the flag you gave it.",
        W - 10 - tx,
    )
    x1 = 164
    out, body = plug(sh, x1, max(py + ph + 30, ty - LINE + 14), pins)
    half = (sockets[connector][2] - sockets[connector][0]) / 2
    middle = (body[0] + body[2]) / 2
    wedge(sh, sockets[connector], (middle - half, body[1], middle + half, body[3]), down=True)
    tag_y, stubs_bottom, cut_bottom, _cut_x = plug_notes(
        sh, c, pins, plan, out, body, body[1] + 20, lengths["cut_back"]
    )
    resistors = [s for s in wired if s in c.resistors]
    end = max(stubs_bottom + (130 if resistors else 70), cut_bottom - 40)
    for sig in wired:
        x, y = out[sig]
        colour = SIGNALS[sig][0]
        sh.add(f'<line x1="{x}" y1="{y}" x2="{x}" y2="{end}" stroke="{colour}" stroke-width="{WIRE}"/>')
        sh.wire_segments.append((x, y, x, end))
        sh.add(f'<g id="terminal-wire-{pins.index(sig) + 1}">')
        bottom = terminal_down(sh, x, end, colour)
        sh.add("</g>")
        token(sh, x, bottom + 22, pins.index(sig) + 1)
    for sig in resistors:
        sh.add(f'<g id="resistor-wire-{pins.index(sig) + 1}">')  # test_steps.py reads this back
        resistor(sh, c, out[sig][0], end - 44, SIGNALS[sig][0], label=False)
        sh.add("</g>")
    wire_tags(sh, out, wired, tag_y)
    numbers = [pins.index(s) + 1 for s in wired]
    who = number_list(numbers)
    y = bottom + 62
    y = para(
        sh,
        30,
        y,
        f"{who[0].upper()}{who[1:]}: leave at full length, strip about {lengths['strip']} mm, crimp a terminal on "
        "each.",
        W - 40,
        "bold",
    )
    for sig in resistors:
        y = para(
            sh,
            30,
            y + 4,
            f"Wire {pins.index(sig) + 1} ({label_of(sig)}): the {c.resistor_value} resistor, in heat shrink, is "
            "soldered in before its terminal is crimped.",
            W - 40,
            "bold",
        )
    y = para(sh, 30, y + 4, COLOURS, W - 40)
    y = para(sh, 30, y + 4, "The plug and the terminals are sketched, not from a photograph.", W - 40, fill=MUTED)
    y = para(sh, 30, y + 4, PHOTO_CABLE, W - 40, fill=MUTED)
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"prepare {c.key} {connector}")
    return sh.svg()


def resistor_picture(c, connector):
    """Fitting the series resistor into its wire, in the order the hands do it."""
    pins = wiring.CONNECTORS[connector]["pins"]
    sig = next(s for s in pins if s in c.resistors)
    n, colour, mm = pins.index(sig) + 1, SIGNALS[sig][0], wiring.LENGTHS["resistor"]
    sh = Sheet(W, 100)
    title(sh, f"The {c.resistor_value} resistor in wire {n} ({label_of(sig)}) of the {connector} cable", SKETCHED)
    x0, x1, cut_x = 150, 640, 500  # the wire from the plug's side to its free end, and where it is cut
    rows = (
        f"1. Cut wire {n} about {mm} mm from its free end.",
        f"2. Slide a piece of the {wiring.LENGTHS['resistor_tube']} mm tube onto the wire, clear of the cut.",
        f"3. Strip {wiring.LENGTHS['strip']} mm from each cut end. Trim the resistor's leads to "
        f"{wiring.LENGTHS['resistor_lead']} mm each. Solder it in.",
        "4. Slide the tube over the resistor and both joints and shrink it.",
    )
    y = 100
    for i, text in enumerate(rows):
        sh.text(30, y, text, T, "bold")
        wy = y + 44
        gap = 0 if i == 3 else 44
        sh.add(f'<line x1="{x0}" y1="{wy}" x2="{cut_x - gap}" y2="{wy}" stroke="{colour}" stroke-width="{WIRE}"/>')
        sh.add(f'<line x1="{cut_x + gap}" y1="{wy}" x2="{x1}" y2="{wy}" stroke="{colour}" stroke-width="{WIRE}"/>')
        sh.wire_segments += [(x0, wy, cut_x - gap, wy), (cut_x + gap, wy, x1, wy)]
        token(sh, x0 - 24, wy, n)
        if i == 0:
            sh.text(x0 - 46, wy + 6, "plug", T, "regular", MUTED, "end")
            sh.text(x1 + 12, wy + 6, "free end", T, "regular", MUTED)
            sh.add(
                f'<path d="M{cut_x + gap},{wy + 14} v12 M{x1},{wy + 14} v12 M{cut_x + gap},{wy + 20} H{x1}" '
                f'stroke="{INK}" stroke-width="1.5" fill="none"/>'
            )
            sh.text((cut_x + gap + x1) / 2, wy + 44, f"{mm} mm", T, "regular", INK, "middle")
            y += 30
        if i in (1, 2):  # the tube waiting on the wire
            sh.rect(x0 + 80, wy - 14, 110, 28, fill=BOX, stroke=INK, sw=1.5, rx=10, extra='opacity="0.9"')
            sh.text(x0 + 135, wy - 22, "tube", T, "regular", MUTED, "middle")
        if i == 2:
            r_w = sh.width(c.resistor_value, T, "bold") + 16
            sh.rect(cut_x - r_w / 2, wy - 12, r_w, 24, fill=BOX, stroke=colour, sw=3, rx=3)
            sh.text(cut_x, wy + 6, c.resistor_value, T, "bold", colour, "middle", on_wire=True)
        if i == 3:
            sh.add(f'<g id="resistor-wire-{n}">')
            resistor(sh, c, cut_x, wy, colour, label=False)
            sh.add("</g>")
        y += 88
    y = para(sh, 30, y, "Crimp the terminal on this wire only after this.", W - 40, "bold")
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"resistor {c.key} {connector}")
    return sh.svg()


def cut():
    """The bought cable, a plug at each end, and where to cut it."""
    pins = wiring.CONNECTORS["P1"]["pins"]
    sh = Sheet(W, 100)
    title(sh, "Cut the Pico-EZmate cable in half:", "each half becomes one of the two cables")
    x1, top, bottom = 120, 96, 330
    out, _ = plug(sh, x1, top, pins, numbers=False)
    plug(sh, x1, bottom, pins, numbers=False, flip=True)
    middle = (top + 58 + bottom) / 2
    for x, y in out.values():
        sh.add(f'<line x1="{x}" y1="{y}" x2="{x}" y2="{middle - 9}" stroke="{BLACK_WIRE}" stroke-width="{WIRE}"/>')
        sh.add(f'<line x1="{x}" y1="{middle + 9}" x2="{x}" y2="{bottom}" stroke="{BLACK_WIRE}" stroke-width="{WIRE}"/>')
    sh.add(
        f'<line x1="{x1 - 60}" y1="{middle}" x2="{x1 + 5 * PITCH + 60}" y2="{middle}" stroke="{RED}" '
        f'stroke-width="3" stroke-dasharray="10 7"/>'
    )
    tx = x1 + 5 * PITCH + 76
    sh.text(tx, middle + 6, "cut here, in the middle", T, "bold", RED)
    sh.text(tx, top + 24, "a plug", T, "bold")
    sh.text(tx, top + 24 + LINE, "this half: one cable", T)
    sh.text(tx, bottom + 24, "a plug", T, "bold")
    sh.text(tx, bottom + 24 + LINE, "this half: the other cable", T)
    y = bottom + 58 + 36
    y = para(sh, 30, y, "The two halves are alike. Either one can be the P1 cable or the P2 cable.", W - 40, "bold")
    y = para(sh, 30, y + 4, "All six wires are black. " + SKETCHED, W - 40, fill=MUTED, dark_tail=DRAWN_LIGHT)
    sh.h = math.ceil(y - LINE + 14)
    sh.check("cut")
    return sh.svg()


def terminal_side(sh, x, y):
    """A crimped terminal seen from the side, the wire coming from the left at (x, y), the latch tab on top."""
    sh.add(f'<line x1="{x - 70}" y1="{y}" x2="{x}" y2="{y}" stroke="{BLACK_WIRE}" stroke-width="9"/>')
    sh.add(f'<line x1="{x}" y1="{y}" x2="{x + 16}" y2="{y}" stroke="{COPPER}" stroke-width="5"/>')
    sh.rect(x - 8, y - 9, 14, 18, fill=TERMINAL, stroke=INK, sw=1.5, rx=2)  # the crimp on the insulation
    sh.rect(x + 8, y - 7, 14, 14, fill=TERMINAL, stroke=INK, sw=1.5, rx=2)  # the crimp on the bare wire
    sh.rect(x + 22, y - 10, 64, 20, fill=TERMINAL, stroke=INK, sw=1.5, rx=2)  # the box
    sh.add(f'<path d="M{x + 40},{y - 10} l16,-8 l0,8 z" fill="{TERMINAL}" stroke="{INK}" stroke-width="1.5"/>')
    return x + 86


def crimp():
    """Strip and crimp."""
    sh = Sheet(W, 100)
    title(sh, "Crimp a terminal on each wire", SKETCHED)
    # 1: strip
    sh.text(30, 100, f"1. Strip about {wiring.LENGTHS['strip']} mm.", T, "bold")
    sh.add(f'<line x1="40" y1="150" x2="150" y2="150" stroke="{BLACK_WIRE}" stroke-width="9"/>')
    sh.add(f'<line x1="150" y1="150" x2="172" y2="150" stroke="{COPPER}" stroke-width="5"/>')
    sh.add(f'<path d="M150,166 v12 M172,166 v12 M150,172 h22" stroke="{INK}" stroke-width="1.5" fill="none"/>')
    sh.text(161, 198, f"{wiring.LENGTHS['strip']} mm", T, "regular", INK, "middle")
    # 2: crimp
    sh.text(270, 100, "2. Crimp the terminal on.", T, "bold")
    end = terminal_side(sh, 350, 162)
    sh.add(f'<path d="M{end - 38},{134} v10" stroke="{MUTED}" stroke-width="1.2"/>')
    sh.text(end - 38, 130, "latch tab", T, "regular", MUTED, "middle")
    sh.text(270, 210, "One crimp grips the bare wire,", T)
    sh.text(270, 210 + LINE, "the other the insulation.", T)
    sh.h = 262
    sh.check("crimp")
    return sh.svg()


FLAG_WIRE = 150  # a full wire as drawn, from the plug to its cut face
FLAG_AT = 62  # a flag's centre, as drawn, above the cut face


def flagged(sh, connector, sockets, x1, y, mark=True):
    """The half cable before anything is cut: its plug under socket `connector`, six full black wires, a flag on each.

    x1: the x of wire 1. mark: draw how far from the cut end the flags are.
    Returns ({signal: its wire's cut face}, the plug's body).
    """
    pins = wiring.CONNECTORS[connector]["pins"]
    out, body = plug(sh, x1, y, pins)
    half = (sockets[connector][2] - sockets[connector][0]) / 2
    middle = (body[0] + body[2]) / 2
    wedge(sh, sockets[connector], (middle - half, body[1], middle + half, body[3]), down=True)
    end = body[3] + FLAG_WIRE
    ends = {}
    for sig, (x, y0) in out.items():
        n = pins.index(sig) + 1
        sh.add(f'<line x1="{x}" y1="{y0}" x2="{x}" y2="{end}" stroke="{BLACK_WIRE}" stroke-width="{WIRE}"/>')
        sh.add(f'<g id="flag-wire-{n}">')  # test_steps.py reads this back
        token(sh, x + 15, end - FLAG_AT, n)
        if n == 1:  # the cable's name, written on wire 1's flag: off the card the two halves look alike
            sh.text(x - 12, end - FLAG_AT + 6, connector, T, "bold", INK, "end")
        sh.add("</g>")
        ends[sig] = (x, end)
    if mark:
        x = out[pins[-1]][0] + 46
        sh.add(
            f'<path d="M{x - 6},{end - FLAG_AT} h8 M{x - 6},{end} h8 M{x - 2},{end - FLAG_AT} V{end}" '
            f'stroke="{INK}" stroke-width="1.5" fill="none"/>'
        )
        sh.text(x + 10, end - FLAG_AT / 2 - 5, f"about {wiring.LENGTHS['flag_back']} mm", T)
        sh.text(x + 10, end - FLAG_AT / 2 - 5 + LINE, "from the cut end", T)
    return ends, body


def flag(connector):
    """The flag step's own picture: the plug in its socket, all six wires whole, a numbered flag on each."""
    conn = wiring.CONNECTORS[connector]
    count = len(conn["pins"])
    sh = Sheet(W, 100)
    title(sh, f"{connector} cable ({conn['what']}): flag the {count} wires", "nothing is cut in this step")
    sockets, (px, py, pw, ph) = acorn_photo_down(sh, 30, 132, 360, T, crop=(0, 60, 160, 590), subject=connector)
    tx = px + pw + 20
    ty = para(sh, tx, 98, f"Press the plug into socket {connector}.", W - 10 - tx, "bold")
    ty = para(sh, tx, ty + 2, "Card underside up, M.2 edge to your left: wire 1 is the leftmost.", W - 10 - tx, "bold")
    ty = para(sh, tx, ty + 2, FLAGS, W - 10 - tx)
    ends, _body = flagged(sh, connector, sockets, 164, max(py + ph + 30, ty - LINE + 14))
    y = max(e[1] for e in ends.values()) + 40
    y = para(sh, 30, y, f"All {count} wires stay whole in this step. Next: the meter check of wire 1.", W - 40, "bold")
    y = para(
        sh,
        30,
        y + 4,
        f"All {count} wires are black. The plug and the flags are sketched. {PHOTO_CABLE}",
        W - 40,
        fill=MUTED,
        dark_tail=DRAWN_LIGHT,
    )
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"flag {connector}")
    return sh.svg()


def ground_check(connector):
    """Before anything is cut: wire 1 is ground, so a meter from its end to the card's ground tells which end is 1."""
    pins = wiring.CONNECTORS[connector]["pins"]
    sh = Sheet(W, 100)
    title(
        sh,
        "Check which wire is wire 1, before cutting any wire back",
        f"the plug in socket {connector}, the Acorn out of any slot",
    )
    crop = (0, 0, 330, 590)
    sockets, (px, py, pw, ph) = acorn_photo_down(sh, 30, 132, 470, T, crop=crop, subject=connector)
    k = pw / (crop[3] - crop[1])
    x0, y0, x1, y1 = ACORN_PAD  # in acorn-cw.jpg; a quarter turn clockwise takes (x, y) to (crop height - y, x)
    pad = (px + (crop[3] - y1) * k, py + (x0 - crop[0]) * k, px + (crop[3] - y0) * k, py + (x1 - crop[0]) * k)
    highlight(sh, pad)
    tx = px + pw + 16
    sh.text(tx, (pad[1] + pad[3]) / 2 - 38, "the plated half-round", T, "bold")
    sh.text(tx, (pad[1] + pad[3]) / 2 - 16, "mounting pad at the", T, "bold")
    sh.text(tx, (pad[1] + pad[3]) / 2 + 6, "end of the card", T, "bold")
    sh.text(tx, (pad[1] + pad[3]) / 2 + 28, "not the round holes", T, "bold", RED)
    mx = 620  # the meter's left edge: the plug is under its socket where that leaves the meter room
    socket_middle = (sockets[connector][0] + sockets[connector][2]) / 2
    x1p = min(max(socket_middle - 2.5 * PITCH, 64), mx - 5 * PITCH - 64)
    ends, body = flagged(sh, connector, sockets, x1p, py + ph + 34, mark=False)
    my = body[1] + 10
    meter(sh, mx, my)
    w1 = ends[pins[0]]
    sh.add(
        f'<path d="M{mx},{my + 120} C{mx - 60},{my + 250} {w1[0] + 120},{w1[1] + 70} {w1[0]},{w1[1]}" fill="none" '
        f'stroke="{RED}" stroke-width="4"/>'
    )
    pc = ((pad[0] + pad[2]) / 2, (pad[1] + pad[3]) / 2)
    sh.add(
        f'<path d="M{mx + 100},{my} C{mx + 100},{my - 60} {pc[0] + 40},{pc[1] + 70} {pc[0]},{pc[1]}" fill="none" '
        f'stroke="{BLACK_WIRE}" stroke-width="4"/>'
    )
    sh.add(
        f'<circle cx="{w1[0]}" cy="{w1[1]}" r="5" fill="{RED}"/>'
        f'<circle cx="{pc[0]}" cy="{pc[1]}" r="5" fill="{BLACK_WIRE}"/>'
    )
    y = w1[1] + 78
    y = para(
        sh,
        30,
        y,
        "Press the probe tip, or a pin held to it, against the cut face of the wire flagged 1; the other probe "
        f"on the mounting pad: the meter must beep. Wire flagged {len(pins)}: it must stay silent.",
        W - 40,
        "bold",
    )
    y = para(
        sh,
        30,
        y + 4,
        f"If wire {len(pins)} beeps instead, the numbering is reversed: take the flags off and number from the "
        "other end, then check again.",
        W - 40,
        "bold",
        RED,
    )
    y = para(sh, 30, y + 4, NOT_TOLD_APART, W - 40, "bold")
    y = para(
        sh,
        30,
        y + 4,
        "Wire 1's beep shows only that wire 1 and the pad are joined. The plug, the flags and the meter are sketched. "
        + PHOTO_CABLE,
        W - 40,
        fill=MUTED,
    )
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"ground check {connector}")
    return sh.svg()


def card():
    """The connector end of the card's underside, labelled: what the device-info page shows of the card itself."""
    sh = Sheet(W, 100)
    title(
        sh,
        "The Acorn's connector end, seen from the underside",
        "a LiteFury in the photograph, standing in for the Acorn",
    )
    crop = (0, 0, 522, 640)
    _sockets, (px, py, pw, ph) = acorn_photo_down(sh, 30, 132, W - 60, T, crop=crop)
    k = pw / (crop[3] - crop[1])
    x0, y0, x1, y1 = ACORN_PAD  # in acorn-cw.jpg; a quarter turn clockwise takes (x, y) to (crop height - y, x)
    pad = (px + (crop[3] - y1) * k, py + (x0 - crop[0]) * k, px + (crop[3] - y0) * k, py + (x1 - crop[0]) * k)
    highlight(sh, pad)
    y = py + ph + 30
    rows = (
        (
            "P1 and P2",
            "the two 6-pin Molex Pico-EZmate sockets: P1 is JTAG, P2 the serial pair and two spare pins. "
            "Pin 1 of each is the end nearest the M.2 edge connector.",
        ),
        (
            "The half-round plated pad",
            "at the end of the card (boxed, right): the card's mounting pad. The meter check of wire 1 puts a "
            "probe on it.",
        ),
        ("The M.2 edge connector", "is off the picture to the left: this is the end of the card away from it."),
    )
    for name, words in rows:
        sh.text(30, y, name, T, "bold")
        y = para(sh, 30, y + LINE, words, W - 40) + 6
    y = para(
        sh,
        30,
        y + 2,
        f"Photo: RHS Research (a LiteFury's underside, standing in for the Acorn). {PHOTO_CABLE}",
        W - 40,
        fill=MUTED,
    )
    sh.h = math.ceil(y - LINE + 14)
    sh.check("card")
    return sh.svg()


def push():
    """Which way round a terminal goes into its cavity, and the pull that tests it."""
    sh = Sheet(W, 100)
    title(sh, "Push each terminal into its cavity", SKETCHED)
    sh.text(30, 100, "1. Push it in, latch tab towards the window, until it clicks.", T, "bold")
    hx, hy = 250, 150
    sh.rect(hx, hy, 150, 60, fill=role("housing"), stroke=INK, sw=3, rx=6)  # the housing, cut through one cavity
    sh.rect(hx + 46, hy - 4, 18, 8, fill=INK, rx=2)  # its window: the mark the cavity pictures use
    end = terminal_side(sh, hx - 30, hy + 30)
    sh.add(f'<path d="M{hx - 150},{hy + 62} h60" stroke="{INK}" stroke-width="2.5"/>')
    sh.add(f'<path d="M{hx - 94},{hy + 56} l10,6 l-10,6 z" fill="{INK}"/>')
    sh.text(hx + 55, hy - 14, "window", T, "regular", MUTED, "middle")
    sh.text(end - 80, hy + 84, "latch tab, under the window", T, "regular", MUTED)
    sh.text(hx + 170, hy + 22, "housing, cut through", T, "regular", MUTED)
    sh.text(hx + 170, hy + 22 + LINE, "one cavity", T, "regular", MUTED)
    y = para(sh, 30, hy + 128, "2. Pull the wire gently. The terminal must stay in.", W - 40, "bold")
    sh.rect(34, y - 11, 18, 8, fill=INK, rx=2)
    y = para(sh, 64, y, "the window, as marked on the housing in the cavity picture", W - 74)
    sh.h = math.ceil(y - LINE + 14)
    sh.check("push")
    return sh.svg()


def check_picture(exception=None):
    """Buzzing a wire through: one probe on a plug contact, the other on the terminal in its cavity.

    exception: (wire number, resistor value) of a wire the buzzer does not check, for that cable's own picture."""
    pins = wiring.CONNECTORS["P1"]["pins"]
    sh = Sheet(W, 100)
    title(sh, "Check every wire with a meter", SKETCHED)
    mx, my = 40, 96
    sh.rect(mx, my, 130, 170, fill=role("meter"), stroke=INK, sw=3, rx=12)  # the meter
    sh.rect(mx + 14, my + 14, 102, 44, fill=role("meter-display"), stroke=INK, sw=1.5, rx=4)
    sh.text(mx + 65, my + 43, "beep", T, "bold", role("on-meter"), "middle")
    sh.add(f'<circle cx="{mx + 65}" cy="{my + 110}" r="30" fill="{role("knob")}"/>')
    sh.add(f'<path d="M{mx + 65},{my + 110} l0,-26" stroke="{ON_BODY}" stroke-width="4"/>')
    out, body = plug(sh, 330, 96, pins)
    cx, cy = 400, 250  # a cavity
    sh.rect(cx - 59, cy - 22, 118, 44, fill=BOX, stroke=INK, sw=3, rx=6)
    token(sh, cx + 35, cy, 1)
    px = out[pins[0]][0] - 12  # contact 1, reached from the meter's side
    sh.add(
        f'<path d="M{mx + 130},{my + 50} C{mx + 180},{my + 50} {px - 60},{my + 24} {px},{my + 24}" fill="none" '
        f'stroke="{RED}" stroke-width="4"/>'
    )
    sh.add(
        f'<path d="M{mx + 130},{my + 130} C{mx + 210},{my + 130} {cx - 140},{cy} {cx - 20},{cy}" fill="none" '
        f'stroke="{BLACK_WIRE}" stroke-width="4"/>'
    )
    sh.add(
        f'<circle cx="{px}" cy="{my + 24}" r="5" fill="{RED}"/>'
        f'<circle cx="{cx - 20}" cy="{cy}" r="5" fill="{BLACK_WIRE}"/>'
    )
    sh.text(body[0], body[3] + 26, "one probe on the metal contact of the plug", T)
    sh.text(cx - 59, cy + 46, "the other probe on the metal terminal,", T)
    sh.text(cx - 59, cy + 46 + LINE, "through the opening on the pin side of the housing", T)
    y = cy + 108
    y = para(sh, 30, y, "Set the meter to continuity. For each wire, touch its contact on the plug and "
             "its terminal in the housing: the meter must beep.", W - 40, "bold")  # fmt: skip
    y = para(sh, 30, y + 4, "Then try every other cavity: silent.", W - 40, "bold")
    if exception:
        words = CHECK_EXCEPTION.format(n=exception[0], value=exception[1])
        y = para(sh, 30, y + 4, words, W - 40, "bold", RED)
    sh.h = math.ceil(y - LINE + 14)
    sh.check("check")
    return sh.svg()


SHARED = {
    "acorn-card-underside.svg": card,
    "acorn-cable-cut.svg": cut,
    "acorn-cable-crimp.svg": crimp,
    "acorn-cable-push.svg": push,
    "acorn-cable-check.svg": check_picture,
}


def flag_name(connector):
    return f"acorn-cable-{connector.lower()}-flag.svg"


def ground_check_name(connector):
    return f"acorn-cable-{connector.lower()}-ground-check.svg"


def prepare_name(c, connector):
    return f"acorn-cable-{c.key}-{connector.lower()}-prepare.svg"


def resistor_name(c, connector):
    return f"acorn-cable-{c.key}-{connector.lower()}-resistor.svg"


def has_resistor(c, connector):
    return any(s in c.resistors for s in wiring.CONNECTORS[connector]["pins"])


# ----------------------------------------------------------------------------------------------
# The procedure, as Markdown
# ----------------------------------------------------------------------------------------------
SHEETS = {"pi5": "acorn-wiring-pi5", "blade": "acorn-wiring-computeblade"}


def power_off_if_on(c):
    """The carrier's own power-off sentence, for a step that needs the host off: every page that powers a host
    off, or presumes it off, says it in these words (on a blade, the site operator is asked first)."""
    return f"If the {c.name} is on, {c.power_off[0].lower()}{c.power_off[1:]}"


def power_off_when(c, when):
    """The same words as a sentence of a page, as two sentences so that neither is long: the condition first
    (`when`: "the Compute Blade is on"), so that nobody acts before reading it, then the carrier's own power-off
    sentence."""
    host = "it" if when.startswith(f"the {c.name}") else f"the {c.name}"
    return f"If {when}, {host} must be off first. {c.power_off}"


# Taking the card out of its slot: only what the repo records. The blade's screw and driver are in the parts
# list (wiring.toml, the PH1 screwdriver); the Pi 5's HAT is recorded as holding the card by a screw at its far end,
# and no size or driver for it. How the card then leaves the slot is recorded for neither.
# The maker's own page for how a card is held in each carrier's slot: (the link's words, its address). What the
# pages say of the screw and of putting the card in is from there, and links it once where it is said.
MAKER = {
    "blade": (
        "the Compute Blade's assembly guide",
        "https://github.com/uptime-lab/compute-blade/blob/main/docs/docs/blade/getting-started/assembly.mdx",
    ),
    "pi5": ("Waveshare's page for the HAT", "https://www.waveshare.com/poe-m.2-hat-plus-b.htm"),
}


def maker_link(c):
    text, address = MAKER[c.key]
    return f"[{text}]({address})"


CARD_OUT = {
    "blade": "Take its screw out first: an M2x2.5 screw with an M2 nylon washer, which takes a PH1 driver ({maker}). "
    "Leave the M2x2.5 standoff in its threaded insert.",
    "pi5": "Take the screw at its far end out first: the SSD mounting screw the HAT ships with ({maker}).",
}
# Said with the second fitting step, on the page: its action 4 is drawn in the fitting picture, which cannot link.
CARD_IN = {
    "blade": "How the card goes in (action 4) is from {maker}.",
    "pi5": "The screw of action 4 is the one {maker} lists.",
}


def card_out(c):
    """The sentence that says how a card is taken out of its slot, for a step that needs it out."""
    return CARD_OUT[c.key].format(maker=maker_link(c))


# Said with the first step of a later cable's page, for a reader who starts there.
def still_whole(c, reach_n):
    """What the first step of a later cable's page says about a Molex cable that is still whole: the reach check is
    done before the cut, in step `reach_n` of the first cable's first page."""
    first = pages.link(c.key, next(iter(GUIDE.values()))[0] + "-1")
    return (
        f"If the Molex cable is still whole, do the reach check first: step {reach_n} of {first}. "
        "Then cut it in the middle with side cutters: each half is one cable."
    )


# The words the first cable's two steps before any flag start with, as the overview quotes them by number.
CUT_HALF = "Cut the Molex cable in half"
REACH = "Check that each half reaches"
# A cable's first step: its wires are found and flagged with the plug in the card's socket, the card in the hand.
CARD_OUT_STEP = "Have the Acorn out of its slot."


def card_out_step(c):
    """The step that has the card out of its slot and in the hand: the power off first, the screw, and static."""
    return f"{CARD_OUT_STEP} {power_off_when(c, 'it is fitted')}\n\nThen take the card out. {card_out(c)}\n\n{STATIC}"


def hat_header(c):
    """Where the housings go on a host with a HAT: on the pins of its stacking header; empty where there is no HAT."""
    if not c.hat:
        return ""
    return (
        f"The {c.hat.name} is on the {c.name}, with its stacking header fitted. Each housing goes on the pins that "
        "come up through the HAT."
    )


def header_words(name):
    """A header's name as words in a sentence: \"UART\" becomes \"UART header\"."""
    return name if any(w in name.lower() for w in ("header", "port")) else f"{name} header"


def resistor_wire(c, connector):
    """The number of the wire of this cable that has the series resistor in it, or None."""
    pins = wiring.CONNECTORS[connector]["pins"]
    signals = [s for s in pins if s in c.resistors]
    if not signals:
        return None
    assert len(signals) == 1, signals  # the pages are written for one
    assert signals[0] not in housing(c, connector).cut, signals  # a resistor in a wire that is cut back: bad data
    return pins.index(signals[0]) + 1


def resistor_reads(c):
    """What a meter may show for the series resistor: its value within its tolerance, rounded outwards to 10 Ω."""
    ohms = int(re.fullmatch(r"(\d+) Ω", c.resistor_value).group(1))
    off = ohms * c.resistor_percent / 100
    return f"{math.floor((ohms - off) / 10) * 10} to {math.ceil((ohms + off) / 10) * 10} Ω"


def except_resistor(c, connector):
    """ " except wire 3" where a wire of this cable has the series resistor in it, which the buzzer does not show."""
    n = resistor_wire(c, connector)
    return f" except wire {n}" if n else ""


def through_resistor(c, connector):
    """What the meter shows on a wire that has the series resistor in it: said where every wire "must beep"."""
    n = resistor_wire(c, connector)
    if n is None:
        return ""
    return (
        f"**Wire {n} is the exception: it has the {c.resistor_value} resistor in it. Leave wire {n} until last and "
        "read it in ohms, not by the buzzer**. A continuity buzzer usually sounds only below some tens of ohms, so "
        "through the resistor it will usually stay silent. Set the meter to ohms, on "
        "auto-range or the 2 kΩ range, and touch the two probes together first: it must read close to 0.\n\n"
        f"Then, between wire {n}'s contact on the plug and its terminal, it must read {resistor_reads(c)}. Close "
        "to 0 there means the resistor is bridged or was left out. Over-range (OL, or a lone 1 at the left of the "
        f"display) means a bad joint or the wrong wire. So does any other value. "
        f"Between wire {n}'s "
        "contact and every other cavity it must show over-range."
    )


CHECK_EXCEPTION = (
    "Wire {n} has the {value} resistor in it. It will not beep: read it in ohms, last, as the next step says."
)


def check_name(c, connector):
    """The meter picture for this cable: the shared one, or its own when one wire is not checked by the buzzer."""
    if resistor_wire(c, connector) is None:
        return "acorn-cable-check.svg"
    return f"acorn-cable-check-{c.key}-{connector.lower()}.svg"


def resistor_reason(c, sig):
    """Why a wire has a series resistor, from the wiring: its host pin is also a JTAG wire's."""
    gpio = c.headers[c.wires[sig][0]].pins[c.wires[sig][1]].get("gpio")
    shared = [
        s for s in ("TDI", "TDO", "TCK", "TMS") if c.headers[c.wires[s][0]].pins[c.wires[s][1]].get("gpio") == gpio
    ]
    if not gpio or not shared:
        raise wiring.WiringError(f"{c.key}: {sig} has a series resistor and shares its pin with no JTAG wire: say why")
    return (
        f"The resistor is there because {label_of(sig)} lands on {gpio}, which is also JTAG {shared[0]}. The "
        f"{c.resistor_value} in the wire is meant to let JTAG through if the FPGA drives {label_of(sig)}."
    )


def shell_control(c):
    """Before the first housing goes on: the shell is probed against a ground pin the housings will cover, so that a
    shell that is not ground is found. "" where a header pin is the reference."""
    if not c.shell_control:
        return ""
    return (
        f"Put one meter probe on {c.reference} and the other on {c.control}, as in the picture: it must beep. The "
        "checks below rely on this. If it does not beep, try the shell of another USB socket, and use the one that "
        f"beeps for the rest of this page. If none beeps, stop and tell {c.contact}."
    )


# The guide's two nouns, said once at the top: a distributor's own listing of the cable uses another.
PLUG_WORDS = (
    "This guide calls the cable's ends plugs and the Acorn's connectors sockets. A distributor lists the cable as "
    "socket to socket."
)


def procedure_parts(c, restart=False):
    """Building both cables for one carrier, as parts: {"head", one per connector, "fit", "tail": lines}.

    restart: number the steps from 1 in each part, for a part that is a page of its own. The first cable's
    part starts with cutting the bought cable in half.
    """
    lengths = wiring.LENGTHS
    sheet = (f"The finished wiring: Acorn to {c.name}", f"{SHEETS[c.key]}.png")
    used = [s for conn in wiring.CONNECTORS.values() for s in conn["pins"] if s in c.wires]
    labels = list(dict.fromkeys(label_of(s) for s in used))
    balls = [label_of(s) for s in used if "ball" in wiring.SIGNALS[s]]

    spares = sum(
        1 for s in wiring.CONNECTORS["P2"]["pins"] if s in c.wires and wiring.SIGNALS[s]["what"] == "spare GPIO"
    )
    count = {1: "one", 2: "two", 3: "three"}.get(spares, str(spares))
    spare = f" and {count} spare GPIO{'s' if spares > 1 else ''}" if spares else ""

    def listed(words):
        return ", ".join(words[:-1]) + f" and {words[-1]}" if len(words) > 1 else words[0]

    out = [
        tables.BANNER.strip(),
        "",
        bench_run(c),
        "",
        "### What you will have",
        "",
        f"Two short cables from the Acorn's two connectors to the {c.name}"
        + (f" with the {c.hat.name}" if c.hat else "")
        + f". The P1 cable carries JTAG. The P2 cable carries the serial port{spare}.",
        "",
        f"{listed(labels)} are the names on the pictures for each wire. {listed(balls)} are the FPGA's pin names.",
        "",
        PLUG_WORDS,
        "",
        markdown_image(*sheet),
        "",
        "### Parts and tools",
        "",
        tables.bom(c).strip(),
        "",
        "### Steps",
        "",
    ]
    n = 0
    parts = {"head": out}
    target = parts[next(iter(wiring.CONNECTORS))] = []

    def step(text, *images):
        nonlocal n
        n += 1
        target.extend([f"**{n}.** {text}", ""])
        for alt, name in images:  # a picture shown again says why in the step's words (again)
            target.extend([markdown_image(alt, name), ""])

    step(card_out_step(c))
    pairs = [
        f"Hold {'one plug' if i == 0 else 'the other plug'} at socket {k}, and lay its wires from there to the "
        f"{header_words(c.headers[housing(c, k).header].name)}, along the way that cable will run. "
        "Put a strip of tape on the wires where they reach the header. "
        "Straighten the wires and measure that run, from the plug to the tape."
        for i, k in enumerate(wiring.CONNECTORS)
    ]
    step(
        f"{REACH}, before the cable is cut and before any wire is cut back or crimped. "
        + power_off_when(c, f"the {c.name} is on")
        + "\n\nWith the card out of its slot, hold the card over the slot where it will sit. Leave the cable whole. "
        "First straighten the cable and measure its wires, from where they leave one plug to where they leave "
        "the other. "
        "Half of that length is the longest run a half can have.\n\n"
        + "\n\n".join(pairs)
        + f"\n\nEach run must be at least {wiring.LENGTHS['slack']} mm shorter than half the cable's length. "
        + "That is the wire that is stripped, crimped and bent into the housing. "
        # the number itself, from the cable's listed length, so a builder can compare a measured run with it
        + f"For the {wiring.listed_mm(c)} mm cable the listing gives, that is at most "
        + f"{wiring.listed_mm(c) // 2 - wiring.LENGTHS['slack']} mm a run."
        "\n\nIf a run is longer, stop before you cut: this guide uses each half at the length it has. "
        f"Tell {c.contact} which run falls short, and by about how many millimetres.",
        (
            f"Where each half must reach on a {c.name}",
            png(reach_name(c)),
        ),
    )
    reach_n = n  # the number of the reach check, for the step that says what to do if the cable is still whole
    step(
        f"{CUT_HALF} with side cutters, in the middle. Each half is one cable. The reach check above comes first on "
        "purpose: a cut cable cannot be made longer.",
        ("The cable, cut in the middle", "acorn-cable-cut.png"),
    )
    cavity = {}
    for connector, conn in wiring.CONNECTORS.items():
        plan = housing(c, connector)
        data = c.headers[plan.header]
        pins = conn["pins"]
        shape = f"{data.columns}×{(plan.last - plan.first + 1) // data.columns}"
        cavity[connector] = (f"Which wire goes in which cavity, {connector} cable", png(file_name(c, connector)))
        prep = (f"The {connector} cable: its wires prepared", png(prepare_name(c, connector)))
        flags = (
            f"The {connector} plug in socket {connector}, a flag on each wire",
            png(flag_name(connector)),
        )
        kept = [pins.index(s) + 1 for s in pins if s not in plan.cut]
        cut_n = [pins.index(s) + 1 for s in plan.cut]
        cut_who = number_list(cut_n)
        target = parts.setdefault(connector, [])
        if restart and not target:
            n = 0
        target.extend([f"#### The {connector} cable ({conn['what']})", ""])
        if connector != next(iter(wiring.CONNECTORS)):  # the first cable's part has it as its first step, above
            step(f"{card_out_step(c)}\n\n{still_whole(c, reach_n)}")
        half = "one" if connector == next(iter(wiring.CONNECTORS)) else "the other"
        flag = [
            f"Press the plug of {half} half into socket {connector} on the underside of the Acorn. "
            "Hold the card underside up with the M.2 edge to your left: wire 1 is the leftmost. "
            "In the picture under this step, the card in the photograph has a cable already in P1 and nothing in P2. "
            "Your card has nothing in either socket until you press a plug in.",
            f"Put a numbered tape flag on each of the {len(pins)} wires, 1 at the left to {len(pins)}, about "
            f"{lengths['flag_back']} mm from the cut end. "
            "Keep each flag clear of the end that will be cut and stripped later. "
            f"Write {connector} on the flag of wire 1 as well: off the card, the two halves look alike.",
        ]
        check = [
            "With the plug still in the socket (the Acorn out of any slot), set the meter to continuity. "
            "Press the probe tip, or a pin held to it, against the cut face of the wire flagged 1 (it is not "
            "stripped yet). Put the other probe on the plated half-round mounting pad at the end of the card, "
            "not on the round holes. It must beep.",
            f"Do the same with the wire flagged {len(pins)}: it must stay silent.",
            f"If wire {len(pins)} beeps instead, stop: the numbering is reversed; take the flags off and number from "
            f"the other end. Then do items {REDO[0]} and {REDO[1]} of this step again, with the flags renumbered. "
            + NEITHER.format(strip=lengths["strip"], last=len(pins)),
            BOTH.format(last=len(pins), contact=c.contact, schematic=SCHEMATIC),
            "Take the plug out again.",
        ]
        step(
            f"Find wire 1 of the {connector} cable and flag the wires, before cutting any wire back.\n\n"
            + "\n".join(f"{i}. {line}" for i, line in enumerate(flag, 1)),
            flags,
        )
        step(
            f"{wire_one_check(connector)}, with a meter, before cutting any wire back.\n\n"
            + "\n".join(f"{i}. {line}" for i, line in enumerate(check, 1)),
            (
                f"Checking wire 1 with a meter, plug in socket {connector}",
                png(ground_check_name(connector)),
            ),
        )
        one = len(cut_n) == 1
        step(
            f"{BEFORE_CUT} from wire 1, the wire the meter check found. "
            f"{cut_who[0].upper()}{cut_who[1:]} {'is the wire' if one else 'are the wires'} at the end of the plug "
            f"farthest from wire 1. {'It carries flag' if one else 'They carry flags'} "
            f"{number_list(cut_n).split(' ', 1)[1]}: if not, cut nothing and do the meter check again.\n\n"
            f"Cut {cut_who} off about {lengths['cut_back']} mm from the plug. Shrink a piece of the "
            f"{lengths['tube']} mm tube over "
            f"{'the cut end' if one else 'each cut end'}, with the hot air kept off the plug. "
            f"{'The wire goes' if one else 'These wires go'} in no cavity. "
            f"{'The flag goes' if one else 'The flags go'} with the offcut{'' if one else 's'}: "
            f"{'the stub is the only wire' if one else 'the stubs are the only wires'} at the plug without a flag. "
            f"Wire {len(pins)} is VCC, 3.3 V from the Acorn: it must never reach the host. "
            f"[The NiteFury schematic]({SCHEMATIC}) gives the 3.3 V. "
            f"LiteX's Acorn platform file calls the 215 equivalent to the NiteFury and the 101 to the LiteFury. "
            f"Leave {number_list(kept)} at full length.",
            prep,
        )
        for sig in (s for s in pins if s in c.resistors and s not in plan.cut):
            step(
                f"Cut wire {pins.index(sig) + 1} ({label_of(sig)}) about {lengths['resistor']} mm from its free end. "
                f"Slide a piece of the {lengths['resistor_tube']} mm tube onto the wire, clear of the cut. "
                f"Strip about {lengths['strip']} mm from each cut end. "
                f"Trim the resistor's leads to about {lengths['resistor_lead']} mm each.\n\n"
                f"Solder the {c.resistor_value} resistor between the two cut ends. "
                "Slide the tube over the resistor and both joints and shrink it. Crimp the terminal only after this."
                "\n\n" + resistor_reason(c, sig),
                (f"The resistor fitted into wire {pins.index(sig) + 1}", png(resistor_name(c, connector))),
            )
        step(
            f"Strip about {lengths['strip']} mm from {number_list(kept)}. Crimp a Dupont terminal on each.",
            ("Stripping and crimping", "acorn-cable-crimp.png"),
        )
        warning = turned_warning(c, plan)
        if turned_harms(c, plan):
            warning = f"{warning} {HARM}"
        step(
            f"Hold the empty {shape} housing with the wire openings facing you and its long side upright, as in "
            "the picture. Until it is marked, either way up is the same. "
            f"Mark {'the top left corner' if data.columns > 1 else 'the top end'} with a paint pen or a dot of tape: "
            f"that is the pin {plan.first} corner. "
            "For each wire, read the number on its flag and find the same number in the picture: that is the "
            f"cavity its terminal goes in.\n\n{warning} "
            f"{cut_who[0].upper()}{cut_who[1:]} {'goes' if one else 'go'} in no cavity.",
            cavity[connector],
        )
        # A step quotes its cavity picture again where the reader needs it, as a picture of the step itself (its
        # words say why it is there again): a printed step keeps its words and its pictures on one sheet.
        step(
            "Push each terminal into its cavity, latch tab towards the window, until it clicks. "
            "Pull each wire gently: the terminal must stay in. "
            + again(connector, "to read each wire's cavity from", "under the picture of how a terminal goes in"),
            ("Which way round a terminal goes in, and the pull test", "acorn-cable-push.png"),
            cavity[connector],
        )
        step(
            f"{CHECK_EACH} Set the meter to continuity. The probes go as in the picture: one on a contact of the "
            "plug, the other on a terminal. The other probe goes through the opening on the pin side of the housing. "
            "The plug's contacts are 1.2 mm apart: use a fine probe or a sewing pin held to the probe.",
            ("A meter between the plug and the housing", png(check_name(c, connector))),
        )
        step(
            f"{CHECK_CAVITY} For each wire{except_resistor(c, connector)}: read the number on its flag and find it in "
            "the picture. Put one probe on that wire's contact on the plug and the other on the terminal in "
            "that cavity: it must beep. Every other cavity must stay silent for that contact.\n\n"
            + f"Then, with the meter still on continuity, take {number_list(cut_n).replace('wire', 'contact')} of the "
            f"plug, counted from contact 1: {'it is the wire' if one else 'they are the wires'} you cut back. Put one "
            f"probe on {'it' if one else 'each'} and the other on every terminal in the housing in turn: it must stay "
            "silent each time.\n\n"
            + (f"{through_resistor(c, connector)}\n\n" if has_resistor(c, connector) else "")
            + again(connector, "to read each wire's cavity from"),
            cavity[connector],
        )
    target = parts["fit"] = []
    if restart:
        n = 0
    target.extend(["#### Fit the cables", ""])
    fits = []
    for connector in wiring.CONNECTORS:
        plan = housing(c, connector)
        data = c.headers[plan.header]
        whole = (plan.first, plan.last) == (1, data.count)
        on = data.name if whole else f"{data.name} pins {plan.first} to {plan.last}"
        pin = (
            f"the pin printed {plan.first} beside the header"
            if data.printed
            else f"pin {plan.first}, counted as in the picture"
        )
        fits.append(f"the {connector} housing on the {on} with its marked corner on {pin}")
    first = next(iter(wiring.CONNECTORS.values()))["pins"][0]
    # The bench check, one picture to a step: each housing fitted with its cavity picture again, then the beeps.
    why = "for which wire goes in which cavity, and which corner is marked"
    hat_para = f"{hat_header(c)}\n\n" if hat_header(c) else ""
    start = (
        f"{BENCH_START} {power_off_when(c, f'the {c.name} is on')}\n\n"
        f"{hat_para}"
        f"The Acorn stays out of its slot; if it is fitted, take it out. {card_out(c)}\n\n{METER_PROOF} "
    )
    if c.shell_control:
        step(
            start + shell_control(c),
            (f"Is the shell ground? One probe on it, one on {c.control}", png(shell_control_name(c))),
        )
        start = ""
    for i, (connector, picture) in enumerate(cavity.items()):
        step(
            (f"{start}Then fit {fits[i]}." if i == 0 and start else f"Fit {fits[i]}.") + " " + again(connector, why),
            picture,
        )
    step(
        f"{BENCH_BEEP} Put one meter probe "
        f"on contact 1 ({label_of(first)}) of a plug. Put the other on {c.reference}: it must "
        "beep. Do the same for the other plug.\n\n"
        f"Then contact {len(pins)} of each plug ({label_of(pins[-1])}, the wire "
        f"you cut back): against {c.reference_short} and against every other contact it must be silent. "
        "Contact 1's beep "
        f"shows only that contact 1 and {c.reference_short} are joined. " + ground_shows_way_round(c),
        (f"The bench check on a {c.name}", png(shell_check_name(c))),
    )
    actions = fit_actions(c)
    for half, (words, numbers) in enumerate(zip(FIT_STEPS, FIT_HALVES), 1):
        step(
            words
            + (f" {FIT_STATIC}" if half == 1 else f" {CARD_IN[c.key].format(maker=maker_link(c))}")
            + "\n\n"
            + "\n".join(f"{n}. {actions[n - 1]}" for n in numbers),  # a list from 4 starts at 4
            (fit_alt(c, numbers), png(fit_name(c, half))),
        )
    parts["tail"] = [CREDITS[c.key] + ".", ""]
    return parts


def first_links_only(text, addresses):
    """Keep each of `addresses` linked only where it first appears; later links to it become their words alone.

    The one-page procedure joins the parts that are pages of their own, and each of those links its sources, so the
    joined page linked the same address up to four times. Only an address whose first link no reader skips is
    given here: a link where the reader acts (an issue to open) and a source first linked in a branch stay linked
    wherever they are. Other links and pictures are not touched."""
    seen = set()

    def once(m):
        words, url = m.group(1), m.group(2)
        if url not in addresses:
            return m.group(0)
        if url in seen:
            return words
        seen.add(url)
        return m.group(0)

    return re.sub(r"(?<!!)\[([^\[\]]+)\]\((https?://[^()\s]+)\)", once, text)


def procedure(c):
    """Building both cables for one carrier, complete in itself: every step has its picture under it."""
    # The maker's page is first linked where the card comes out of its slot, which every reader does.
    return first_links_only("\n".join(line for part in procedure_parts(c).values() for line in part), {MAKER[c.key][1]})


# ----------------------------------------------------------------------------------------------
# The building guide as pages: an overview, then one page for each connector's cable, then the fitting
# ----------------------------------------------------------------------------------------------
# The issue of each carrier's bench run: nobody has followed the building pages on the hardware. While the docs are
# reworked, every building page says so once, at its top, by naming this issue; the run then confirms the page or
# removes it. What a page cannot say for sure is an item of that issue, not a sentence of the page.
BENCH_RUN = {"pi5": 218, "blade": 219}
ISSUES = "https://github.com/fpgas-online/fpgas.online-test-designs/issues/"


# What has been done with cables of this wiring, outside these pages: one sentence for each carrier, so a reader
# building a cable knows whether the wiring itself is proven. Each cites a record of wiring.toml's `reviewed` entries
# for that carrier, and claims no more than that entry's scope: `wires` (every wire answered) or `gpio` (the GPIO
# numbers, not which header pin each wire sits on). test_steps holds both. No site, host or date: the record has them.
PROVEN = {
    "pi5": (
        "The Acorn check has passed with cables of this wiring on a Raspberry Pi 5",
        "https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-7894104201",
        "wires",
    ),
    "blade": (
        "In a Compute Blade with a Compute Module 5, the Acorn check has read the FPGA's ID over a JTAG cable on the "
        "GPIOs this wiring uses",
        "https://github.com/fpgas-online/fpgas.online-test-designs/issues/241",
        "gpio",
    ),
}


def bench_run(c):
    """The line at the top of a building page of carrier `c`: nobody has carried the procedure out as written, and the
    issue of the bench run that will; then what has been done with cables of this wiring (PROVEN). Plain words:
    "waiting for its bench run" told a reader nothing. "As written", because cables of this wiring were made before
    these pages existed: the first sentence is about the pages, the second about the wiring."""
    issue = BENCH_RUN[c.key]
    proven, record, _scope = PROVEN[c.key]
    return (
        f"Nobody has carried out this procedure as written ([test-designs issue #{issue}]({ISSUES}{issue})). "
        f"{proven} ([record]({record}))."
    )


# connector -> (file name part, the cable's name). Part `<part>-1` prepares that cable's wires and `<part>-2` fills
# its housing: the keys of those pages in pages.PAGES. The parts list is tables.bom(), a page of its own.
GUIDE = {"P1": ("jtag", "JTAG"), "P2": ("uart", "UART")}


def guide_name(c, part):
    return f"acorn-build-{c.key}-{part}.md"


# Where the reader first picks up the card (each cable's first page): the one full note on static.
STATIC = (
    "The Acorn is a bare circuit board. Before you pick it up, touch bare metal of the host, or wear an "
    "anti-static wrist strap; hold the card by its edges."
)


def need_lists(parts, tools=()):
    """The lines under "What you need": the parts as a list, then the tools as a list. Items, not sentences. A
    list has at least two items, so a single tool is listed with the parts."""
    if len(tools) == 1:
        return ["**Parts and tools**", "", *(f"- {item}" for item in (*parts, *tools)), ""]
    lines = ["**Parts**", "", *(f"- {item}" for item in parts), ""]
    if tools:
        lines += ["**Tools**", "", *(f"- {item}" for item in tools), ""]
    return lines


def needs(c, connector):
    """What one cable's first page takes from the parts list, as lists: so the page can be started without it."""
    plan = housing(c, connector)
    data = c.headers[plan.header]
    pins = wiring.CONNECTORS[connector]["pins"]
    wired = [s for s in pins if s not in plan.cut]
    shape = f"{data.columns}×{(plan.last - plan.first + 1) // data.columns}"
    parts = [
        "the Molex Pico-EZmate cable, still whole (a plug at each end, six black wires)"
        if connector == next(iter(wiring.CONNECTORS))
        else "the other half of the Molex Pico-EZmate cable, which was cut in half in "
        f"{pages.link(c.key, next(iter(GUIDE.values()))[0] + '-1')}",
        f"the {shape} Dupont housing",
        f"{len(wired)} Dupont crimp terminals, and a few spare",
        f"{wiring.LENGTHS['tube']} mm heat-shrink tube",
    ]
    if has_resistor(c, connector):
        parts += [f"the {c.resistor_value} resistor", f"{wiring.LENGTHS['resistor_tube']} mm heat-shrink tube"]
    parts += ["the Acorn"]
    if connector == next(iter(wiring.CONNECTORS)):
        parts += [f"the {c.name}" + (f" with the {c.hat.name}" if c.hat else "")]
    tools = [
        "a multimeter with a continuity buzzer, and a fine probe tip for it or a sewing pin to hold against a probe",
        "a ruler marked in millimetres",
        "side cutters, wire strippers and the crimping tool",
        "a hot-air tool",
        *(["a soldering iron"] if has_resistor(c, connector) else []),
        "masking tape and a fine pen",
        *card_screwdrivers(c),
    ]
    return need_lists(parts, tools)


def card_screwdrivers(c):
    """The carrier's screwdriver for the screw that holds the card in its M.2 slot (wiring.toml's tools): listed on
    every page that takes that screw out or puts it back."""
    return [t["tool"] for t in wiring.TOOLS if "screwdriver" in t["tool"] and t.get("carrier") == c.key]


def standoff_drivers(c):
    """The carrier's driver for the standoff the card's screw goes into (wiring.toml's tools), where it has one: the
    fitting uses it only if the standoff is missing, so its list says so."""
    return [
        f"{t['tool']}, only if the standoff is missing"
        for t in wiring.TOOLS
        if "hex driver" in t["tool"] and t.get("carrier") == c.key
    ]


def renumbered(lines):
    """The lines of some steps, numbered from 1 again."""
    out, n = [], 0
    for line in lines:
        if re.match(r"\*\*\d+\.\*\* ", line):
            n += 1
            line = re.sub(r"^\*\*\d+\.\*\* ", f"**{n}.** ", line)
        out.append(line)
    return out


def cut_at(lines, start):
    """(the steps before the one whose words start `start`, that step and the rest numbered from 1)."""
    at = [i for i, line in enumerate(lines) if re.match(r"\*\*\d+\.\*\* " + re.escape(start), line)]
    if len(at) != 1:
        raise wiring.WiringError(f"the building guide: {len(at)} steps start {start!r}, not one")
    return lines[: at[0]], renumbered(lines[at[0] :])


def housing_check(c, connector, meter):
    """What a filled housing's Check section says: every wire beeps to its own cavity, except the wire with the series
    resistor, which is read in ohms. `meter` is the number of the meter check's first step."""
    n = resistor_wire(c, connector)
    if n is None:
        return (
            f"Each wire beeps from its contact on the plug to the terminal in its own cavity (steps {meter} and "
            f"{meter + 1}). Every other cavity stays silent for that contact."
        )
    return (
        f"Each wire except wire {n} beeps from its contact on the plug to the terminal in its own cavity (steps "
        f"{meter} and {meter + 1}). Wire {n} reads {resistor_reads(c)} in ohms, and shows over-range to "
        f"every other cavity (step {meter + 1}). Every other cavity stays silent for the other contacts."
    )


def guide(c):
    """{file name: page body} of the building guide for one carrier. Each page is complete in itself.

    overview; for each connector `<part>-1` (prepare the wires) and `<part>-2` (fill and check the housing);
    bench (the check with the power off); fit.
    """
    if list(wiring.CONNECTORS) != list(GUIDE):
        raise wiring.WiringError(f"the building guide has pages for {list(GUIDE)}, not for {list(wiring.CONNECTORS)}")
    parts = procedure_parts(c, restart=True)
    head = parts["head"]
    will_have = head[head.index("### What you will have") + 2 : head.index("### Parts and tools")]
    not_run = bench_run(c)
    order = [f"{pages.link(c.key, 'parts')}: the list to tick off before starting."]
    for connector, (part, _) in GUIDE.items():
        order += [
            f"{pages.link(c.key, f'{part}-1')}: "
            + (
                "each half of the cable checked for reach, and the cable cut in half. Then "
                if connector == next(iter(GUIDE))
                else ""
            )
            + f"the {connector} cable's wires flagged, checked with a meter, cut back and crimped.",
            f"{pages.link(c.key, f'{part}-2')}: the {connector} cable's housing filled and checked.",
        ]
    order += [
        f"{pages.link(c.key, 'bench')}: both cables checked on the host before power, the card out of its slot.",
        f"{pages.link(c.key, 'fit')}: the plugs, the card and the housings go in. Then the check is run on the host, "
        f"as in {pages.link(c.key, 'check-1')}. A failing line is followed to its wire in "
        f"{pages.link(c.key, 'check-2')}.",
    ]

    def body(need, lines, check, fails, after):
        """A how-to page: What you need, Steps, Check, If it fails, Next (a how-to's five headings)."""
        lines = [line for line in lines if not line.startswith("#### ")]
        while lines and not lines[0]:
            lines.pop(0)
        head = [tables.BANNER.strip(), "", not_run, "", parts["tail"][0], "", "## What you need", "", *need]
        tail = ["## Check", "", check, "", "## If it fails", "", fails, "", "## Next", "", after, ""]
        return "\n".join([*head, "## Steps", "", *lines, *tail])

    # The page that comes after each, in the order of work: a connector's two pages, then the next connector's,
    # then the bench check and the fitting.
    sequence = [f"{part}-{n}" for part, _ in GUIDE.values() for n in (1, 2)] + ["bench", "fit"]

    def next_page(key):
        following = sequence[sequence.index(key) + 1]
        return f"{pages.link(c.key, following)}."

    first_part = next(iter(GUIDE.values()))[0]  # the first cable's first page: the one cut, then the reach check
    first_page = parts[next(iter(GUIDE))]
    out = {
        guide_name(c, "overview"): "\n".join([
            tables.BANNER.strip(), "", not_run, "", "## What you will have", "", *will_have,
            "Nothing in this guide cuts a wire to length. "
            f"Step {numbered(first_page, REACH)} of {pages.link(c.key, first_part + '-1')} is the reach check. "
            f"Each half must reach from the card to the {c.name}'s headers. "
            "That is before the cable is cut, and before any wire is cut back or crimped.\n\n"
            f"The bought cable is then cut in half, once, in step {numbered(first_page, CUT_HALF)} of that page. "
            "That is before the meter check, which needs the cut faces.\n\n"
            "Each half is then used at the length it has. The exception is the wires that are cut back at the plug"
            + (" and the one wire that is cut to take the resistor" if c.resistors else "")
            + ".", "",
            "## The order of work", "", *(f"{i}. {line}" for i, line in enumerate(order, 1)), "",
            *parts["tail"],
        ]),
    }  # fmt: skip
    for connector, (part, _title) in GUIDE.items():
        plan = housing(c, connector)
        data = c.headers[plan.header]
        shape = f"{data.columns}×{(plan.last - plan.first + 1) // data.columns}"
        prepare, fill = cut_at(parts[connector], "Hold the empty")
        one = numbered(prepare, wire_one_check(connector), guide_name(c, f"{part}-1"))
        cut = numbered(prepare, BEFORE_CUT, guide_name(c, f"{part}-1"))
        by_ohms = resistor_wire(c, connector)  # usually silent on the buzzer: it is judged by its own reading
        out[guide_name(c, f"{part}-1")] = body(
            needs(c, connector),
            prepare,
            f"Wire 1 of the {connector} cable is the one the meter check of step {one} found. Each wire that "
            "goes in the housing carries its numbered flag and has a terminal crimped on.",
            f"The meter check of step {one} finds the numbering reversed, or finds both wires beeping: that step says "
            "what to do, and when to stop.",
            next_page(f"{part}-1"),
        )
        meter = numbered(fill, CHECK_EACH, guide_name(c, f"{part}-2"))
        out[guide_name(c, f"{part}-2")] = body(
            need_lists(
                [
                    f"the {connector} cable with its wires flagged and a terminal crimped on each "
                    f"({pages.link(c.key, f'{part}-1')})",
                    f"the empty {shape} Dupont housing",
                ],
                [
                    "a paint pen, or a dot of tape",
                    "a multimeter with a continuity buzzer, and a fine probe or a sewing pin",
                ],
            ),
            fill,
            housing_check(c, connector, meter),
            f"A contact of a wire you cut back beeps: do not fit this housing. {flag_wrong(c, connector, cut)}\n\n"
            f"A wire {f'other than wire {by_ohms} ' if by_ohms else ''}beeps in no cavity: touch its contact again, "
            "then crimp its terminal again.\n\n"
            "A terminal is in the wrong cavity: a Dupont housing holds each terminal by a small plastic tab over its "
            "latch, in the window. Lift that tab a little with a pin and pull the wire gently: the terminal comes "
            "out, and can be pushed into the right cavity.",
            next_page(f"{part}-2"),
        )
    bench, fit_ = cut_at(parts["fit"], FIT_STEPS[0])
    shell = numbered(bench, "The Acorn is not in its slot and the plugs are free.", guide_name(c, "bench"))
    out[guide_name(c, "bench")] = body(
        need_lists(
            ["both finished cables", f"the {c.name}"], ["a multimeter with a continuity buzzer", *card_screwdrivers(c)]
        ),
        bench,
        f"Contact 1 of each plug beeps to {c.reference_short} (step {shell}). "
        f"Contact 6 of each plug is silent against {c.reference_short} "
        "and every other contact. Each housing's marked corner is on the pin its step names.",
        f"Do not fit the cables. {silent_ground(c, shell)}A contact 6 that beeps anywhere means that wire is joined to "
        "something: it was not cut back, or it "
        "sits in a housing cavity. A silent contact 6 shows only that 3.3 V is not joined to ground or to another "
        f"wire. That it is the wire you cut back is checked in step {meter + 1} of the housing pages. "
        "Go back to that cable's housing and check every wire again. The pages are "
        f"{' or '.join(pages.link(c.key, f'{part}-2') for part, _ in GUIDE.values())}.",
        next_page("bench"),
    )
    out[guide_name(c, "fit")] = body(
        need_lists(
            [
                f"both cables, checked on the bench ({pages.link(c.key, 'bench')})",
                "the Acorn",
                f"the {c.name}",
                *(p["part"] for p in c.parts if p.get("fit")),
            ],
            [*card_screwdrivers(c), *standoff_drivers(c)],
        ),
        fit_,
        "Both housings sit on the pins action 5 names, each marked corner on its pin, as action 6 looks for before "
        "power.",
        "A housing is off its pins, or turned round: do not power on. Take it off and fit it again as action 5 says.",
        ("Ask the site operator, then power the Compute Blade on" if c.key == "blade" else f"Power the {c.name} on")
        + f" and run the check: {pages.link(c.key, 'check-1')}.",
    )
    return out


def step_number(c, part, start):
    """The number of the step on the guide page `part` of carrier `c` whose words start `start`."""
    return numbered(guide(c)[guide_name(c, part)].splitlines(), start, guide_name(c, part))


def numbered(lines, start, where="the building guide"):
    """The number of the one step of `lines` (a page's Markdown lines) whose words start `start`."""
    found = [m.group(1) for line in lines if (m := re.match(r"\*\*(\d+)\.\*\* " + re.escape(start), line))]
    if len(found) != 1:
        raise wiring.WiringError(f"{where}: {len(found)} steps start {start!r}, not one")
    return int(found[0])


def wire_one_check(connector):
    """The words the meter check of wire 1 starts with, on the connector's first page."""
    return f"Check which wire of the {connector} cable is wire 1"


def wire_one_step(c, connector):
    """(the number of the meter check of wire 1, the key of its page in pages.PAGES): (3, "jtag-1")."""
    part, _ = GUIDE[connector]
    return step_number(c, f"{part}-1", wire_one_check(connector)), f"{part}-1"


def assumed_check(c, connector):
    """The box's last line: where the check that settles its last item is, by step number and page."""
    n, _ = wire_one_step(c, connector)
    return WIRE_ONE_NOTE.format(n=n)


# The words the meter check of a finished cable starts with, on each connector's second page: how the probes go,
# then the check of each wire against the cavity picture, the next step.
BEFORE_CUT = "Before you cut, count along the plug"
CHECK_EACH = "Check each wire with a meter on continuity."
CHECK_CAVITY = "Then check each wire against its cavity."


# The words the bench check's steps start with: fitting the first housing, and the beeps once both are fitted.
BENCH_START = "This is a bench check; the housings come off again before the cables are fitted."
METER_PROOF = "Set the meter to continuity and touch its two probes together: it must beep."
BENCH_BEEP = "The Acorn is not in its slot and the plugs are free."


def again(connector, why, where="below"):
    """The words that say why a step shows the cavity picture of `connector` again."""
    return f"The {connector} cavity picture is shown again {where}, {why}."


def meter_check_step(c):
    """The number of the meter check's first step on the second page of every connector: one number, as other
    pages quote it. Its second step is the next one (meter_check_steps)."""
    numbers = {step_number(c, f"{part}-2", CHECK_EACH) for part, _ in GUIDE.values()}
    if len(numbers) != 1:
        raise wiring.WiringError(f"{c.key}: the meter check is step {sorted(numbers)} of the connector 2 pages")
    n = numbers.pop()
    for part, _ in GUIDE.values():
        if step_number(c, f"{part}-2", CHECK_CAVITY) != n + 1:
            raise wiring.WiringError(f"{c.key}: the meter check's second step is not step {n + 1} of {part}-2")
    return n


def fit_step(c, half):
    """The number of the fitting page's step for half 1 (the plugs into the card) or 2 (the card, then the
    housings), as other pages quote it."""
    return step_number(c, "fit", FIT_STEPS[half - 1])


def bench_step(c, start):
    """The number of the bench check's step whose words start `start` (BENCH_START, BENCH_BEEP), as other pages
    quote it."""
    return step_number(c, "bench", start)


def meter_check_steps(c):
    """The meter check of a finished cable as other pages quote it: "steps 3 and 4"."""
    n = meter_check_step(c)
    return f"steps {n} and {n + 1}"


# Where the M.2 slot is in blade.jpg, in photo pixels. A HAT's is in wiring.toml.
M2_SLOT = {"blade": (1736, 44, 1846, 322)}


def order(sh, x, y, n):
    """The number of one of the fitting step's actions, in a dark disc."""
    sh.add(f'<circle id="action-{n}" cx="{x}" cy="{y}" r="14" fill="{BODY}"/>')
    sh.text(x, y + 6.5, str(n), 19, "bold", ON_BODY, "middle", bg=BODY)


def corner(sh, rect):
    """A housing's marked corner, on the top left of where it sits."""
    x, y = rect[0], rect[1]
    edge = role("photo-edge")  # on a photo: white on both sheets
    sh.add(f'<polygon points="{x},{y} {x + 16},{y} {x},{y + 16}" fill="{RED}" stroke="{edge}" stroke-width="1.5"/>')


def fit_actions(c):
    """The six actions of fitting the cables, in order: one wording, for the procedure and the wiring page.

    The last one names each housing's marked pin and says what a turned housing does, from the wiring.
    """
    on, marked, effects, harms = [], [], {}, False
    for connector in wiring.CONNECTORS:
        plan = housing(c, connector)
        data = c.headers[plan.header]
        whole = (plan.first, plan.last) == (1, data.count)
        where = data.name if whole else f"{data.name} pins {plan.first} to {plan.last}"
        on.append(f"the {connector} housing on the {where}, marked corner on pin {plan.first}")
        marked.append((connector, f"pin {plan.first} of the {data.name}"))
        effects[connector] = turned_effect(c, plan)
        harms = harms or turned_harms(c, plan)
    (c1, at1), (c2, at2) = marked
    if any(turned_rails(c, housing(c, k)) for k in effects) or len(set(effects.values())) > 1:
        turned = " and ".join(f"the {k} housing {effect}" for k, effect in effects.items())
    else:
        turned = f"either housing {next(iter(effects.values()))}"
    return [
        c.power_off,
        "If the housings are on the headers (after the bench check), take them off. They come off because the plugs "
        "go into the card in your hand, before the card goes in the slot.",
        "Press the P1 plug into socket P1 and the P2 plug into socket P2 on the underside of the Acorn. Each goes the "
        "way round it was when the wire 1 check passed. Press each until fully seated.",
        "Put the Acorn in the M.2 slot"
        + (
            f". Fit its screw, in the standoff marked {c.hat.largest_card} at the far end of the {c.hat.name}. "
            "The screw is the SSD mounting screw the HAT ships with."
            if c.hat
            else " and fit its screw. If the threaded insert for the card's size has no M2x2.5 standoff in it, screw "
            "the standoff in with a 5 mm hex driver. Put the M2 nylon washer on the M2x2.5 screw, insert the card at "
            "a 30° angle and press down. Then secure the screw to the standoff with a PH1 driver."
        ),
        (f"{hat_header(c)} " if hat_header(c) else "") + f"Fit {on[0]}. Fit {on[1]}.",
        f"Before powering on, look at both housings again, as on the bench check. The {c1} housing's marked corner "
        f"is on {at1}, and the {c2} housing's on {at2}. Turned round, {turned}."
        + (f" {HARM}" if harms else "")
        + " Fitted, the housings get only this look; the meter check was the bench check's.",
    ]


# The fitting picture is drawn in two halves, at the seam after action 3: the plugs into the card's sockets (actions
# 1 to 3), then the card into its slot and the housings onto their headers (actions 4 to 6). Each half is printed
# with its own three actions, so that a half and its words fit on one printed sheet.
FIT_HALVES = ((1, 2, 3), (4, 5, 6))
FIT_SECOND = "Then the card and the housings:"
# Said with the first fitting step, on the page: its action 1 powers the host off, and the card is picked up after.
FIT_STATIC = "After action 1, touch bare metal of the host before you pick up the card, and hold it by its edges."
# The two halves as two steps of the fitting page, one picture each; their actions keep the numbers 1 to 6 the
# pictures print.
FIT_STEPS = (
    "Fit the plugs into the card. The sockets are on the underside of the card and may not be reachable once it is "
    "in the slot. So the plugs go in first, in this order.",
    "Fit the card, then the housings, in this order.",
)


def fit_alt(c, numbers):
    return f"Fitting on a {c.name}, actions {numbers[0]} to {numbers[-1]}"


def fit_name(c, half):
    return f"acorn-cable-{c.key}-fit-{half}.svg"


def fit_names(c):
    return [fit_name(c, half) for half in (1, 2)]


def fit_block(c):
    """The fitting actions as two numbered lists, each followed by its half of the picture: Markdown."""
    actions = fit_actions(c)
    out = []
    for half, numbers in enumerate(FIT_HALVES, 1):
        if half == 2:
            out.append(FIT_SECOND)
        out.append("\n".join(f"{n}. {actions[n - 1]}" for n in numbers))
        out.append(markdown_image(fit_alt(c, numbers), png(fit_name(c, half))))
    return "\n\n".join(out) + "\n"


def fit(c, half):
    """One half of fitting both cables: (1) the plugs into the card's sockets; (2) the card into its slot and the
    housings onto their headers."""
    return fit_sheet(c, half).svg()


def fit_sheet(c, half):
    """fit()'s drawing, as the Sheet, for the tests to read its labels."""
    actions = fit_actions(c)
    if len(actions) != 6:
        raise wiring.WiringError(f"fit {c.key}: the picture draws six actions, the list has {len(actions)}")
    sh = Sheet(W, 100)
    if half == 1:
        pins = wiring.CONNECTORS["P1"]["pins"]
        title(
            sh,
            f"{c.name}: the plugs into the card",
            "first: the sockets may not be reachable once the card is in",
        )
        y = 98
        for n in FIT_HALVES[0]:
            order(sh, 44, y - 6, n)
            y = para(sh, 68, y, actions[n - 1], W - 78, "bold") + 6
        sockets, (px, py, pw, ph) = acorn_photo_down(sh, 30, y + 54, 470, T, crop=(0, 60, 160, 590))
        plug_y = py + ph + 26
        for connector, rect in sockets.items():
            centre = (rect[0] + rect[2]) / 2
            out, body = plug(sh, centre - 2.5 * 28, plug_y, pins, pitch=28, size=25)
            wedge(sh, rect, (rect[0], body[1], rect[2], body[3]), down=True)
            for x, y0 in out.values():
                sh.add(f'<line x1="{x}" y1="{y0}" x2="{x}" y2="{y0 + 18}" stroke="{BLACK_WIRE}" stroke-width="4"/>')
            sh.text(centre, body[3] + 40, f"{connector} plug", T, "bold", INK, "middle")
        tx = px + pw + 16
        same = "Wire 1 at the pin 1 end of each socket: the same way round as when the wire 1 check passed."
        ty = para(sh, tx, py + 20, same, W - 10 - tx)
        ty = para(sh, tx, ty + 4, "The plugs are sketched.", W - 10 - tx, fill=MUTED)
        para(sh, tx, ty + 2, PHOTO_CABLE, W - 10 - tx, fill=MUTED)
        y = plug_y + 58 + 74
    else:
        title(sh, f"{c.name}: the card, then the housings", "after the plugs are in their sockets")
        y = 98
        order(sh, 44, y - 6, 4)
        # No arrow from action 4: the card is in the first half, not this one, so an arrow here has nothing to
        # point from or at.
        y = para(sh, 68, y, actions[3], W - 78, "bold")
        y = FIT_HOSTS[c.key](sh, c, y + 14)
        order(sh, 44, y + 16, 5)
        y = para(sh, 68, y + 22, actions[4], W - 78, "bold")
        order(sh, 44, y + 10, 6)
        y = para(sh, 68, y + 16, actions[5], W - 78, "bold")
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"fit {c.key} {half}")
    return sh


# The least space between two labels side by side, so that their boxes do not touch.
LABEL_GAP = 12


def fit_host_blade(sh, c, y, reach=False):
    """The blade with its M.2 slot boxed, and the close-up with both headers boxed and each marked corner (for the
    reach check: each box is where a half ends, with no corner)."""
    w = 430
    hl, (ix, iy, iw, ih) = blade_photos(sh, 30, y + 26, w, (520, y, 240), title=0, beside=True)
    k = w / 3120
    x0, y0, x1, y1 = M2_SLOT["blade"]
    slot = (30 + x0 * k, y + 26 + y0 * k, 30 + x1 * k, y + 26 + y1 * k)
    highlight(sh, slot)
    sh.tag((slot[0] + slot[2]) / 2, y + 8, "M.2 slot", BOX, size=T, h=24, anchor="middle", fg=INK, stroke=INK, pad=6)
    # Under the close-up, each housing's label below its header's box. The two headers are close together, so the
    # labels are spread apart from their boxes' centres until LABEL_GAP lies between them, and kept in the close-up.
    labels = []
    for connector in wiring.CONNECTORS:
        rect = hl[housing(c, connector).header]
        if not reach:
            corner(sh, rect)
        # The bare name is the Acorn's socket; the box on the host is where that cable's housing goes.
        text = f"{connector} end" if reach else f"{connector} housing"
        labels.append([(rect[0] + rect[2]) / 2, sh.width(text, T, "bold") + 2 * 6, text])
    labels.sort()
    (c0, w0, _), (c1, w1, _) = labels
    spread = max(0.0, (w0 + w1) / 2 + LABEL_GAP - (c1 - c0)) / 2
    c0, c1 = c0 - spread, c1 + spread
    shift = max(0.0, ix - (c0 - w0 / 2)) or -max(0.0, c1 + w1 / 2 - (ix + iw))
    labels[0][0], labels[1][0] = c0 + shift, c1 + shift
    if labels[0][0] - w0 / 2 < ix - 0.5 or labels[1][0] + w1 / 2 > ix + iw + 0.5:
        raise wiring.WiringError(f"fit {c.key}: the housing labels do not fit under the close-up, {LABEL_GAP} apart")
    for centre, _w, text in labels:
        sh.tag(centre, iy + ih + 16, text, BOX, size=T, h=24, anchor="middle", fg=INK, stroke=INK, pad=6)
    ty = para(sh, 30, y + 26 + w * 521 / 3120 + 34, f"{c.name}, from above.", 330, "bold")
    ty = para(sh, 30, ty, REACH_NOTE if reach else MARKED_NOTE, 330)
    return max(ty - LINE, iy + ih + 30)


def fit_host_pi5(sh, c, y, reach=False):
    """The HAT with its M.2 slot boxed and the rows of both housings boxed, each with its marked corner (for the
    reach check: where a half ends, with no corner)."""
    w, hat = 250, c.hat
    (px, py, _pw, ph), k = sh.photo(hat.photo, 30, y, w)
    x0, y0, x1, y1 = hat.m2_slot
    slot = (px + x0 * k, py + y0 * k, px + x1 * k, py + y1 * k)
    highlight(sh, slot)
    if not reach:  # the reach check is about the housings, not the card's screw
        # The standoff action 4 fits the card's screw in, boxed a little outside the disc so that its edge shows.
        x0, y0, x1, y1 = hat.card_standoff
        sh.add(f'<g id="standoff-{hat.largest_card}">')
        highlight(sh, (px + x0 * k - 3, py + y0 * k - 3, px + x1 * k + 3, py + y1 * k + 3))
        sh.add("</g>")
    tx = px + w + 70
    ty = para(sh, tx, py + 16, f"Pi 5 with the {hat.name}, from above.", W - 10 - tx, "bold")
    sh.text(tx, ty, "M.2 slot: the yellow box at the top left", T)
    left, right = hat.columns
    half = hat.pitch * k / 2
    for connector in wiring.CONNECTORS:
        plan = housing(c, connector)
        rows = c.headers[plan.header].grid(1, c.headers[plan.header].count)
        r0, r1 = (next(r for r, row in enumerate(rows) if n in row) for n in (plan.first, plan.last))
        top, bottom = (py + (hat.row + hat.pitch * r) * k for r in (r0, r1))
        frame = (px + left * k - half, top - half, px + right * k + half, bottom + half)
        highlight(sh, frame)
        if not reach:
            corner(sh, frame)
        sh.tag(frame[2] + 8, (frame[1] + frame[3]) / 2, connector, BOX, size=T, h=22, fg=INK, stroke=INK, pad=5)
        what = "half ends" if reach else "housing"
        sh.text(tx, (frame[1] + frame[3]) / 2 + 6, f"{connector} {what}: pins {plan.first} to {plan.last}", T)
    if not reach:
        sh.text(tx, py + ph - 70 - 2 * LINE, f"{hat.largest_card} standoff: the yellow box at the bottom", T)
    note = REACH_NOTE if reach else "The red corner of each box is the housing's marked corner."
    ty = para(sh, tx, py + ph - 70, note, W - 10 - tx)
    ty = para(sh, tx, ty + 2, "The photo shows the HAT without its stacking header.", W - 10 - tx, fill=MUTED)
    return max(py + ph + 8, ty)


FIT_HOSTS = {"blade": fit_host_blade, "pi5": fit_host_pi5}
MARKED_NOTE = "The red corner of each box is the housing's marked corner, on the pin printed 1."
REACH_NOTE = (
    "Each run must reach from the card, once it sits in the M.2 slot, to its box. The card and its sockets are "
    "not drawn here."
)


def reach_name(c):
    return f"acorn-cable-{c.key}-reach.svg"


def reach_sheet(c):
    """The reach check, as its Sheet: the host from above, the M.2 slot where the card sits, and where each half has
    to end."""
    sh = Sheet(W, 100)
    title(sh, f"{c.name}: where each half must reach", "from where the card will sit to the header")
    y = FIT_HOSTS[c.key](sh, c, 98, reach=True)
    sh.h = math.ceil(y + 14)
    sh.check(f"reach {c.key}")
    return sh


def reach(c):
    return reach_sheet(c).svg()


# A USB socket's metal shell in each host's photo, in photo pixels, where the photo shows one: blade.jpg.
USB_SHELL = {"blade": (1548, 164, 1708, 250)}
# Where a probe touches that shell: its rim, not the mouth, where the socket's contacts are.
USB_RIM = {"blade": (1627, 239)}


def meter(sh, mx, my):
    """The meter, sketched: 130 wide, 150 high."""
    sh.rect(mx, my, 130, 150, fill=role("meter"), stroke=INK, sw=3, rx=12)
    sh.rect(mx + 14, my + 14, 102, 44, fill=role("meter-display"), stroke=INK, sw=1.5, rx=4)
    sh.text(mx + 65, my + 43, "beep", T, "bold", role("on-meter"), "middle")
    sh.add(f'<circle cx="{mx + 65}" cy="{my + 102}" r="26" fill="{role("knob")}"/>')
    sh.add(f'<path d="M{mx + 65},{my + 102} l0,-22" stroke="{ON_BODY}" stroke-width="4"/>')


def shell_check_name(c):
    return f"acorn-cable-{c.key}-shell-check.svg"


# The Extension Port's pins in blade-port.jpg, in photo pixels: the two columns, and the rows from pin 1 down.
EXT_PINS = {"columns": (1320, 1388), "rows": (172, 240, 308, 378, 447)}


def shell_control_name(c):
    return f"acorn-cable-{c.key}-shell-control.svg"


def shell_control_picture(c):
    """The step before the housings go on: one probe on the USB socket's shell, one on the header's ground pin."""
    key, pin = c.shell_control
    if key != "ext" or c.key not in USB_SHELL:
        raise wiring.WiringError(f"{c.key}: no photo of header {key} and a USB shell to draw the control on")
    sh = Sheet(W, 100)
    title(sh, f"{c.name}: is the USB socket's shell ground?", "before any housing is on a header")
    y = para(sh, 30, 98, power_off_if_on(c), W - 40, "bold") + 2
    (px, py, _pw, ph), k = sh.photo("blade.jpg", 30, y + 34, W - 40)
    x0, y0, x1, y1 = USB_SHELL[c.key]
    shell = (px + x0 * k, py + y0 * k, px + x1 * k, py + y1 * k)
    highlight(sh, shell)
    target = (px + USB_RIM[c.key][0] * k, py + USB_RIM[c.key][1] * k)
    sh.tag(target[0], y + 14, "this USB socket's metal shell: touch its rim", BOX, size=T, h=24,
           anchor="middle", fg=INK, stroke=INK, pad=6)  # fmt: skip
    board = tuple(p + v * k for p, v in zip((px, py, px, py), BLADE_BOARD["ext"], strict=True))
    highlight(sh, board)
    crop = (1215, 100, 1480, 500)  # the Extension Port and the numbers printed beside it, nothing of the UART
    (ix, iy, iw, ih), ki = sh.photo("blade-port.jpg", 440, py + ph + 40, 190, crop=crop)
    wedge(sh, board, (ix, iy, ix + iw, iy + ih), down=True)
    data = c.headers[key]
    row, column = next((r, pins.index(pin)) for r, pins in enumerate(data.grid(1, data.count)) if pin in pins)
    at = (
        ix + (EXT_PINS["columns"][column] - crop[0]) * ki,
        iy + (EXT_PINS["rows"][row] - crop[1]) * ki,
    )
    half = 34 * ki
    highlight(sh, (at[0] - half, at[1] - half, at[0] + half, at[1] + half))
    sh.text(30, iy + 20, data.name, T, "bold")
    para(sh, 30, iy + 44, f"The pin printed {pin} is {data.pins[pin]['name']}.", 180)
    mx, my = 240, iy + 50
    meter(sh, mx, my)
    sh.add(
        f'<path d="M{mx + 65},{my} C{mx + 65},{my - 60} {target[0] - 60},{target[1] + 70} {target[0]},{target[1]}" '
        f'fill="none" stroke="{BLACK_WIRE}" stroke-width="4"/>'
    )
    sh.add(
        f'<path d="M{mx + 130},{my + 110} C{mx + 170},{my + 120} {at[0] - 90},{at[1] + 66} {at[0]},{at[1]}" '
        f'fill="none" stroke="{RED}" stroke-width="4"/>'
    )
    for (x, y), colour in ((target, BLACK_WIRE), (at, RED)):
        sh.add(f'<circle cx="{x}" cy="{y}" r="5" fill="{colour}"/>')
    y = max(iy + ih, my + 150) + 34
    y = para(sh, 30, y, f"The shell to the pin printed {pin}: the meter must beep.", W - 40, "bold")
    y = para(sh, 30, y + 4, "The meter is sketched.", W - 40, fill=MUTED)
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"shell control {c.key}")
    return sh.svg()


def shell_check(c):
    """The bench check: contact 1 of a plug to the host's metal, with the housings on their headers."""
    pins = wiring.CONNECTORS["P1"]["pins"]
    sh = Sheet(W, 100)
    title(sh, f"Bench check on a {c.name}, before power", "housings on their headers, plugs free, card out of its slot")
    y = para(sh, 30, 98, power_off_if_on(c), W - 40, "bold") + 2
    if c.key in USB_SHELL:
        (px, py, _pw, ph), k = sh.photo("blade.jpg", 30, y + 34, W - 40)
        x0, y0, x1, y1 = USB_SHELL[c.key]
        shell = (px + x0 * k, py + y0 * k, px + x1 * k, py + y1 * k)
        highlight(sh, shell)
        sh.tag((shell[0] + shell[2]) / 2, y + 14, "a USB socket's metal shell: touch its rim", BOX, size=T, h=24,
               anchor="middle", fg=INK, stroke=INK, pad=6)  # fmt: skip
        target = (px + USB_RIM[c.key][0] * k, py + USB_RIM[c.key][1] * k)
        y = py + ph + 40
    else:
        ty = para(sh, 30, y + 6, f"Touch {c.reference}.", W - 40, "bold")
        ty = para(
            sh,
            30,
            ty,
            "The pin comes up through the HAT, in the yellow box. The photo shows the HAT without its stacking header.",
            W - 40,
        )
        header_key, pin = c.free_ground()
        rows = c.headers[header_key].grid(1, c.headers[header_key].count)
        r = next(i for i, row in enumerate(rows) if pin in row)
        hat = c.hat
        (px, py, pw, ph), k = sh.photo(hat.photo, 30, ty + 6, 250)
        cx, cy = px + hat.columns[rows[r].index(pin)] * k, py + (hat.row + hat.pitch * r) * k
        half = hat.pitch * k / 2
        highlight(sh, (cx - half, cy - half, cx + half, cy + half))
        _, b = sh.tag(px + pw + 20, cy, f"header pin {pin} (GND)", BOX, size=T, h=24, fg=INK, stroke=INK, pad=6)
        target = (b, cy)
        y = py + ph + 30
    out, body = plug(sh, 90, y, pins)
    sh.text(body[0], body[1] - 12, "one probe on contact 1 (GND) of a plug", T)
    mx, my = 600, y - 6
    meter(sh, mx, my)
    p1 = (out[pins[0]][0] - 12, y + 24)
    sh.add(
        f'<path d="M{mx},{my + 110} C{mx - 120},{my + 190} {p1[0] - 90},{p1[1] + 120} {p1[0] - 40},{p1[1]} '
        f'L{p1[0]},{p1[1]}" '
        f'fill="none" stroke="{RED}" stroke-width="4"/>'
    )
    sh.add(
        f'<path d="M{mx + 65},{my} C{mx + 65},{my - 50} {target[0] + 60},{target[1] + 50} {target[0]},{target[1]}" '
        f'fill="none" stroke="{BLACK_WIRE}" stroke-width="4"/>'
    )
    sh.add(f'<circle cx="{p1[0]}" cy="{p1[1]}" r="5" fill="{RED}"/>')
    sh.add(f'<circle cx="{target[0]}" cy="{target[1]}" r="5" fill="{BLACK_WIRE}"/>')
    y = my + 150 + 60
    y = para(sh, 30, y, f"Contact 1 of each plug to {c.reference_short}: the meter must beep.", W - 40, "bold")
    silent = f"Contact 6 of each plug (VCC, cut back): silent to {c.reference_short} and to every other contact."
    y = para(sh, 30, y + 4, silent, W - 40, "bold")
    y = para(sh, 30, y + 4, "The plug and the meter are sketched.", W - 40, fill=MUTED)
    sh.h = math.ceil(y - LINE + 14)
    sh.check(f"shell check {c.key}")
    return sh.svg()


def png(name):
    return name.replace(".svg", ".png")


def markdown_image(alt, name):
    """A picture on a page: its light PNG in the light theme and its dark PNG in the dark one.

    only-light and only-dark are the docs theme's (Furo's) classes for that, set with MyST's inline attributes;
    printing keeps the light one only. The two are one paragraph, so the picture stays one block either way."""
    return f"![{alt}]({name}){{.only-light}}\n![{alt}]({palette.dark_name(name)}){{.only-dark}}"


def build_names():
    """The file names of every picture build() draws."""
    names = []
    for key, connector in CABLES:
        c = wiring.CARRIERS[key]
        names += [file_name(c, connector), prepare_name(c, connector)]
        if has_resistor(c, connector):
            names += [resistor_name(c, connector), check_name(c, connector)]
    names += [f(connector) for connector in wiring.CONNECTORS for f in (flag_name, ground_check_name)]
    return [
        *names,
        *SHARED,
        *(n for c in wiring.CARRIERS.values() for n in (*fit_names(c), shell_check_name(c), reach_name(c))),
        *(shell_control_name(c) for c in wiring.CARRIERS.values() if c.shell_control),
    ]


def build():
    """{file name: contents} for every step picture and procedure."""
    out = {}
    for key, connector in CABLES:
        c = wiring.CARRIERS[key]
        svg, (cross, _shared, tight) = cable(c, connector)
        out[file_name(c, connector)] = svg
        print(f"{file_name(c, connector)}: {len(svg) // 1024} KiB, {cross} crossings, {tight} tight spots")
        out[prepare_name(c, connector)] = prepare(c, connector)
        if has_resistor(c, connector):
            out[resistor_name(c, connector)] = resistor_picture(c, connector)
            out[check_name(c, connector)] = check_picture((resistor_wire(c, connector), c.resistor_value))
    for connector in wiring.CONNECTORS:
        out[flag_name(connector)] = flag(connector)
        out[ground_check_name(connector)] = ground_check(connector)
    for name, draw in SHARED.items():
        out[name] = draw()
    for key, c in wiring.CARRIERS.items():
        for half in (1, 2):
            out[fit_name(c, half)] = fit(c, half)
        out[shell_check_name(c)] = shell_check(c)
        if c.shell_control:
            out[shell_control_name(c)] = shell_control_picture(c)
        out[reach_name(c)] = reach(c)
        out[f"acorn-fit-{key}.md"] = tables.BANNER + fit_block(c)
        out[f"acorn-cables-{key}.md"] = procedure(c)
        out.update(guide(c))
    return out
