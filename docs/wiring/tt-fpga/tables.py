# SPDX-License-Identifier: Apache-2.0
"""The Tiny Tapeout FPGA pin tables, as Markdown, from wiring.toml. gen.py writes them into generated/.

tt-fpga-cables.md         which demo board header goes to which Pmod HAT port, with the picture
tt-fpga-pins-ui-uo.md     ui_in and uo_out, wire by wire
tt-fpga-pins-uio-uart.md  uio, wire by wire, and the serial port
tt-fpga-pins-other.md     the pins that load the FPGA, the seven-segment display, the clock, the reset, the LED
tt-fpga-sources.md        where each statement of fact comes from, or that nobody has checked it

Each file is complete in itself, for a reader at a bench with paper only: it starts with the generator's
banner, says who it is for, and repeats the picture and the sentences needed to find the header it is
about, rather than pointing at another page. Its headings start at level 3, so a page includes it under
one of its own sections. No table is wider than six columns of short values. A page built from one file
stays inside five printed A4 sheets (test_tables.py holds each to a size).

Every wire's row comes from wiring.WIRING, so no number is written twice.
"""

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))  # docs, for diagrams

import picture
import wiring
from diagrams import generated
from diagrams.generated import banner, table

BANNER = banner("tt-fpga")
W = wiring.WIRING

LEAD = (
    "For the person at the bench with a Tiny Tapeout demo board that has the FPGA breakout in its chip "
    f"socket, joined to a {W.board['host']}."
)
# The standing rule, printed wherever a page mentions loading the FPGA: first the rule, as a rule, then
# the fact this repository can stand behind (tests/test_tt_host_scripts.py holds what its scripts send).
STREAMING = (
    "**The rule here: an FPGA on a demo board is loaded by streaming only**, and no code of ours may write, "
    "replace or delete a file on a demo board. The loader (`openFPGALoader -b tt_fpga`, our build) and the tests in "
    "fpgas.online-test-designs do not: the demo board's microcontroller reads the bitstream from the Raspberry Pi "
    "over the USB-C cable and passes it straight to the FPGA."
)


NUMBER = {1: "one", 2: "two", 3: "three", 4: "four"}
SOURCES_PAGE = "tt-fpga-sources.md"
CABLES_PAGE = "tt-fpga-cables.md"


def code(s):
    return f"`{s}`"


GITHUB = "https://github.com/fpgas-online/fpgas.online-test-designs/blob/main/"
REPO_PATH = re.compile(r"`((?:docs|designs)/[^`\s]+)`")


def linked_paths(text):
    """`docs/...` and `designs/...` paths in backticks, as links to the file on GitHub: the docs site cannot
    reach this repository's files any other way."""
    return REPO_PATH.sub(lambda m: f"[`{m.group(1)}`]({GITHUB}{m.group(1)})", text)


def spoken(items):
    """['a', 'b', 'c'] -> 'a, b and c'."""
    items = [str(i) for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def header_name(key):
    return W.headers[key]["name"]


def group_on(key):
    return next(g for g, v in W.groups.items() if v["header"] == key)


def image(name, alt):
    """A picture of picture.PICTURES: its PNG, light and dark (each shown in its own theme), each linking to its
    SVG; all four are beside this file."""
    if name not in picture.PICTURES:
        raise KeyError(f"{name} is not a picture that picture.py draws")
    warning = " ".join(picture.pin_1_warning(W))
    shown = generated.picture(alt, f"{name}.png", link=f"{name}.svg")
    return f"{shown}\n\n**Pin 1 on the picture.** {warning}\n"


def says(*keys):
    """The makers' facts `keys` of wiring.toml, as sentences."""
    return " ".join(f"{W.facts[k]['says']}." for k in keys)


def finding(keys=None):
    """The two sentences a reader needs to find the headers `keys` (all of them by default) and their ports."""
    keys = list(W.headers) if keys is None else keys
    joins = spoken(f"{header_name(k)} to {W.cables[k]}" for k in keys)
    which = "each header to its port" if len(keys) > 1 else "the header to its port"
    return (
        f"**Finding the headers.** {says('printed', 'edge')} A ribbon cable, its 3.3 V pins expected not to be "
        f"connected, joins {which} on the "
        f"{W.board['hat']}, pin 1 to pin 1: {joins}. A USB-C cable joins the demo board to a USB port of the "
        "Raspberry Pi.\n"
    )


# On a pin table's page, in place of the makers' list: its reader is looking up a GPIO, not plugging a cable.
SEE_CABLES = (
    "How the sockets and cables are made, and what is not yet known about the cables: see "
    f"[the cables page]({CABLES_PAGE}).\n"
)
MAKERS_LISTS = {"demo": "The demo board's sockets", "hat": "The Pmod HAT's ports", "cables": "The cables"}


def makers():
    """What the makers' documents, Tim and the cameras say, as three short lists, one fact to a bullet: on the
    cables page only."""
    out = [
        "**Not checked by us on a board:** from the makers' documents, from Tim Ansell's answer of 7 October "
        "2026, and from the boards' cameras."
    ]
    for group, lead in MAKERS_LISTS.items():
        facts = [f for f in W.facts.values() if f["group"] == group]
        out.append(f"**{lead}**\n\n" + "\n".join(f"- {f['says']}." for f in facts))
    out.append(
        f"On a Pmod connector pins 1 to 6 are one row and pins 7 to 12 the other; pins "
        f"{spoken(W.pmod['ground_pins'])} are ground and pins {spoken(W.pmod['power_pins'])} are "
        f"{W.pmod['power']}. Where each of these statements comes from: [Sources]({SOURCES_PAGE})."
    )
    return "\n\n".join(out) + "\n"


READING = (
    f"**Reading the table.** *iCE40 pin* is the pin number of the FPGA itself (a {W.board['fpga']}). *Signal* "
    "is the Tiny Tapeout name a design uses. *Demo board* and *Pmod HAT* give the connector and its pin; a "
    "cable joins pins of the same number. *Pi GPIO* is the Raspberry Pi's GPIO number (the BCM number), not a "
    "position on its 40-pin header.\n"
)


def gpio_cell(wire):
    return f"GPIO{wire.gpio}" + (" (shared)" if W.shares(wire) else "")


def checked_cell(wire):
    return "measured" if W.measured(wire) else "from the design"


def chain(wire):
    """A wire's way from the FPGA to the Raspberry Pi, as the cells every wire table has."""
    return [
        wire.fpga_pin,
        code(wire.signal),
        f"{header_name(wire.header)} pin {wire.pin}",
        f"{wire.port} pin {wire.pin}",
        gpio_cell(wire),
    ]


CHAIN = ["iCE40 pin", "Signal", "Demo board", "Pmod HAT", "Pi GPIO"]


def checked(wires):
    """What 'measured' and 'from the design' mean for these wires, in one short line: the days of the
    measurement here, and where and how once, on the sources page."""
    out = []
    for m in dict.fromkeys(W.measured(w) for w in wires):
        if m is not None:
            out.append(
                f"*measured*: read on boards on {spoken(m.dates)}; for where and how, see [Sources]({SOURCES_PAGE})."
            )
    if any(W.measured(w) is None for w in wires):
        out.append(f"*from the design*: not read on a board; {W.unmeasured['why']}.")
    return "**Checked.** " + " ".join(out) + "\n"


def shared(wires):
    """The paragraph on the GPIOs that two wires end on, if any of `wires` is such a wire; else ''."""
    pairs = {}
    for wire in wires:
        for other in W.shares(wire):
            pairs.setdefault(wire.gpio, sorted([wire, other], key=W.wires.index))
    if not pairs:
        return ""
    joined = "; ".join(
        f"GPIO{gpio} is {a.port} pin {a.pin} and {b.port} pin {b.pin} ({code(a.signal)} and {code(b.signal)})"
        for gpio, (a, b) in pairs.items()
    )
    both = sorted({w.group for pair in pairs.values() for w in pair if W.groups[w.group]["drive"] == "both"})
    fight = ""
    if both:
        fight = (
            f" A design that drives one of these {spoken(code(g) for g in both)} signals drives the signal it "
            "shares with too, and the Raspberry Pi must then leave that GPIO as an input."
        )
    return (
        f"**Shared GPIOs.** The {W.board['hat']} joins some pins of two ports to one Raspberry Pi GPIO, so the "
        f"two signals on them are one wire at the Raspberry Pi: {joined}. Whatever the Raspberry Pi puts on such "
        "a GPIO reaches both signals."
        f"{fight}\n"
    )


def group_section(group):
    g = W.groups[group]
    wires = W.of_group(group)
    drive = {
        "pi": "The Raspberry Pi drives these; the FPGA reads them.",
        "fpga": "The FPGA drives these; the Raspberry Pi reads them.",
        "both": "Either end may drive each of these: the design decides, signal by signal.",
    }[g["drive"]]
    extra = ""
    if W.display["group"] == group:
        extra = " The same eight signals light the demo board's seven-segment display."
    head = [*CHAIN, "Checked"]
    parts = [
        f"### {code(group)}: {g['what']}",
        f"{drive}{extra} They are on the demo board's {W.header_of(group)['name']} header, cabled to Pmod HAT "
        f"port {wires[0].port}.{' ' + g['note'] if g.get('note') else ''}",
        table(head, [[*chain(w), checked_cell(w)] for w in wires]),
        checked(wires),
    ]
    if shared(wires):
        parts.append(shared(wires))
    return "\n\n".join(p.strip("\n") for p in parts) + "\n"


def cables():
    rows = []
    for key, h in W.headers.items():
        group = group_on(key)
        wires = W.of_group(group)
        states = sorted({checked_cell(w) for w in wires}, reverse=True)
        how = states[0] if len(states) == 1 else "measured, except the wires on shared GPIOs"
        rows.append([h["name"], f"{code(group + '[0]')} to {code(group + '[7]')}", W.cables[key],
                     wiring.DRIVES[W.groups[group]["drive"]], how])  # fmt: skip
    parts = [
        f"{LEAD} This part shows which cable goes where.",
        image("tt-fpga-pmod-cables", "Which Pmod header of the demo board goes to which port of the Pmod HAT"),
        finding(),
        makers(),
        table(["Demo board header", "Signals", "Pmod HAT port", "Driven by", "Checked"], rows),
        checked(W.wires),
        shared(W.wires),
        "The USB-C cable carries the demo board's serial link to the Raspberry Pi: it is how the FPGA is loaded "
        f"and how a design's serial port is reached. {STREAMING}",
    ]
    return "\n\n".join(p.strip("\n") for p in parts) + "\n"


def ui_uo():
    keys = [W.groups[g]["header"] for g in ("ui_in", "uo_out")]
    parts = [
        f"{LEAD} This part covers {W.groups['ui_in']['what']} ({code('ui_in')}) and "
        f"{W.groups['uo_out']['what']} ({code('uo_out')}), wire by wire.",
        image("tt-fpga-pmod-cables-ui-uo", "The INPUT header goes to port JA and the OUTPUT header to port JC"),
        finding(keys),
        SEE_CABLES,
        READING,
        group_section("ui_in"),
        group_section("uo_out"),
    ]
    return "\n\n".join(p.strip("\n") for p in parts) + "\n"


def uart_section(shared_said=False):
    u = W.uart
    rx, tx = (W.wire(u[end]["group"], u[end]["bit"]) for end in ("rx", "tx"))
    rows = [[*chain(rx)[:2], u["rx"]["what"], *chain(rx)[2:]], [*chain(tx)[:2], u["tx"]["what"], *chain(tx)[2:]]]
    mcu = W.board["mcu"]
    parts = [
        "### The serial port (UART)",
        f"A design's serial port uses two of the signals of the other two headers, by Tiny Tapeout's "
        f"convention: {code(rx.signal)} carries data into the design and {code(tx.signal)} carries data out of "
        f"it. Our test design runs it at {u['baud']} baud.",
        table([*CHAIN[:2], "Use", *CHAIN[2:]], rows),
        f"On its way to the Raspberry Pi's GPIO, {code(rx.signal)} is {checked_cell(rx)} and {code(tx.signal)} is "
        f"{checked_cell(tx)}.",
        checked([rx, tx]),
        f"The demo board's microcontroller (an {mcu} on a version 3 demo board) is on the same two signals: its "
        f"GPIO{rx.mcu_gpio} sends to {code(rx.signal)} and its GPIO{tx.mcu_gpio} receives from "
        f"{code(tx.signal)}. Our {code('uart')} test talks to the design through the microcontroller and the "
        f"USB-C cable, not through the Pmod HAT. That test passed on {u['checked']['date']}; for where, see "
        f"[Sources]({SOURCES_PAGE}). Nobody has used these two signals as a serial "
        f"port from the Raspberry Pi's own GPIOs, which would mean sending on GPIO{rx.gpio} and receiving on "
        f"GPIO{tx.gpio}.",
    ]
    if shared([rx, tx]) and not shared_said:  # the page may have said it already, above
        parts.append(shared([rx, tx]))
    return "\n\n".join(p.strip("\n") for p in parts) + "\n"


def uio_uart():
    parts = [
        f"{LEAD} This part covers the {code('uio')} signals, wire by wire, and the serial port.",
        image("tt-fpga-pmod-cables", "Which Pmod header of the demo board goes to which port of the Pmod HAT"),
        finding(),
        SEE_CABLES,
        READING,
        group_section("uio"),
        uart_section(shared_said=True),
    ]
    return "\n\n".join(p.strip("\n") for p in parts) + "\n"
