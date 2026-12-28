"""Did a Vivado build meet timing? Read from the report LiteX has Vivado write after routing.

LiteX's Vivado flow runs `report_timing_summary -datasheet -max_paths 10 -file
<build>_timing.rpt` after routing, then writes the bitstream whatever the slack is.
Nothing in LiteX reads that report (test-designs issue 507). This module reads its
"Design Timing Summary" table: worst and total negative slack for setup (WNS,
TNS), hold (WHS, THS) and pulse width (WPWS, TPWS), with the failing and total
endpoint counts. It also reads the verdict line under the table, and requires
the table and the verdict to agree.

The images are already on disk when the check runs, because Vivado writes them in
the same run. `check_timing` fails the build after them. publish_release.py
refuses a build tree whose report misses timing or is absent, so such an image
is never published.
"""

import math
import pathlib
import re

COLUMNS = (
    ("wns", "WNS(ns)", float),
    ("tns", "TNS(ns)", float),
    ("tns_failing", "TNS Failing Endpoints", int),
    ("tns_total", "TNS Total Endpoints", int),
    ("whs", "WHS(ns)", float),
    ("ths", "THS(ns)", float),
    ("ths_failing", "THS Failing Endpoints", int),
    ("ths_total", "THS Total Endpoints", int),
    ("wpws", "WPWS(ns)", float),
    ("tpws", "TPWS(ns)", float),
    ("tpws_failing", "TPWS Failing Endpoints", int),
    ("tpws_total", "TPWS Total Endpoints", int),
)
MET = "All user specified timing constraints are met."
NOT_MET = "Timing constraints are not met."
SLACKS = ("wns", "tns", "whs", "ths", "wpws", "tpws")


class TimingReportError(Exception):
    """The report is not one this module can read: never taken as a pass."""


def _cells(line):
    return re.split(r"\s{2,}", line.strip())


def timing_summary(text):
    """The Design Timing Summary of a report_timing_summary report, and its verdict.

    Returns {wns, tns, tns_failing, ..., tpws_total, "met": bool}. Raises
    TimingReportError if the section, its header, its row or its verdict is not as
    Vivado writes it, or if the verdict disagrees with the numbers.
    """
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("| Design Timing Summary")]
    if len(starts) != 1:
        raise TimingReportError(f"{len(starts)} 'Design Timing Summary' sections, not 1")
    rest = [line for line in lines[starts[0] + 1 :] if line.strip()]
    # rest: "| -----", a rule, the header, its dashes, the values, then the verdict.
    if len(rest) < 6 or not rest[0].startswith("| ---") or set(rest[1]) != {"-"}:
        raise TimingReportError("the Design Timing Summary section does not start as Vivado writes it")
    header, dashes, values, verdict = rest[2], rest[3], rest[4], rest[5].strip()
    names = [title for _, title, _ in COLUMNS]
    if _cells(header) != names:
        raise TimingReportError(f"unexpected Design Timing Summary columns: {_cells(header)}")
    if set(dashes.replace(" ", "")) != {"-"}:
        raise TimingReportError(f"no rule under the Design Timing Summary header: {dashes!r}")
    cells = values.split()
    if len(cells) != len(COLUMNS):
        raise TimingReportError(f"the Design Timing Summary row has {len(cells)} values, not {len(COLUMNS)}")
    summary = {}
    for (key, title, kind), cell in zip(COLUMNS, cells, strict=True):
        try:
            summary[key] = kind(cell)
        except ValueError:
            raise TimingReportError(f"{title} is {cell!r}, not a number") from None
        # float() takes nan and inf, and a nan compares as not negative: a slack that is not finite is unreadable.
        if kind is float and not math.isfinite(summary[key]):
            raise TimingReportError(f"{title} is {cell!r}, not a finite number")
    if verdict not in (MET, NOT_MET):
        raise TimingReportError(f"no verdict under the Design Timing Summary: {verdict!r}")
    summary["met"] = verdict == MET
    if summary["met"] != (not _failures(summary)):
        found = "; ".join(_failures(summary)) or "none"
        raise TimingReportError(f"the verdict {verdict!r} disagrees with the numbers: {found}")
    return summary


def _failures(summary):
    found = [f"{key.upper()} {summary[key]:.3f} ns" for key in SLACKS if summary[key] < 0]
    for kind in ("tns", "ths", "tpws"):
        if summary[f"{kind}_failing"]:
            found.append(f"{summary[f'{kind}_failing']} {kind.upper()} failing endpoints")
    return found


def problems(summary):
    """What makes a summary a miss: every negative slack, every failing endpoint count, a 'not met' verdict."""
    found = _failures(summary)
    if not summary["met"]:
        found.append(NOT_MET)
    return found


def report_path(gateware_dir, build_name):
    return pathlib.Path(gateware_dir) / f"{build_name}_timing.rpt"


def read_timing(gateware_dir, build_name):
    """The summary of `<gateware_dir>/<build_name>_timing.rpt`. Raises TimingReportError if absent or unreadable."""
    path = report_path(gateware_dir, build_name)
    if not path.is_file():
        raise TimingReportError(f"{path} is missing: Vivado's timing report, written after routing")
    try:
        return timing_summary(path.read_text())
    except TimingReportError as e:
        raise TimingReportError(f"{path}: {e}") from None


def check_timing(gateware_dir, build_name):
    """Fail the build (SystemExit) unless its timing report says every constraint is met.

    The images are on disk by then: this fails the build after them, and publish_release.py keeps them out of a release.
    """
    try:
        summary = read_timing(gateware_dir, build_name)
    except TimingReportError as e:
        raise SystemExit(f"{build_name}: cannot tell whether timing was met: {e}") from None
    found = problems(summary)
    if found:
        path = report_path(gateware_dir, build_name)
        raise SystemExit(f"{build_name}: misses timing ({path}): " + "; ".join(found))
    return summary
