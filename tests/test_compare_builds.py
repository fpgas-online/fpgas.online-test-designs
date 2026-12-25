"""scripts/compare_builds.py says two builds are the same only when everything it compares matches (#471)."""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import compare_builds  # noqa: E402

LOG = """\
   Number of cells:               9503
Info: Max frequency for clock 'crg_clkout_buf0': 76.92 MHz (FAIL at 80.00 MHz)
constrain_openxc7_clocks: timing not met with nextpnr seed 1, trying seed 2
Info: Max frequency for clock 'crg_clkout_buf0': {fmax} MHz (PASS at 80.00 MHz)
"""


SYNC = bytes.fromhex("AA995566")


def bitstream(data=b"frames", stamp=b"2026/12/25 13:56:22"):
    """A .bit file: a header with the time xc7frames2bit wrote in it, then the sync word and the data."""
    return b"\x00\x09header c" + stamp + b"\xff\xff" + SYNC + data


BIT = bitstream()


def make_build(root, name, *, rc=0, fmax="81.51", netlist="n", routed="r", bios=b"bios", bit=BIT, verilog="v"):
    d = root / name
    (d / "out" / "gateware").mkdir(parents=True)
    (d / "out" / "software" / "bios").mkdir(parents=True)
    (d / "rc").write_text(f"{rc}\n")
    (d / "build.log").write_text(LOG.format(fmax=fmax))
    (d / "out" / "gateware" / "top.json").write_text(netlist)
    if routed is not None:
        (d / "out" / "gateware" / "top_routed.json").write_text(routed)
    (d / "out" / "gateware" / "top.v").write_text(verilog)
    if bios is not None:
        (d / "out" / "software" / "bios" / "bios.bin").write_bytes(bios)
    if bit is not None:
        (d / "out" / "gateware" / "top.bit").write_bytes(bit)
    return d


def run(a, b):
    return compare_builds.main([str(a), str(b)])


def test_identical_builds_are_the_same(tmp_path):
    assert run(make_build(tmp_path, "a"), make_build(tmp_path, "b")) == 0


def test_the_verilog_alone_differing_still_counts_as_the_same(tmp_path):
    # The Verilog carries LiteX's "generated on" comment, which nothing reads.
    assert run(make_build(tmp_path, "a", verilog="v1"), make_build(tmp_path, "b", verilog="v2")) == 0


@pytest.mark.parametrize(
    "change",
    [
        {"rc": 1, "bit": None, "routed": None},
        {"fmax": "85.14"},
        {"netlist": "other"},
        {"bios": b"other"},
        {"bit": bitstream(data=b"other")},
        {"routed": "other"},
    ],
)
def test_any_compared_difference_makes_them_different(tmp_path, change):
    assert run(make_build(tmp_path, "a"), make_build(tmp_path, "b", **change)) == 1


def test_two_builds_failing_the_same_way_are_the_same(tmp_path, capsys):
    a = make_build(tmp_path, "a", rc=1, bit=None, routed=None)
    b = make_build(tmp_path, "b", rc=1, bit=None, routed=None)
    assert run(a, b) == 0
    assert "reproducibly failing" in capsys.readouterr().out


def test_a_design_without_a_bios_is_compared_without_one(tmp_path):
    assert run(make_build(tmp_path, "a", bios=None), make_build(tmp_path, "b", bios=None)) == 0


def test_a_successful_build_without_a_bitstream_is_an_error(tmp_path, capsys):
    assert run(make_build(tmp_path, "a", bit=None), make_build(tmp_path, "b")) == 2
    assert "no gateware/*.bit" in capsys.readouterr().err


def test_a_log_without_yosys_output_is_an_error(tmp_path):
    a = make_build(tmp_path, "a")
    (a / "build.log").write_text("nothing ran\n")
    assert run(a, make_build(tmp_path, "b")) == 2


def test_a_missing_build_directory_is_an_error(tmp_path):
    assert run(tmp_path / "missing", make_build(tmp_path, "b")) == 2


def test_the_dated_header_of_the_bitstream_is_not_compared(tmp_path):
    # xc7frames2bit writes the time of the build into the header; the configuration data after the sync word is
    # what must match.
    a = make_build(tmp_path, "a", bit=bitstream(stamp=b"2026/12/25 13:56:22"))
    b = make_build(tmp_path, "b", bit=bitstream(stamp=b"2026/12/25 14:01:19"))
    assert run(a, b) == 0


def test_a_bitstream_without_a_sync_word_is_an_error(tmp_path, capsys):
    assert run(make_build(tmp_path, "a", bit=b"no sync"), make_build(tmp_path, "b")) == 2
    assert "no sync word" in capsys.readouterr().err


def test_a_successful_build_without_a_routed_design_is_an_error(tmp_path, capsys):
    assert run(make_build(tmp_path, "a", routed=None), make_build(tmp_path, "b")) == 2
    assert "_routed.json" in capsys.readouterr().err


def test_two_netlists_are_an_error(tmp_path):
    a = make_build(tmp_path, "a")
    (a / "out" / "gateware" / "other.json").write_text("n")
    assert run(a, make_build(tmp_path, "b")) == 2
