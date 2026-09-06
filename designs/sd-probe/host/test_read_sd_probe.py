"""Tests for the pure frame-parsing logic in read_sd_probe.py."""

import importlib.util
import pathlib

_MOD = pathlib.Path(__file__).with_name("read_sd_probe.py")
_spec = importlib.util.spec_from_file_location("read_sd_probe", _MOD)
rp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rp)


def _frame(clk, cmd, d0, d1, d2, d3, levels):
    return bytes([0x55, 0xAA, clk, cmd, d0, d1, d2, d3, levels])


def test_parse_one_frame():
    f = rp.parse_frames(_frame(10, 20, 1, 2, 3, 4, 0x1F))
    assert len(f) == 1
    assert f[0] == {"clk": 10, "cmd": 20, "d0": 1, "d1": 2, "d2": 3, "d3": 4, "levels": 0x1F}


def test_sync_past_leading_garbage_and_mid_frame_start():
    stream = b"\x00\xff\x12" + _frame(9, 8, 7, 6, 5, 4, 0x00) + b"\x55"  # trailing partial
    f = rp.parse_frames(stream)
    assert len(f) == 1
    assert f[0]["clk"] == 9 and f[0]["cmd"] == 8


def test_multiple_frames_returned_in_order():
    stream = _frame(1, 0, 0, 0, 0, 0, 0) + _frame(2, 0, 0, 0, 0, 0, 0)
    f = rp.parse_frames(stream)
    assert [x["clk"] for x in f] == [1, 2]


def test_marker_bytes_inside_payload_do_not_desync_next_frame():
    # A payload byte can be 0x55; the parser must not treat it as a marker and
    # must still find the real next frame.
    stream = _frame(0x55, 0xAA, 0x55, 0, 0, 0, 0x55) + _frame(3, 0, 0, 0, 0, 0, 0)
    f = rp.parse_frames(stream)
    assert f[-1]["clk"] == 3


# -- verdict ---------------------------------------------------------------------

LINES = {"clk": "SD_CLK", "cmd": "SD_CMD", "d0": "SD_DAT0", "d1": "SD_DAT1", "d2": "SD_DAT2", "d3": "SD_DAT3"}


def test_activity_score_sums_bus_line_edge_counts():
    fr = {"clk": 40, "cmd": 12, "d0": 5, "d1": 0, "d2": 0, "d3": 3, "levels": 0x3F}
    assert rp.activity_score(fr) == 40 + 12 + 5 + 0 + 0 + 3


def test_summarise_marks_only_the_active_board():
    per_host = {
        "p10": [{"clk": 0, "cmd": 0, "d0": 0, "d1": 0, "d2": 0, "d3": 0, "levels": 0x3F}],
        "p12": [{"clk": 0, "cmd": 0, "d0": 0, "d1": 0, "d2": 0, "d3": 0, "levels": 0x3F}],
        "p14": [{"clk": 55, "cmd": 30, "d0": 10, "d1": 2, "d2": 1, "d3": 8, "levels": 0x2A}],
    }
    verdict = rp.summarise(per_host)
    assert verdict["active"] == ["p14"]
    assert verdict["quiet"] == ["p10", "p12"]
    assert verdict["scores"]["p14"] > verdict["scores"]["p10"]


def test_summarise_no_activity_anywhere():
    per_host = {h: [{"clk": 0, "cmd": 0, "d0": 0, "d1": 0, "d2": 0, "d3": 0, "levels": 0x3F}] for h in ("p10", "p12")}
    verdict = rp.summarise(per_host)
    assert verdict["active"] == []
    assert verdict["quiet"] == ["p10", "p12"]


def test_summarise_uses_the_max_frame_per_host():
    # A host is "active" if ANY captured frame shows activity (the driver may be bursty).
    per_host = {
        "p10": [
            {"clk": 0, "cmd": 0, "d0": 0, "d1": 0, "d2": 0, "d3": 0, "levels": 0x3F},
            {"clk": 33, "cmd": 4, "d0": 0, "d1": 0, "d2": 0, "d3": 0, "levels": 0x3F},
        ],
    }
    verdict = rp.summarise(per_host)
    assert verdict["active"] == ["p10"]
    assert verdict["scores"]["p10"] == 37
