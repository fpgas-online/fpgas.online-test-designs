# SPDX-License-Identifier: Apache-2.0
"""The review line of each generated Acorn fragment, from the reviews in wiring.toml (docs/diagrams/review.py).

A pin table is dated when every connector whose wires it prints has a "wires" review on its carrier; the date is
the oldest of those connectors' newest reviews. Any other fragment says why it has no date: a connector nobody has
checked on that carrier (its `not_reviewed`), or a procedure, which no check of the wires covers. A fragment this
file does not know stops the build, so a new page is classified before it is published.
"""

import re

import wiring
from diagrams import review

SCOPES = ("wires", "gpio")
REVIEW_KEYS = {"connector", "scope", "date", "check", "board", "record"}
NOT_REVIEWED_KEYS = {"connector", "why"}
SITE = re.compile(r"\bat (?:welland|the ps1 site)\b")  # a run is named with its site, in words


def wired_connectors(c):
    """The connectors with a signal wire on carrier `c` (grounds and the cut-back VCC are no signal)."""
    return [
        conn
        for conn, spec in wiring.CONNECTORS.items()
        if any(s in c.wires and wiring.SIGNALS[s]["label"] not in ("GND", "VCC") for s in spec["pins"])
    ]


def check(carriers):
    """The errors in wiring.toml's reviewed / not_reviewed entries ([carriers.*]), or []."""
    errors = []
    for key, raw in carriers.items():
        wired = wired_connectors(wiring.CARRIERS[key])
        full, why = set(), set()
        for r in raw.get("reviewed", []):
            where = f"{key}: a review of {r.get('connector')}"
            if missing := sorted(REVIEW_KEYS - set(r)):
                errors.append(f"{where} has no {', '.join(missing)}")
            if extra := sorted(set(r) - REVIEW_KEYS):
                errors.append(f"{where} has keys it may not have: {', '.join(extra)}")
            if r.get("connector") not in wired:
                errors.append(f"{where}: {r.get('connector')} is not a connector {key} wires ({', '.join(wired)})")
            if r.get("scope") not in SCOPES:
                errors.append(f"{where}: scope must be one of {', '.join(SCOPES)}")
            if "date" in r and (e := review.date_error(r["date"])):
                errors.append(f"{where}: {e}")
            if "record" in r and (e := review.record_error(r["record"])):
                errors.append(f"{where}: {e}")
            if "board" in r and not SITE.search(r["board"]):
                errors.append(f"{where}: its board does not name its site in words (at welland, at the ps1 site)")
            if r.get("scope") == "wires":
                full.add(r.get("connector"))
        for n in raw.get("not_reviewed", []):
            if set(n) != NOT_REVIEWED_KEYS or not n["why"]:
                errors.append(f"{key}: a not_reviewed entry needs exactly a connector and a why: {n}")
                continue
            if n["connector"] not in wired:
                errors.append(
                    f"{key}: not_reviewed {n['connector']} is not a connector {key} wires ({', '.join(wired)})"
                )
            if n["connector"] in why:
                errors.append(f"{key}: two not_reviewed entries for {n['connector']}")
            if any(bad in n["why"] for bad in ('"', "-->", "--!>", "\n")):
                errors.append(f"{key}: the why of {n['connector']} may not hold a double quote, a line break or -->")
            why.add(n["connector"])
        for conn in wired:
            if conn in full and conn in why:
                errors.append(f"{key}: {conn} has both a wires review and a not_reviewed entry")
            if conn not in full and conn not in why:
                errors.append(f"{key}: {conn} is neither reviewed nor not_reviewed")
    return errors


if _errors := check(wiring.DATA["carriers"]):
    raise wiring.WiringError("wiring.toml reviews:\n  " + "\n  ".join(_errors))

# {carrier: {connector: [review, ...]}} and {carrier: {connector: why}}
REVIEWS = {
    key: {conn: [r for r in raw.get("reviewed", []) if r["connector"] == conn] for conn in wiring.CONNECTORS}
    for key, raw in wiring.DATA["carriers"].items()
}
REVIEWS = {key: {conn: rs for conn, rs in by.items() if rs} for key, by in REVIEWS.items()}
NOT_REVIEWED = {
    key: {n["connector"]: n["why"] for n in raw.get("not_reviewed", [])} for key, raw in wiring.DATA["carriers"].items()
}


def _newest(key, conn):
    """The newest "wires" review of `conn` on carrier `key`, or None."""
    full = [r for r in REVIEWS[key].get(conn, []) if r["scope"] == "wires"]
    return max(full, key=lambda r: r["date"]) if full else None


def _line(pairs):
    """The review line of a pin table that prints the wires of each (carrier, connector) in `pairs`."""
    reviews = [(key, conn, _newest(key, conn)) for key, conn in pairs]
    missing = [
        f"{conn} on the {wiring.CARRIERS[key].name}: {NOT_REVIEWED[key][conn]}" for key, conn, r in reviews if not r
    ]
    if missing:
        return review.line(why="; ".join(missing))
    return review.line(min(r["date"] for _, _, r in reviews), [f"{key}:{conn}" for key, conn, _ in reviews])


def _connector_order():
    """The pairs acorn-connectors.md stands on: each connector's newest wires review on any carrier."""
    pairs = []
    for conn in wiring.CONNECTORS:
        found = [(r["date"], key) for key in wiring.CARRIERS if (r := _newest(key, conn))]
        pairs.append((max(found)[1] if found else next(iter(wiring.CARRIERS)), conn))
    return pairs


def _signal_connector(signal):
    return next(conn for conn, spec in wiring.CONNECTORS.items() if signal in spec["pins"])


def mark_for(name):
    """The review line of the generated fragment `name`."""
    stem = name.removesuffix(".md")
    if name == "acorn-connectors.md":
        return _line(_connector_order())
    if name == "acorn-check-about.md":
        return review.line(why="a description of the check, with no recorded walk of its page")
    for key, c in wiring.CARRIERS.items():
        if stem == f"acorn-{key}-bom":
            import steps  # imported by gen.py before this runs; here so that this file loads without the drawing

            issue = steps.BENCH_RUN[key]
            why = f"a parts list: the parts are not checked against a built cable (test-designs issue {issue})"
            return review.line(why=why)
        if stem.startswith(f"acorn-build-{key}-") or stem == f"acorn-cables-{key}":
            import steps

            issue = steps.BENCH_RUN[key]
            return review.line(why=f"a procedure that waits for its bench run (test-designs issue {issue})")
        if stem == f"acorn-fit-{key}":
            return review.line(why="a procedure, fitting the cables and the card, with no recorded walk of its page")
        if stem.startswith(f"acorn-check-{key}-"):
            return review.line(why="a procedure, running the Acorn check, with no recorded walk of its page")
        if stem.removeprefix(f"acorn-{key}-").upper() in wiring.CONNECTORS and stem.startswith(f"acorn-{key}-"):
            return _line([(key, stem.removeprefix(f"acorn-{key}-").upper())])
        if stem.startswith(f"acorn-{key}-") and (hk := stem.removeprefix(f"acorn-{key}-")) in c.headers:
            conns = []
            for signal, (header, _) in c.wires.items():
                signal_wire = header == hk and wiring.SIGNALS[signal]["label"] not in ("GND", "VCC")
                if signal_wire and (conn := _signal_connector(signal)) not in conns:
                    conns.append(conn)
            return _line([(key, conn) for conn in wiring.CONNECTORS if conn in conns])
    raise ValueError(f"{name}: a generated fragment that review_marks.py does not classify; add it there")


def marks(files):
    """{name: review line} for every .md in `files`."""
    return {name: mark_for(name) for name in files if name.endswith(".md")}
