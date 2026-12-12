"""Tests for the pure parsing/verdict logic in trace_hdmi_loopback.py.

The serial reading needs real hardware, but everything after the bytes
arrive (scan parsing, label decoding, wiring verdict) must be correct
without it: a mis-cabled or unprogrammed board must never score PASS.
"""

import importlib.util
import pathlib

import pytest

# Import the host script directly by path (it lives in a hyphenated design
# directory that isn't a Python package).
_MOD_PATH = pathlib.Path(__file__).with_name("trace_hdmi_loopback.py")
_spec = importlib.util.spec_from_file_location("trace_hdmi_loopback", _MOD_PATH)
tr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tr)


def _scan(windows, hpd="U17=1 U18=1 V17=0"):
    """Build the serial text one FPGA scan produces.

    *windows* maps (input_ball, polarity) -> raw forwarded text. Windows not
    listed are emitted empty (an idle line forwards nothing).
    """
    text = "\r\n#HDMI-LOOP netv2 v1\r\n#HPD " + hpd + "\r\n"
    for ball in tr.INPUT_ORDER:
        for pol in "+-":
            text += ball + pol + ":" + windows.get((ball, pol), "") + "\r\n"
    text += "#END\r\n"
    return text


# -- parse_scan ----------------------------------------------------------------


def test_parse_scan_extracts_hpd_and_windows():
    text = _scan({("L19", "+"): "W19\r\nW19\r\n", ("K21", "-"): "9\r\nW21\r\nW2"})
    scan = tr.parse_scan(text)
    assert scan is not None
    assert scan.hpd == {"U17": 1, "U18": 1, "V17": 0}
    assert scan.windows[("L19", "+")] == "W19\r\nW19\r\n"
    assert scan.windows[("K21", "-")] == "9\r\nW21\r\nW2"
    assert scan.windows[("K21", "+")] == ""
    assert len(scan.windows) == 2 * len(tr.INPUT_ORDER)


def test_parse_scan_ignores_partial_scan_before_banner():
    # Serial capture typically starts mid-scan; only the complete scan counts.
    partial = "AB21-:garbage\r\n#END\r\n"
    scan = tr.parse_scan(partial + _scan({("L19", "+"): "W19\r\n"}))
    assert scan is not None
    assert scan.windows[("AB21", "-")] == ""
    assert scan.windows[("L19", "+")] == "W19\r\n"


def test_parse_scan_returns_none_without_end_marker():
    assert tr.parse_scan(_scan({}).replace("#END\r\n", "")) is None
    assert tr.parse_scan("") is None


def test_parse_scan_forwarded_text_may_contain_newlines_and_prefix_lookalikes():
    # Forwarded text carries the label's own "\r\n" and may be cut anywhere;
    # a cut label like "W1" must not confuse the window splitter.
    text = _scan({("J20", "+"): "W1\r\n\r\nU20\r\nU20\r\nU2"})
    scan = tr.parse_scan(text)
    assert scan.windows[("J20", "+")] == "W1\r\n\r\nU20\r\nU20\r\nU2"
    assert scan.windows[("J20", "-")] == ""


# -- decode_window -------------------------------------------------------------


def test_decode_window_returns_repeated_output_ball():
    assert tr.decode_window("9\r\nW19\r\nW19\r\nW1") == "W19"


def test_decode_window_rejects_non_output_names_and_noise():
    assert tr.decode_window("") is None
    assert tr.decode_window("\x00\xff\x00") is None
    # L19 is an input ball; it must never be reported as a received label.
    assert tr.decode_window("L19\r\nL19\r\n") is None


def test_decode_window_needs_two_consistent_labels():
    # A single hit could be a glitch lining up with a name; require 2.
    assert tr.decode_window("xxW19\r\nyy") is None
    assert tr.decode_window("W19\r\nW19") == "W19"


# -- build_mapping -------------------------------------------------------------


def test_build_mapping_records_label_and_polarity_per_input():
    scan = tr.parse_scan(_scan({("L19", "+"): "W19\r\nW19\r\n", ("K21", "-"): "W21\r\nW21\r\n"}))
    mapping = tr.build_mapping(scan)
    assert mapping["L19"] == ("W19", "+")
    assert mapping["K21"] == ("W21", "-")
    assert mapping["J20"] is None


def test_build_mapping_both_polarities_decoding_is_a_conflict():
    scan = tr.parse_scan(_scan({("L19", "+"): "W19\r\nW19\r\n", ("L19", "-"): "W21\r\nW21\r\n"}))
    mapping = tr.build_mapping(scan)
    assert mapping["L19"] == ("W19/W21", "?")


# -- expected_polarity ---------------------------------------------------------


def test_expected_polarity_follows_platform_inverted_flags():
    # hdmi_out 0 clk (W19, Inverted) -> hdmi_in 0 clk (L19, Inverted): straight.
    assert tr.expected_polarity("W19", "L19") == "+"
    # hdmi_out 0 data0 (W21, not inverted) -> hdmi_in 0 data0 (K21, Inverted).
    assert tr.expected_polarity("W21", "K21") == "-"
    # hdmi_out 1 data0 (E22, Inverted) -> hdmi_in 1 data0 (AA18, not inverted).
    assert tr.expected_polarity("E22", "AA18") == "-"
    # hdmi_out 1 clk (G21, Inverted) -> hdmi_in 1 clk (Y18, Inverted).
    assert tr.expected_polarity("G21", "Y18") == "+"


# -- summarise / evaluate -------------------------------------------------------

OUT0_TO_IN0 = {
    "L19": ("W19", "+"), "K21": ("W21", "-"), "J20": ("U20", "-"), "J22": ("T21", "-"),
}
OUT1_TO_IN1 = {
    "Y18": ("G21", "+"), "AA18": ("E22", "-"), "AA19": ("C22", "+"), "AB21": ("B21", "+"),
}


def _full(*parts):
    mapping = dict.fromkeys(tr.INPUT_ORDER)
    for p in parts:
        mapping.update(p)
    return mapping


def test_summarise_reports_complete_straight_connection():
    conns = tr.summarise(_full(OUT0_TO_IN0))
    assert len(conns) == 1
    c = conns[0]
    assert c.out_connector == "hdmi_out 0"
    assert c.in_connector == "hdmi_in 0"
    assert c.pairs == 4
    assert c.complete is True
    assert c.channels_straight is True
    assert c.polarity_ok is True


def test_summarise_flags_wrong_polarity():
    bad = dict(OUT0_TO_IN0)
    bad["K21"] = ("W21", "+")  # platform flags say this pair should be '-'
    c = tr.summarise(_full(bad))[0]
    assert c.complete is True
    assert c.polarity_ok is False


def test_summarise_flags_crossed_channels():
    crossed = dict(OUT0_TO_IN0)
    crossed["K21"], crossed["J20"] = ("U20", "-"), ("W21", "-")
    c = tr.summarise(_full(crossed))[0]
    assert c.complete is True
    assert c.channels_straight is False


def test_summarise_incomplete_connection():
    three = dict(OUT0_TO_IN0)
    three["J22"] = None
    c = tr.summarise(_full(three))[0]
    assert c.pairs == 3
    assert c.complete is False


def test_evaluate_fails_with_no_connection():
    ok, conns = tr.evaluate(_full(), ["out0:in0"])
    assert ok is False
    assert conns == []


def test_evaluate_fails_on_incomplete_or_bad_polarity():
    three = dict(OUT0_TO_IN0)
    three["J22"] = None
    assert tr.evaluate(_full(three), ["out0:in0"])[0] is False
    bad = dict(OUT0_TO_IN0)
    bad["K21"] = ("W21", "+")
    assert tr.evaluate(_full(bad), ["out0:in0"])[0] is False


def test_evaluate_expect_must_match_exactly():
    both = _full(OUT0_TO_IN0, OUT1_TO_IN1)
    assert tr.evaluate(both, expect=["out0:in0", "out1:in1"])[0] is True
    assert tr.evaluate(both, expect=["out0:in0"])[0] is False  # extra connection
    assert tr.evaluate(_full(OUT0_TO_IN0), expect=["out0:in1"])[0] is False
    assert tr.evaluate(_full(OUT0_TO_IN0), expect=["out0:in0", "out1:in1"])[0] is False


def test_connector_names_and_channels_cover_all_pairs():
    assert set(tr.INPUT_ORDER) == set(tr.INPUT_PAIRS)
    assert len(tr.OUTPUT_PAIRS) == 8
    assert {c for c, _ch, _inv in tr.OUTPUT_PAIRS.values()} == {"hdmi_out 0", "hdmi_out 1"}
    assert {c for c, _ch, _inv in tr.INPUT_PAIRS.values()} == {"hdmi_in 0", "hdmi_in 1"}
    for table in (tr.OUTPUT_PAIRS, tr.INPUT_PAIRS):
        for conn in {c for c, _ch, _inv in table.values()}:
            chans = [ch for c, ch, _inv in table.values() if c == conn]
            assert sorted(chans) == ["clk", "data0", "data1", "data2"]


def test_parse_scan_uses_last_complete_scan_not_trailing_partial_one():
    # The capture usually ends inside the next scan; the complete one before
    # it must be used, not the partial tail after the last banner.
    complete = _scan({("L19", "+"): "W19\r\nW19\r\n"})
    partial_tail = "\r\n#HDMI-LOOP netv2 v1\r\n#HPD U17=1 U18=1 V17=0\r\nL19+:9\r\nW19\r\nW1"
    scan = tr.parse_scan(complete + partial_tail)
    assert scan is not None
    assert scan.windows[("L19", "+")] == "W19\r\nW19\r\n"


def test_decode_window_accepts_label_cut_after_carriage_return():
    # The forwarder can stop between the "\r" and the "\n"; the "\r" alone is
    # enough to show the name was terminated, unlike "xxW19" run into noise.
    assert tr.decode_window("\x00U20\r\nU20\r\x00") == "U20"
    assert tr.decode_window("U20xxU20yy") is None


# -- main ----------------------------------------------------------------------


def _main(monkeypatch, text, *argv):
    monkeypatch.setattr(tr, "read_scan", lambda port, timeout: (tr.parse_scan(text), text))
    return tr.main(["--port", "/dev/fake", *argv])


STRAIGHT = {(ball, pol): f"{out}\r\n" * 3 for ball, (out, pol) in OUT0_TO_IN0.items()}


def test_a_verdict_needs_the_cabling_it_is_to_judge(monkeypatch, capsys):
    """Without it, one good cable in the wrong sockets would pass."""
    with pytest.raises(SystemExit) as e:
        _main(monkeypatch, _scan(STRAIGHT))
    assert e.value.code == 2 and "--expect" in capsys.readouterr().err


@pytest.mark.parametrize(("expect", "result", "code"), [
    (["out0:in0"], "RESULT: PASS", 0),
    (["out1:in1"], "RESULT: FAIL", 1),
    (["out0:in0", "out1:in1"], "RESULT: FAIL", 1),
])  # fmt: skip
def test_the_verdict_is_against_the_expected_cabling(monkeypatch, capsys, expect, result, code):
    assert _main(monkeypatch, _scan(STRAIGHT), *(a for e in expect for a in ("--expect", e))) == code
    assert capsys.readouterr().out.strip().endswith(result)


def test_discover_judges_nothing_and_takes_no_expectation(monkeypatch, capsys):
    assert _main(monkeypatch, _scan(STRAIGHT), "--discover") == 0
    assert "not judged" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        _main(monkeypatch, _scan(STRAIGHT), "--discover", "--expect", "out0:in0")


@pytest.mark.parametrize("mode", [["--discover"], ["--expect", "out0:in0"]])
@pytest.mark.parametrize("text", [
    "",
    _scan(STRAIGHT).replace("netv2 v1", "netv2 v2"),
    _scan(STRAIGHT).replace("#HPD", "#H?D"),
    _scan(STRAIGHT, hpd="U17=1 V17=0"),
    _scan(STRAIGHT).replace("J20-:", "J2?-:"),
])  # fmt: skip
def test_a_report_that_is_missing_or_damaged_is_an_error_not_a_verdict(monkeypatch, capsys, text, mode):
    assert _main(monkeypatch, text, *mode) == 2
    assert capsys.readouterr().out.strip().endswith("RESULT: ERROR")


# -- read_scan (serial handling) ------------------------------------------------


class _FakeSerial:
    """Stands in for pyserial: garbage until the baud rate is re-applied.

    Models the RPi UART quirk seen on rpi5-netv2: the first open at 1200
    baud sometimes keeps a stale rate and yields framing garbage until the
    rate is set again.
    """

    instances = []  # noqa: RUF012 -- test bookkeeping

    def __init__(self, port, baudrate=9600, timeout=None):
        self.port = port
        self.baud_history = [baudrate]
        self.timeout = timeout
        self.good = b"\r\n#HDMI-LOOP netv2 v1\r\n#HPD U17=1 U18=1 V17=1\r\n"
        for ball in tr.INPUT_ORDER:
            self.good += (ball + "+:\r\n" + ball + "-:\x00\r\n").encode()
        self.good += b"#END\r\n"
        self.reads = 0
        _FakeSerial.instances.append(self)

    @property
    def baudrate(self):
        return self.baud_history[-1]

    @baudrate.setter
    def baudrate(self, value):
        self.baud_history.append(value)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def reset_input_buffer(self):
        pass

    def read(self, n):
        self.reads += 1
        # Stale rate until 1200 has been applied at least twice after open.
        if self.baud_history.count(1200) < 2:
            return b"\x00" * 8
        chunk, self.good = self.good[:n], self.good[n:]
        return chunk


def test_read_scan_reapplies_baud_when_only_garbage_arrives(monkeypatch):
    _FakeSerial.instances.clear()
    monkeypatch.setattr(tr, "_serial_class", lambda: _FakeSerial)
    scan, text = tr.read_scan("/dev/fake", timeout=3.0)
    assert scan is not None
    ser = _FakeSerial.instances[0]
    # Opened at another rate, switched to 1200, and re-applied after garbage.
    assert ser.baud_history[0] != 1200
    assert ser.baud_history.count(1200) >= 2
    assert "#END" in text
