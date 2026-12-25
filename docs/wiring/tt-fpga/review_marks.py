# SPDX-License-Identifier: Apache-2.0
"""The review line of each generated Tiny Tapeout FPGA fragment (docs/diagrams/review.py), from wiring.toml.

A pin table is dated only when a measurement covers every wire it prints and it prints nothing else nobody has
verified on a board; the date is the oldest last day of those measurements. Any other fragment says why it has no
date. A fragment this file does not know stops the build, so a new page is classified before it is published.
"""

import tables
import wiring
from diagrams import review

W = wiring.WIRING
WHY_UNMEASURED = "they follow the pattern of the measured wires; not measured by us"


def _wires_line(groups, extra=(), unverified=()):
    """The line of a table of the wires of `groups` (and the wires `extra`), which also prints `unverified`."""
    wires = [w for g in groups for w in W.of_group(g)] + [w for w in extra if w.group not in groups]
    open_ = [w for w in wires if not W.measured(w)]
    why = []
    if open_:
        why.append(f"{len(open_)} wires no measurement covers ({WHY_UNMEASURED})")
    why += list(unverified)
    if why:
        return review.line(why="; ".join(why))
    return review.line(min(max(W.measured(w).days) for w in wires), list(groups))


def _note(group):
    """What the group's printed note states, if anything, as a reason: the notes are from the makers' documents."""
    note = W.groups[group].get("note", "")
    return (
        [f"its note on {group} ({'the DIP switches' if 'DIP' in note else 'a fact'}), not verified by us on a board"]
        if note
        else []
    )


def mark_for(name):
    """The review line of the generated fragment `name`."""
    if name == "tt-fpga-pins-ui-uo.md":
        return _wires_line(("ui_in", "uo_out"), unverified=_note("ui_in") + _note("uo_out"))
    if name == "tt-fpga-pins-uio-uart.md":
        u = W.uart
        uart = [W.wire(u["rx"]["group"], u["rx"]["bit"]), W.wire(u["tx"]["group"], u["tx"]["bit"])]
        return _wires_line(("uio",), extra=uart, unverified=_note("uio"))
    if name == "tt-fpga-pins-other.md":
        return review.line(
            why="the clock, reset and configuration pins come from the design and Tiny Tapeout's documents; "
            "not measured by us"
        )
    if name == tables.CABLES_PAGE:
        return review.line(
            why="the headers, their pin 1 and the ribbons come from the makers' documents, "
            "not verified by us on a board"
        )
    if name == tables.SOURCES_PAGE:
        return review.line(why="the list of sources, which includes statements not verified by us")
    raise ValueError(f"{name}: a generated fragment that review_marks.py does not classify; add it there")


def marks(files):
    """{name: review line} for every .md in `files`."""
    return {name: mark_for(name) for name in files if name.endswith(".md")}
