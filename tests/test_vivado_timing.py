"""The Vivado timing check (designs/_shared/vivado_timing.py), on real reports (test-designs issue 507).

The two files in tests/data/vivado_timing/ are Vivado 2025.2 `sqrl_acorn_timing.rpt`
reports of designs/acorn-pcie for the cle-101. Each is cut to its header and its
Design Timing Summary section, and the header's Host line is left out:
- e568a40-acorn-cle-101: the pinned release vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd,
  whose 48 files match the build tree it came from. It met timing.
- f3dce69-acorn-cle-101: a development build of 20 Sep 2026. It missed pulse-width timing on one endpoint.
"""

import pathlib

import pytest

from designs._shared import vivado_timing as vt

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_DATA = _ROOT / "tests" / "data" / "vivado_timing"
MET = (_DATA / "e568a40-acorn-cle-101_timing.rpt").read_text()
MISSED = (_DATA / "f3dce69-acorn-cle-101_timing.rpt").read_text()


def test_a_report_that_met_timing_is_read_and_passes():
    s = vt.timing_summary(MET)
    assert s == {
        "wns": 0.672, "tns": 0.0, "tns_failing": 0, "tns_total": 34455,
        "whs": 0.048, "ths": 0.0, "ths_failing": 0, "ths_total": 34447,
        "wpws": 0.0, "tpws": 0.0, "tpws_failing": 0, "tpws_total": 10304,
        "met": True,
    }  # fmt: skip
    assert vt.problems(s) == []


def test_a_report_that_missed_pulse_width_is_read_and_fails():
    s = vt.timing_summary(MISSED)
    assert (s["wpws"], s["tpws"], s["tpws_failing"], s["met"]) == (-0.019, -0.019, 1, False)
    assert vt.problems(s) == ["WPWS -0.019 ns", "TPWS -0.019 ns", "1 TPWS failing endpoints", vt.NOT_MET]


def _row(text):
    lines = text.splitlines(keepends=True)
    return lines, next(i for i, line in enumerate(lines) if line.startswith("      0.672"))


@pytest.mark.parametrize("column, word", [(0, "WNS"), (4, "WHS"), (8, "WPWS")], ids=["setup", "hold", "pulse"])
def test_a_negative_slack_with_its_count_and_verdict_fails(column, word):
    lines, row = _row(MET)
    cells = lines[row].split()
    cells[column], cells[column + 1], cells[column + 2] = "-0.105", "-0.105", "1"
    lines[row] = "      " + "  ".join(cells) + "\n"
    text = "".join(lines).replace(vt.MET, vt.NOT_MET)
    assert vt.problems(vt.timing_summary(text))[0] == f"{word} -0.105 ns"


def test_a_negative_slack_under_a_met_verdict_is_unreadable_not_a_pass():
    lines, row = _row(MET)
    cells = lines[row].split()
    cells[0] = "-0.105"
    lines[row] = "      " + "  ".join(cells) + "\n"
    with pytest.raises(vt.TimingReportError, match=r"disagrees with the numbers: WNS -0\.105 ns"):
        vt.timing_summary("".join(lines))


def test_a_not_met_verdict_over_clean_numbers_is_unreadable():
    with pytest.raises(vt.TimingReportError, match="disagrees with the numbers: none"):
        vt.timing_summary(MET.replace(vt.MET, vt.NOT_MET))


@pytest.mark.parametrize(
    "mangle, message",
    [
        (lambda t: t.replace("| Design Timing Summary", "| Design Timing Overview"), "0 'Design Timing Summary'"),
        (lambda t: t + t[t.index("\n| Design Timing Summary") :], "2 'Design Timing Summary'"),
        (lambda t: t.replace("WHS(ns)", "WHS"), "unexpected Design Timing Summary columns"),
        (lambda t: t.replace("      0.672", "      NA"), r"WNS\(ns\) is 'NA', not a number"),
        (lambda t: t.replace("     10304", ""), "has 11 values, not 12"),
        (lambda t: t.replace(vt.MET, "There are no user specified timing constraints."), "no verdict"),
        (lambda t: t.replace(vt.MET, ""), "does not start as Vivado writes it"),
    ],
    ids=["no-section", "two-sections", "column", "not-a-number", "short-row", "no-constraints", "no-verdict"],
)
def test_a_report_not_as_vivado_writes_it_is_never_a_pass(mangle, message):
    with pytest.raises(vt.TimingReportError, match=message):
        vt.timing_summary(mangle(MET))


def test_check_timing_passes_a_met_report_and_stops_a_missed_one(tmp_path):
    (tmp_path / "sqrl_acorn_timing.rpt").write_text(MET)
    assert vt.check_timing(tmp_path, "sqrl_acorn")["wns"] == 0.672
    (tmp_path / "sqrl_acorn_timing.rpt").write_text(MISSED)
    with pytest.raises(SystemExit, match=r"sqrl_acorn: misses timing \(.*sqrl_acorn_timing.rpt\): WPWS -0.019 ns"):
        vt.check_timing(tmp_path, "sqrl_acorn")


def test_check_timing_stops_a_build_without_a_report(tmp_path):
    with pytest.raises(SystemExit, match=r"sqrl_acorn: cannot tell whether timing was met: .* is missing"):
        vt.check_timing(tmp_path, "sqrl_acorn")


def test_the_acorn_pcie_build_runs_the_check_after_a_vivado_build():
    text = (_ROOT / "designs" / "acorn-pcie" / "gateware" / "acorn_pcie_soc.py").read_text()
    start = text.index('    if args.build and args.toolchain == "vivado":')
    block = text[start : text.index("    if args.driver:", start)]
    assert "check_timing(builder.gateware_dir, soc.platform.name)" in block


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "NaN", "Infinity"])
@pytest.mark.parametrize("column, title", [(0, "WNS"), (4, "WHS"), (9, "TPWS")], ids=["wns", "whs", "tpws"])
def test_a_slack_that_is_not_finite_is_unreadable_never_a_pass(column, title, value):
    """float() reads these, and a nan is not below zero: before this check a nan WNS under "met" passed."""
    lines, row = _row(MET)
    cells = lines[row].split()
    cells[column] = value
    lines[row] = "      " + "  ".join(cells) + "\n"
    with pytest.raises(vt.TimingReportError, match=rf"{title}\(ns\) is '{value}', not a finite number"):
        vt.timing_summary("".join(lines))
