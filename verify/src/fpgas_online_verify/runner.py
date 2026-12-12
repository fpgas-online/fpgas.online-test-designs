"""fpgas-verify: find the board (or boards) this host is set up for, check each, and compare with last time.

  * One board (`fpga-board = arty`, fpgas-arty-verify, or --board arty): only that board is looked for. Not
    finding it is "missing", which is fatal, whatever else is attached: nothing else is looked for.
  * `fpga-board = auto` (fpgas-online-multi-board / -all-boards): every installed board is looked for,
    first the ones visible without driving anything (USB and PCI IDs), and only if none is, the ones found by
    driving something (the NeTV2's JTAG scan). Finding none is "missing", which is fatal.

Then each board found is checked (its board module), and what it reported as its state (identity, flash) is
compared with what was recorded last time (state.py): any difference is "changed", which is fatal, unless
--update, which records what was found instead.

The site hears how it goes through fleet-events, each small and flat (EVENTS): the check starting, each board
found or no board, a board identified, each test started and finished, and the final result.
"""

import contextlib
import datetime
import functools
import json
import os
import pathlib
import signal
import sys
import tempfile

from . import checks, conclusion, config, identity, pi_identity, state
from .board import installed
from .core import (
    Problem,
    Terminated,
    flatten,
    hold_lock,
    is_pi,
    pci_devices,
    pi_model,
    publish,
    sigterm_exits,
    stop_asked,
    stop_if_asked,
    stop_if_hidden,
    stop_report,
    test_ends,
    test_starts,
    uninterrupted,
    usb_devices,
    worst,
)
from .core import run as run_command
from .testbench import start_services

SCHEMA_VERSION = 2
REPORT = pathlib.Path("/run/fpgas-online/verify.json")
# The fleet-events, and the details each carries. Every one but the last two is progress: the site's gate reads
# only fpga-verifying and fpga-verified (fpgas.online-site fleet/services.py FPGA_STAGES).
EVENTS = {
    "fpga-verifying": "started_at",
    "pi-identified": "schema (pi-identity/1), reader, then the Pi's own facts for its label (pi_identity.py)",
    "fpga-board-found": "board, variant, where (PCI slot, USB path or JTAG IDCODE)",
    "fpga-no-board": "reason",
    "fpga-board-identified": "schema (fpga-identity/1), board, then who it is (identity.py, docs/identity.md)",
    "fpga-test-started": "board, test",
    "fpga-test-finished": "board, test, result, reason",
    "fpga-verified": "the report, flattened (details())",
}
EVENT_TIMEOUT = 15  # a broker that is down must not hold up the check (nor fpgas-tt, which waits for it)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


@contextlib.contextmanager
def probing(board):
    """find's `probing` for the boot check and fpgas-<board>-debug: hold the board's lock while its pins are
    driven to look for it, waiting as long as it takes (as the check does), and let it go once it has been."""
    with hold_lock(board.lock, board.title):
        yield True


def _not_taken(hosts):
    """What the probes saw that looked like a board and was not taken for it (Board.probe), for the report."""
    return "".join(f"; {name} not taken: {host['not_taken']}" for name, host in hosts.items() if host.get("not_taken"))


def find(boards, mode, options, usb, pci):
    """[(board, host, found)] to check, and how they were chosen. A board that is not there is a Problem.

    options["probing"] is called with each `probes` board and gives a context manager that is held around
    anything that drives the board's pins to look for it (its find or probe), and says whether to go ahead:
    False skips the board, as not looked for. By default (`probing`) it holds the board's lock, unbounded;
    --identify's waits at most LOCK_WAIT. Either way no board's pins are driven without its lock.
    """
    probing_board = options.get("probing") or probing
    if mode != config.AUTO:
        board = boards.get(mode) or next((b for b in boards.values() if b.slug == mode), None)
        if board is None:
            have = ", ".join(boards) or "none"
            raise Problem("error", f"this host is set up for {mode!r}, but no such board module is installed "
                                   f"(fpgas-online-{mode}-tools?); installed: {have}")  # fmt: skip
        host = board.facts(options.get("port"))
        with probing_board(board) if board.probes else contextlib.nullcontext(True) as free:
            found = board.find(host, usb, pci) if free else []
        if not found:
            raise Problem("missing", f"no {board.title} found: this host is set up for one, and nothing else is "
                                     f"looked for{_not_taken({board.name: host})}")  # fmt: skip
        return [(board, host, f) for f in found], f"configured: {board.name}"
    if not boards:
        raise Problem("error", "fpga-board = auto, but no board module is installed (fpgas-online-<board>-tools)")
    hosts = {name: b.facts(options.get("port")) for name, b in boards.items()}
    spotted = [(b, hosts[n], f) for n, b in boards.items() for f in b.spot(hosts[n], usb, pci)]
    # Only weak claims (a Xilinx PCIe design the Acorn module cannot name): probe as well, since it may be a
    # NeTV2 on PCIe. The weak claims stay in, and fail on their own: nothing seen is dropped.
    if spotted and (options.get("no_probe") or not all(b.weak(f) for b, _, f in spotted)):
        return spotted, "auto: USB/PCI IDs"
    if options.get("no_probe"):
        how = "auto: USB/PCI IDs, probing disabled"
    else:
        try:
            probed, in_use, skipped = [], None, []  # in_use: a board on the header that someone is using
            probers = [(n, b) for n, b in boards.items() if b.probes]
            for n, b in sorted(probers, key=lambda item: item[1].probe_drives):  # those that only read first
                if b.probe_drives and in_use:
                    skipped.append(n)
                elif not (b.probe_drives and probed):
                    with probing_board(b) as free:
                        probed += [(b, hosts[n], f) for f in b.probe(hosts[n])] if free else []
                        in_use = in_use or (None if free or b.probe_drives else n)
        except Problem as p:
            if not spotted:
                raise
            # The weak claims are still checked (and never pass); the probe's failure is said, not lost.
            return spotted, f"auto: USB/PCI IDs; probing as well failed: {p.reason}"
        not_taken = _not_taken(hosts) + "".join(
            f"; {n} not looked for: the {in_use} is in use, on the same header" for n in skipped
        )
        if probed:
            names = ", ".join(sorted({b.name for b, _, _ in probed}))
            how = ("auto: USB/PCI IDs and probed (" if spotted else "auto: probed (") + names + ")"
            return spotted + probed, how
        if spotted:
            return spotted, "auto: USB/PCI IDs, and probing found nothing more" + not_taken
        how = "auto: USB/PCI IDs, then probing" + not_taken
    raise Problem("missing", f"none of the installed boards ({', '.join(boards)}) was found ({how})")


def debug_tools(boards, usb):
    """A sentence for each USB debug tool (Board.debug_usb) of an installed board that is on USB now."""
    names = {ids: name for b in boards.values() for ids, name in b.debug_usb.items()}
    out = []
    for d in usb:
        name = names.get((d["vendor"], d["product"]))
        if name:
            out.append(f"{name}{' ' + d['serial'] if d.get('serial') else ''} on USB ({d['vendor']}:{d['product']} "
                       f"at {d['path']}), a debug tool, not a board")  # fmt: skip
    return out


def recovered(boards, mode):
    """{board name: what it did about a board hidden from the Pi} (Board.recover), for the board
    the host is set up for, or with `auto` every installed one; only those with something to say. One that crashes
    says that, and the search for every board goes on."""
    out = {}
    for b in boards.values():
        if mode not in (config.AUTO, b.name, b.slug):
            continue
        try:
            said = b.recover()
        except Exception as e:
            said = [f"looking for what hides the {b.title} from the Pi crashed: {type(e).__name__}: {e}"]
        if said:
            out[b.name] = said
    return out


def unsaid(report):
    """The sentences in `recovery` that neither the reason nor a board's warnings carry already."""
    told = [report.get("reason", ""), *(w for b in report["boards"] for w in b.get("warnings", []))]
    return [s for s in report.get("recovery", []) if not any(s in t for t in told)]


def _keys(targets):
    """A state key per board found: its name, or with more than one of a kind, name@where."""
    names = [b.name for b, _, _ in targets]
    keys = []
    for (_, _, found), name in zip(targets, names):
        where = found.get("bdf") or found.get("usb") or found.get("idcode") or str(len(keys))
        keys.append(name if names.count(name) == 1 else f"{name}@{where}")
    return keys


def compare_state(report, targets, reports, update, path):
    """Compare what the boards reported as their state with the recorded state; record it when asked."""
    current = {k: r["state"] for k, r in zip(_keys(targets), reports) if "state" in r}
    recorded, version = state.load_record(path)
    info = {"file": str(path)}
    if update or recorded is None:
        if report["result"] in ("missing", "error") and not update:
            info["recorded"] = False
            return info
        state.save(current, report["checked_at"], path)
        info["recorded"] = "--update" if update else "first run"
        return info
    upgraded = state.widened(recorded, current, version)
    changes = state.differences(upgraded, current, state.quiet_facts(version))
    if changes:
        info["changes"] = changes
    elif report["result"] != "error" and state.merged(upgraded, current) != recorded:
        # only facts the record's older version did not have, or had less of (an upgrade): recorded quietly
        state.save(state.merged(upgraded, current), report["checked_at"], path)
        info["added"] = True
    return info


def _for_board(board, options, mode):
    """The options for one board's check, and the --test names skipped for it; None for the options when the
    board has none of the named tests (with `auto`), so it is not checked at all.

    With `auto`, --test names the tests of whichever boards are found: a board runs those it has and skips the
    rest. Configured for one board, a name it does not have is the check's error (testbench.py, or the Acorn's
    suite.py), and a board whose check has no selectable tests cannot take --test."""
    wanted = options.get("tests")
    if not wanted:
        return options, []
    have = getattr(board, "tests", None) or {}  # none: a board whose check has no selectable tests
    if mode != config.AUTO:
        if not have:
            raise Problem("error", f"{board.title}'s check has no selectable tests: run it without --test")
        return options, []
    run = [t for t in wanted if t in have]
    return ({**options, "tests": run} if run else None), [t for t in wanted if t not in have]


def _quiet(stage, details):
    pass


def _where(found):
    return found.get("bdf") or found.get("usb") or found.get("idcode") or "-"


def _pi_identified(report, options, event, boards, targets, boards_unknown):
    """Once the boards are known, and before any board's lock: the user-bus scan where it may run
    (pi_identity.with_user_bus), then the one pi-identified event. Nothing when the Pi was not read."""
    if "pi" not in report:
        return
    wired = pi_identity.wired_boards(boards, report.get("mode"), targets)
    rescan = functools.partial(options["read_pi"], user_bus=True)
    report["pi"] = pi_identity.with_user_bus(report["pi"], rescan, wired, boards_unknown)
    event("pi-identified", pi_identity.details(report["pi"]))


def verify(options, boards=None, usb=None, pci=None, mode=None):
    """The report. options["event"], when given, is called as event(stage, details) as the check goes."""
    boards = installed() if boards is None else boards
    event = options.get("event") or _quiet
    report = {"schema_version": SCHEMA_VERSION, "result": "pass", "checked_at": _now(), "boards": []}
    try:
        if options.get("board"):
            report["mode"], report["configured_by"] = options["board"], "command line"
        elif mode:
            report["mode"], report["configured_by"] = mode
        else:
            mode_value, path = config.configured(options.get("mode_dir", config.MODE_DIR),
                                                 options.get("admin_dir", config.ADMIN_DIR))  # fmt: skip
            report["mode"], report["configured_by"] = mode_value, str(path)
        if "power_cycle_check" not in options:  # opt-in, whichever way the board was chosen (config.py)
            on, path = config.power_cycle_check(options.get("mode_dir", config.MODE_DIR),
                                                options.get("admin_dir", config.ADMIN_DIR))  # fmt: skip
            if on:
                options = {**options, "power_cycle_check": True}
                report["power_cycle_check"] = {"on": True, "configured_by": str(path)}
        # The Pi's own facts, before any board's lock (pi_identity.py, #76): the ID bus now, the user bus once the
        # boards are known (_pi_identified). A read that fails is said in its pi-identified event (reader_error), the
        # Pi's own label is refused, and the boards' result is untouched: a Pi-label read is not a board test (the
        # coordinator's decision of 17 Oct 2026, from Tim's rules of 5 and 16 Oct: "fail until tested" is about a
        # board's planned checks, and fixes never take visitor controls away).
        if options.get("read_pi"):
            report["pi"] = options["read_pi"]()
        revived = {}
        try:
            revived = recovered(boards, report["mode"])
            if revived:
                report["recovery"] = [s for said in revived.values() for s in said]
                options.get("recovery", []).extend(report["recovery"])  # for run(), should the check crash
            usb = usb_devices() if usb is None else usb
            pci = pci_devices() if pci is None else pci
            tools = debug_tools(boards, usb)
            if tools:
                report["usb_debug_tools"] = tools
            targets, report["chosen_by"] = find(boards, report["mode"], options, usb, pci)
        except Exception as e:  # a crash in the search: the Pi's facts are still sent, unscanned, before it goes on
            if not isinstance(e, Problem):
                _pi_identified(report, options, event, boards, [], f"the search crashed: {type(e).__name__}: {e}")
            raise
    except Problem as p:
        report.update(result=p.result, reason=p.reason)
        # missing: no board is there, so none is wired to GPIO2/3 (bar the one the host is set up for)
        _pi_identified(report, options, event, boards, [], None if p.result == "missing" else p.reason)
        if p.result == "missing":  # a debug tool on USB is named, so it is not read as the board; nothing is recorded
            report["reason"] = "; ".join([p.reason, *report.get("recovery", []), *report.get("usb_debug_tools", [])])
            event("fpga-no-board", {"reason": report["reason"]})
            report["state"] = compare_state(report, [], [], False, options.get("state", state.STATE))
        return report
    _pi_identified(report, options, event, boards, targets, None)
    reports, not_checked = [], []
    keys = _keys(targets)
    for (_, _, found), key in zip(targets, keys):
        event("fpga-board-found", {"board": key, "variant": found.get("variant"), "where": _where(found)})
    for (board, host, found), key in zip(targets, keys):
        stop_if_asked(again=True)
        identified, kept = [], []  # the identified event sent; the identity the check built (identity.keep())

        def board_event(stage, d, key=key, identified=identified):
            if stage == "fpga-board-identified":
                identified.append(key)
            event(stage, {"board": key, **d})

        try:
            board_options, skipped = _for_board(board, options, report["mode"])
            if board_options is None:  # none of the named tests: not checked, and no "pass" for it
                not_checked.append(board.name)
                # still found, so still identified (once), from what finding it showed
                board_event("fpga-board-identified", identity.details(identity.base(key, board.name, found)))
                continue
            # configured: the host is set up for this board (or its own command was run), not found by `auto`;
            # the Acorn tests a card it cannot name by its IDs only then (#155)
            board_options = {**board_options, "event": board_event, "board_key": key, identity.KEEP: kept.append,
                             "configured": report["mode"] != config.AUTO}  # fmt: skip
            with hold_lock(board.lock, board.title):
                reports.append(board.check(host, found, board_options))
        except Problem as p:
            reports.append({"board": board.name, "found": found, "result": p.result, "reason": p.reason})
            skipped = []
        except Exception as e:  # a bug in a board's check: that board is an error, the others are still checked
            reports.append({"board": board.name, "found": found, "result": "error",
                            "reason": f"the check crashed: {type(e).__name__}: {e}"})  # fmt: skip
            skipped = []
        if kept:  # a check that stopped after saying who the board is keeps it in its error report
            reports[-1].setdefault("identity", kept[-1])
        if not identified:  # the check stopped before saying who the board is: say what finding it showed
            reports[-1].setdefault("identity", identity.base(key, board.name, found))
        if "identity" in reports[-1]:
            _sendable_identity(reports[-1], identity.base(key, board.name, found))
        if not identified:
            board_event("fpga-board-identified", identity.details(reports[-1]["identity"]))
        if skipped:
            reports[-1]["tests_skipped"] = skipped
        if board.name in revived:  # said even on a pass: the card did not come up by itself
            reports[-1].setdefault("warnings", []).extend(revived[board.name])
        if not options.get("tests"):  # the whole check: what it should have run, however far it got
            try:
                plan(board, reports[-1], found, options)
            except Exception as e:  # a bug in the plan: that board is an error, its tests' results stand
                bad = reports[-1]
                bad["result"] = worst([bad.get("result", "error"), "error"])
                why = f"what its check plans could not be said: {type(e).__name__}: {e}"
                bad["reason"] = "; ".join([bad["reason"], why] if bad.get("reason") else [why])
    report["boards"] = reports
    if not_checked:
        report["not_checked"] = not_checked
    if not reports:  # --test named only tests that no board found has
        report.update(result="error", reason=f"no board found ({', '.join(not_checked)}) has the test "
                                             f"{', '.join(options['tests'])}")  # fmt: skip
    else:
        report["result"] = worst(r["result"] for r in reports)
    if options.get("tests"):
        # Only some tests ran, so some of the state (the flash JEDEC ID) may not have been read: recording it would
        # make the next full run report "changed", and comparing it says nothing about what was not run.
        report["state"] = {"file": str(options.get("state", state.STATE)), "recorded": False,
                           "note": "not compared or recorded: --test runs only part of the check"}  # fmt: skip
        return report
    report["state"] = compare_state(report, targets, reports, options.get("update"), options.get("state", state.STATE))
    if report["state"].get("changes"):
        report["result"] = worst([report["result"], "changed"])
    return report


def plan(board, report, found, options):
    """Put in a board's report what its whole check should run (checks.py, #340, #339): planned, groups and
    not_applicable, and in not_run each planned test that did not run and has no reason there yet, with the
    reason the check stopped (a refusal, a Problem, a crash)."""
    variant = report.get("variant") or found.get("variant")
    planned = board.planned(variant, options, found)
    groups = checks.groups(planned)  # before anything is put in the report: an unknown name is a KeyError
    report["planned"], report["groups"] = planned, groups
    report["not_applicable"] = board.not_applicable(variant, found)
    about = board.about(variant, found)
    report["about"] = {test: about[test] for test in planned}  # a planned test with none is a KeyError: a bug
    derived = board.derived(variant, found)
    if derived:
        report["derived_from"] = {test: about for test, (_, about) in derived.items()}
        report.setdefault("tests", [])
        checks.derive(report, derived)
    ran = {t["test"] for t in report.get("tests", [])}
    missing = [t for t in report["planned"] if t not in ran and t not in report.get("not_run", {})]
    if missing:
        why = checks.stopped(report.get("reason"))
        report["not_run"] = {**report.get("not_run", {}), **dict.fromkeys(missing, why)}


def _sendable_identity(report, base):
    """Leave out of a board's identity any field whose name or value cannot be sent (a bug in the board's
    module), and make each one an error on that board, so the other boards are still checked and fpga-verified
    is sent. An identity that is not a dict is replaced by `base` (what finding the board showed)."""
    try:
        bad = identity.refused(report["identity"])
    except TypeError as e:
        report["identity"], reasons = base, [f"the identity cannot be sent: {e}"]
    else:
        if not bad:
            return
        report["identity"] = {k: v for k, v in report["identity"].items() if k not in bad}
        reasons = [f"the identity field {k} cannot be sent: {why}" for k, why in bad.items()]
    report["result"] = worst([report.get("result", "error"), "error"])
    report["reason"] = "; ".join([report["reason"], *reasons] if report.get("reason") else reasons)


# -- telling people ------------------------------------------------------------------------------------------


def details(report):
    """The fleet-event's details: flat strings."""
    out = {"result": report["result"], "mode": report.get("mode", "-")}
    if "reason" in report:
        out["reason"] = report["reason"]
    # a field each: the site keeps 300 characters of a value (checks.fit)
    out.update({f"recovery{i}": s for i, s in enumerate(unsaid(report))})
    for i, b in enumerate(report["boards"]):
        # three words (the site reads them so); another board's title is in the reason
        name, variant = conclusion.shown(b)
        out[f"board{i}"] = f"{name} {'-' if name == conclusion.OTHER_PCIE else variant or '-'} {b['result']}"
        if "reason" in b:
            out[f"board{i}_reason"] = b["reason"]
        if b.get("tests"):
            out[f"board{i}_tests"] = " ".join(f"{t['test']}={t['result']}" for t in b["tests"])
        if b.get("not_run"):
            out[f"board{i}_not_run"] = ", ".join(b["not_run"])
            # A reason per planned test, keyed by its name. An entry that is not a planned test (the Acorn's
            # "scratch over P2 UART": part of a test that ran) stays in board<i>_not_run and the board's reason.
            planned = set(b.get("planned", ()))
            out.update({f"board{i}_not_run_{test}": checks.fit(why) for test, why in b["not_run"].items()
                        if test in planned})  # fmt: skip
        # a derived test (checks.derive): which tests its result comes from, whether it ran or not
        out.update({f"board{i}_{test}_from": checks.fit(about) for test, about in b.get("derived_from", {}).items()})
        out.update({f"board{i}_about_{test}": checks.fit(text) for test, text in b.get("about", {}).items()})
        if b.get("planned"):
            out[f"board{i}_planned"] = " ".join(b["planned"])
            out[f"board{i}_groups"] = " ".join(f"{t}={g}" for t, g in b["groups"].items())
        out.update({f"board{i}_not_applicable_{check}": checks.fit(why)
                    for check, why in b.get("not_applicable", {}).items()})  # fmt: skip
        if b.get("left_running"):
            out[f"board{i}_left_running"] = b["left_running"]["design"]
        if b.get("warnings"):
            out[f"board{i}_warnings"] = "; ".join(b["warnings"])
        if b.get("bitstreams"):
            out[f"board{i}_bitstreams"] = str(b["bitstreams"])
        flatten(f"board{i}_state", b.get("state", {}), out)
        if b.get("identity"):
            try:
                flat = identity.details(b["identity"])
            except TypeError as e:  # never ends the event: that board's identity says why it is not there
                out[f"board{i}_identity_error"] = str(e)
            else:
                del flat["schema"]
                out.update({f"board{i}_identity_{k}": v for k, v in flat.items()})
    for j, change in enumerate(report.get("state", {}).get("changes", [])):
        out[f"changed{j}"] = change
    return out


def summary(report, kept_in=None):
    """What a person reads: every test as it ran, and for a check that did not pass, the plain conclusion last
    (conclusion.py). `kept_in` is where the JSON report was written."""
    lines = []
    bad = report["result"] != "pass"
    if bad:
        lines += [
            "",
            "*" * 78,
            f"*** FPGA VERIFY: {report['result'].upper()} " + "*" * max(0, 58 - len(report["result"])),
        ]
    lines.append(f"fpgas-verify: {report['result']} (mode {report.get('mode', '-')}, {report.get('chosen_by', '-')})")
    if "reason" in report:
        lines.append(f"  {report['reason']}")
    if "publish" in report:
        pub = report["publish"]
        by = f"`{config.PUBLISH} = {'on' if pub['on'] else 'off'}` in {pub.get('configured_by')}"
        lines.append(f"  published to the fleet: {by}" if pub["on"] else f"  not published: {pub.get('why') or by}")
    lines += [f"  {s}" for s in unsaid(report)]
    pi = report.get("pi")
    if pi:
        if "reader_error" in pi:
            lines.append(f"  the Pi's own facts: NOT READ: {pi['reader_error']}")
        elif pi["reader"] == "none":
            lines.append("  the Pi's own facts: not read: rpi-hwid is not installed")
        else:
            shown = {k: v for k, v in pi["facts"].items() if k not in ("macs", "usb_net")}  # long, and in the event
            got = ", ".join(f"{k}={pi_identity.detail(v)}" for k, v in shown.items())
            lines.append(f"  the Pi's own facts (rpi-hwid --pi-only): {got or 'none'}")
        if "user_bus" in pi:
            lines.append(f"  the header's user bus (GPIO2/3): {pi['user_bus']}")
    if report.get("not_checked"):
        lines.append(f"  not checked (none of the tests asked for): {', '.join(report['not_checked'])}")
    for b in report["boards"]:
        name, variant = conclusion.shown(b)
        lines.append(f"  {name} {variant or '-'}: {b['result']}")
        lines += [f"    {reason}" for reason in conclusion.own_reasons(b)]  # a test's reason is on its own line
        for t in b.get("tests", []):
            lines.append(f"    {t['test']:<10} {t['result']}" + (f": {t['reason']}" if "reason" in t else ""))
            if t["result"] != "pass":
                lines += [f"        {line}" for line in t.get("output", [])[-8:]]
        for test, why in (b.get("not_run") or {}).items():
            lines.append(f"    {test:<10} not run: {why}")
        left = b.get("left_running")
        if left:
            lines.append(f"    left running: the {left['design']} design ({left['bitstream']})")
        lines += [f"    WARNING: {w}" for w in b.get("warnings", [])]
        for s in b.get("flash", {}).get("slots", []) if isinstance(b.get("flash"), dict) else []:
            lines.append(
                f"    flash {s['slot']} {s['result']}"
                + (f" at {s['first_difference']}" if "first_difference" in s else "")
            )
        if b.get("flash_note"):
            lines.append(f"    flash {b['flash_note']}")
    st = report.get("state", {})
    for change in st.get("changes", []):
        lines.append(f"  CHANGED {change}")
    if st.get("recorded") and not st.get("changes"):
        lines.append(f"  state recorded ({st['recorded']}) in {st['file']}")
    if bad:
        lines += [*conclusion.lines(report, kept_in), "*" * 78, ""]
    return "\n".join(lines)


class _Progress:
    """The progress events, sent as the check goes. A broker that does not answer stops them, so a dead broker
    costs one timeout, not one per test; the final fpga-verified is still tried."""

    def __init__(self, prog, working=True):
        self.prog, self.working = prog, working

    def __call__(self, stage, details):
        if self.working:
            flat = {k: "-" if v is None else str(v) for k, v in details.items()}
            self.working = publish(stage, flat, prog=self.prog, timeout=EVENT_TIMEOUT)


def write(report, where):
    text = json.dumps(report, indent=2) + "\n"
    if where == "-":
        sys.stdout.write(text)
        return "stdout"
    out = pathlib.Path(where)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or (out.exists() and not out.is_file()):
        # A symlink, a device or a pipe (--report /dev/stdout, /dev/null): written through, as it always was.
        # Renaming a file over it would replace the link or, as root, the device node itself.
        out.write_text(text)
        return str(out)
    # Written beside the report and renamed over it: whoever reads the report (the site's bridge, a person)
    # sees the old one or the new one, never half of either.
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, out)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    return str(out)


# Which directories were read is the caller's business (config.publish); the fleet's file is named as the example.
NO_FILE = f"no file says `{config.PUBLISH} = on` (the fpgas.online Pi root has {config.ADMIN_DIR}/fleet.ini)"


def _following(event):
    """event, and core told which test runs. (The Acorn tells it by itself too: it holds events back for a while.)"""

    def follow(stage, details):
        if stage == "fpga-test-started":
            test_starts(details.get("board", "board"), details["test"])
        elif stage == "fpga-test-finished":
            test_ends(details.get("board", "board"), details["test"])
        event(stage, details)

    return follow


def run(options, prog="fpgas-verify"):
    """The check, its report and its events: the exit status. Stopped by SIGTERM (`systemctl stop fpgas-verify`,
    or the unit's time limit), it still puts back what it changed, and reports an error that says so."""
    try:
        with sigterm_exits():
            return _run(options, prog)
    except Terminated as e:  # while the finished result was written or sent: that was done first
        return e.code


def _run(options, prog):
    if options.get("tests"):
        # Part of the check is not the board's verified result: never published (the site would offer a board
        # on a partial pass), and never written over the boot's report unless --report says where.
        options = {**options, "no_publish": True, "report": options.get("report") or "-"}
    kept_in = options.get("report") or str(REPORT)
    # Nothing is sent unless a file says `publish = on` (config.py: the fleet's Pi root does); --no-publish and
    # --test send nothing even then. A setting that cannot be read is the run's result, and is not published.
    # Every report and summary says which, and why: a fleet root that lost its file shows in one look at a board.
    publishing, unreadable = False, None
    if options.get("tests"):
        published = {"on": False, "why": "--test runs part of the check"}
    elif options.get("no_publish"):
        published = {"on": False, "why": "--no-publish"}
    else:
        try:
            publishing, said_by = config.publish(options.get("mode_dir", config.MODE_DIR),
                                                 options.get("admin_dir", config.ADMIN_DIR))  # fmt: skip
            published = {"on": publishing, "configured_by": str(said_by)} if said_by else {"on": False, "why": NO_FILE}
        except Problem as p:
            unreadable, published = p, {"on": False, "why": "the setting could not be read"}
    if not options.get("tests") and "read_pi" not in options and is_pi(pi_model()):
        options = {**options, "read_pi": pi_identity.read}  # the whole check on a Pi: its facts too (#76)
    # The services the checks stop are started here, after the report is written: one that reads the report
    # when it starts (the TT site's bridge) must find this run's, not the one before.
    stopped = []
    recovery = []
    options = {**options, "restart_later": stopped, "recovery": recovery}
    to_stdout, stopped_by = kept_in == "-", None
    not_started = None
    try:
        try:
            event = options.get("event") or _quiet
            if publishing:
                # The site hears the check has started, and says the board is being verified until the result follows.
                working = publish("fpga-verifying", {"started_at": _now()}, prog=prog, timeout=EVENT_TIMEOUT)
                event = _Progress(prog, working)
            options["event"] = _following(event)
            if unreadable:
                report = {"schema_version": SCHEMA_VERSION, "result": unreadable.result, "checked_at": _now(),
                          "boards": [], "reason": unreadable.reason}  # fmt: skip
            else:
                report = verify(options)
            stop_if_hidden()  # one that came after the last test leaves the result as it is
        except (Exception, Terminated) as e:  # whatever went wrong, the site still hears a result, and why
            why = f"fpgas-verify crashed: {type(e).__name__}: {e}"
            if stop_asked():
                stopped_by, why = 128 + signal.SIGTERM, stop_report(e)
            report = {"schema_version": SCHEMA_VERSION, "result": "error", "checked_at": _now(), "boards": [],
                      "reason": why}  # fmt: skip
            if recovery:
                report["recovery"] = recovery
        # The result is there: it is written and sent, even if a stop comes now.
        with uninterrupted():
            report["publish"] = published
            try:
                if not to_stdout:
                    kept_in = write(report, kept_in)
            finally:
                not_started = start_services(stopped, run_command)
            if not_started:  # the service may be left down: the result says so, and a report file is written again
                report["services_failed"] = not_started
                report["result"] = worst([report["result"], "error"])
                report["reason"] = "; ".join([*([report["reason"]] if report.get("reason") else []), *not_started])
            if to_stdout or not_started:  # stdout gets one document, after the starts: nothing reads it as a file
                kept_in = write(report, kept_in)
            print(summary(report, kept_in), file=sys.stderr)
            if publishing:
                publish("fpga-verified", details(report), kept_in, prog)
    finally:
        # However the check ended (an interrupt, a crash), a stopped service is not left down.
        if not_started is None:
            start_services(stopped, run_command)
    return stopped_by or (0 if report["result"] == "pass" else 1)
