"""Tests for the board-validation logic in identify_pmod_pins.py.

These cover the pure expected-vs-decoded comparison used by `--board` mode.
The GPIO bit-bang reading needs real hardware (and libgpiod), but the
wiring-verdict logic must be correct without either — a miswired or
unprogrammed board must never be scored PASS.
"""

import importlib.util
import pathlib
import subprocess
import sys

import pytest

# Import the host script directly by path (it lives in a hyphenated design
# directory that isn't a Python package). The module guards `import gpiod`,
# so this works on a dev machine with no libgpiod present.
_MOD_PATH = pathlib.Path(__file__).with_name("identify_pmod_pins.py")
_spec = importlib.util.spec_from_file_location("identify_pmod_pins", _MOD_PATH)
ident = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ident)


# Canonical fleet wiring (docs/hardware/acorn-pinmap.md, revised 2026-09-03):
# FPGA TX K2 -> Pi RXD0 (GPIO15), FPGA RX J2 <- Pi TXD0 (GPIO14),
# J5 -> GPIO3, H5 -> GPIO4.
CANONICAL = {15: "K2", 14: "J2", 3: "J5", 4: "H5"}


def test_acorn_board_map_matches_p2_header():
    pins = {gpio: ball for gpio, ball, _label in ident.BOARDS["acorn"]["pins"]}
    assert pins == CANONICAL


def test_evaluate_all_correct_passes():
    all_ok, rows = ident.evaluate_board("acorn", dict(CANONICAL))
    assert all_ok is True
    assert all(r["ok"] for r in rows)
    assert len(rows) == 4


def test_evaluate_one_miswired_fails():
    # Serial pair swapped (K2 on GPIO14, J2 on GPIO15) -> both wrong -> FAIL.
    decoded = {15: "J2", 14: "K2", 3: "J5", 4: "H5"}
    all_ok, rows = ident.evaluate_board("acorn", decoded)
    assert all_ok is False
    bad = {r["gpio"] for r in rows if not r["ok"]}
    assert bad == {14, 15}


def test_evaluate_p47_reversed_connector_fails_all_four():
    # pi-sw2-p47 on 2026-08-31: both pairs transposed.
    decoded = {14: "K2", 15: "J2", 3: "H5", 4: "J5"}
    all_ok, rows = ident.evaluate_board("acorn", decoded)
    assert all_ok is False
    assert {r["gpio"] for r in rows if not r["ok"]} == {3, 4, 14, 15}


def test_evaluate_missing_signal_fails():
    # GPIO4 reads nothing (None) -> that pin fails, overall FAIL.
    decoded = {15: "K2", 14: "J2", 3: "J5", 4: None}
    all_ok, rows = ident.evaluate_board("acorn", decoded)
    assert all_ok is False
    failed = [r for r in rows if not r["ok"]]
    assert len(failed) == 1 and failed[0]["gpio"] == 4
    assert failed[0]["got"] is None


def test_evaluate_garbled_decode_fails():
    # A "?"-prefixed garbled decode must not be treated as a match.
    decoded = {15: "K2", 14: "J2", 3: "?Jx", 4: "H5"}
    all_ok, rows = ident.evaluate_board("acorn", decoded)
    assert all_ok is False
    failed = [r for r in rows if not r["ok"]]
    assert len(failed) == 1 and failed[0]["gpio"] == 3


def test_evaluate_unprogrammed_board_all_none_fails():
    # No bitstream loaded -> every pin silent -> FAIL, not a false PASS.
    all_ok, rows = ident.evaluate_board("acorn", {})
    assert all_ok is False
    assert all(r["got"] is None and not r["ok"] for r in rows)


# -- Edge-timestamp UART decoder ------------------------------------------------

BIT_NS = int(1e9 / 1200)


def _edges_for(text, start_ns=1_000_000, baud_bit_ns=BIT_NS):
    """Synthesise (level, timestamp_ns) edge events for 8N1 frames of *text*,
    idle-high, back to back, exactly as gpiomon would report them."""
    bits = []
    for ch in text.encode():
        bits += [0] + [(ch >> k) & 1 for k in range(8)] + [1]
    events = []
    level = 1
    t = start_ns
    for b in bits:
        if b != level:
            events.append((b, t))
            level = b
        t += baud_bit_ns
    return events


def test_decode_edges_recovers_clean_frames():
    events = _edges_for("J5\r\nJ5\r\n")
    frames = ident.decode_edges(events, baud=1200)
    assert [b for b, _ok in frames] == list(b"J5\r\nJ5\r\n")
    assert all(ok for _b, ok in frames)


def test_decode_edges_tolerates_baud_error_and_jitter():
    # 2% slow transmitter plus +-40 us of edge jitter must still decode.
    import random
    rnd = random.Random(1)
    events = [(lvl, t + rnd.randint(-40_000, 40_000)) for lvl, t in
              _edges_for("K2\r\n" * 3, baud_bit_ns=int(BIT_NS * 1.02))]
    frames = ident.decode_edges(events, baud=1200)
    assert [b for b, _ok in frames] == list(b"K2\r\n" * 3)


def test_decode_edges_resyncs_from_any_capture_phase():
    # A capture can start on any edge of the periodic "XX\r\n" stream. From
    # every possible starting edge the decoder must lock onto the real start
    # bits, not alias onto a wrong falling edge for the whole capture (which
    # is what happened on pi-sw2-p46 GPIO3: a stable 4-byte garbage pattern
    # with no newline ever decoded).
    full = _edges_for("J5\r\n" * 6)
    for drop in range(0, 12):
        frames = ident.decode_edges(full[drop:], baud=1200)
        text = bytes(b for b, ok in frames if ok)
        assert b"J5\r\nJ5\r\nJ5\r\n" in text, f"drop={drop}: {text!r}"


def test_labels_from_frames_votes_on_valid_labels():
    frames = [(b, True) for b in b"\xabJ5\r\nJ5\r\nJ5\r\n"]
    assert ident.label_from_frames(frames) == "J5"


def test_labels_from_frames_returns_garbled_marker_without_valid_label():
    frames = [(b, True) for b in b"\xab\xd6\x0a\xab\xd6\x0a"]
    got = ident.label_from_frames(frames)
    assert got is not None and got.startswith("?")


def test_labels_from_frames_none_when_silent():
    assert ident.label_from_frames([]) is None


# -- main(): --board versus an explicit pin selection -----------------------------


def _main(monkeypatch, argv, decoded):
    scanned = []
    monkeypatch.setattr(ident.sys, "argv", ["identify_pmod_pins.py", *argv])
    monkeypatch.setattr(ident, "release_kernel_gpio_drivers", lambda: None)
    monkeypatch.setattr(ident, "detect_gpio_chip", lambda: "/dev/gpiochip0")
    monkeypatch.setattr(ident, "alt_functions", lambda gpios: {})
    def scan(gpios, chip, shared=(), shared_s=0, names=()):
        scanned.extend(gpios)
        return dict(decoded)

    monkeypatch.setattr(ident, "scan_gpios", scan)
    try:
        ident.main()
        code = 0
    except SystemExit as e:
        code = e.code
    return code, scanned


class _Run:
    """subprocess.run for pinctrl: `get` answers as pi-sw1-p10 did (2026-09-30); `set` is recorded."""

    GET = ("14: a0    -- | hi // GPIO14 = TXD0\n15: a0    -- | hi // GPIO15 = RXD0\n"
           " 8: ip    pu | hi // GPIO8 = input\n 2: a0    pu | hi // GPIO2 = SDA1\n")  # fmt: skip

    def __init__(self):
        self.sets = []

    def __call__(self, argv, **kw):
        if argv[1] == "set":
            self.sets.append(argv[2:])
        return type("R", (), {"stdout": self.GET if argv[1] == "get" else "", "returncode": 0})()


def test_the_scan_puts_back_only_the_functions_that_listen(capsys):
    """The pin-ID design still drives every scanned pin, so TXD0 and SDA1 would drive against it (#308): they stay
    inputs, and the reader is told how to give them back after the FPGA is reset. RXD0 only listens."""
    run = _Run()
    functions = ident.alt_functions([14, 15, 8, 2], run=run)
    # GPIO8 was a plain input: nothing to put back
    assert functions == {14: ("a0", "TXD0"), 15: ("a0", "RXD0"), 2: ("a0", "SDA1")}
    ident.restore_alt_functions(functions, run=run)
    assert run.sets == [["15", "a0"]]
    out = capsys.readouterr().out
    for gpio in (2, 14):
        assert f"GPIO{gpio} left an input" in out and f"pinctrl set {gpio} a0" in out


def test_an_spi_slaves_miso_drives_and_is_not_put_back():
    class Slave(_Run):
        GET = "19: a3    pn | lo // GPIO19 = I2CSL_MISO\n9: a0    pn | lo // GPIO9 = SPI0_MISO\n"

    run = Slave()
    ident.restore_alt_functions(ident.alt_functions([19, 9], run=run), run=run)
    assert run.sets == [["9", "a0"]]  # the SPI master's MISO listens; the slave's MISO drives


def test_a_function_whose_name_cannot_be_read_is_not_put_back(capsys):
    class Unnamed(_Run):
        GET = "14: a4    pn | hi\n"  # an older pinctrl prints no "// GPIO14 = …" name

    run = Unnamed()
    ident.restore_alt_functions(ident.alt_functions([14], run=run), run=run)
    assert run.sets == []  # it might drive the pin: not knowing is not safe
    assert "pinctrl set 14 a4" in capsys.readouterr().out


def test_a_pinctrl_that_hangs_ends_and_the_pin_is_named(capsys):
    def hangs(argv, timeout, **kw):
        raise subprocess.TimeoutExpired(argv, timeout)

    ident.restore_alt_functions({15: ("a0", "RXD0")}, run=hangs)
    assert "Not put back: GPIO15 could not be set to a0" in capsys.readouterr().out


def test_no_pinctrl_means_nothing_to_restore():
    def missing(argv, **kw):
        raise FileNotFoundError("pinctrl")

    assert ident.alt_functions([14, 15], run=missing) == {}


def test_board_mode_fails_a_miswired_board(monkeypatch):
    code, scanned = _main(monkeypatch, ["--board", "tt"], {8: "13"})
    listed = [gpio for gpio, _b, _l in ident.BOARDS["tt"]["pins"]]
    assert code == 1 and scanned == list(dict.fromkeys(listed)) and len(scanned) == 21  # each GPIO scanned once


def test_an_explicit_hat_port_after_board_is_a_discovery_scan(monkeypatch):
    """fpgas-<board>-debug test wiring -- --hat-port JA appends to the boot check's --board arguments."""
    code, scanned = _main(monkeypatch, ["--board", "arty", "--hat-port", "JA"], {8: "G13"})
    assert scanned == ident.PMOD_HAT_PORTS["JA"] and code in (0, None)


# -- iCE40 pin numbers, and the Arty / TT HAT maps -------------------------------


def test_ice40_package_pin_numbers_are_valid_labels():
    """The TT FPGA and Fomu designs send "13", "45", ...: all TT pins used to read as garbled."""
    frames = [(b, True) for b in b"13\r\n13\r\n13\r\n"]
    assert ident.label_from_frames(frames) == "13"
    assert ident.is_valid_label("2") and ident.is_valid_label("48")
    assert not ident.is_valid_label("0") and not ident.is_valid_label("100")


def test_the_arty_check_covers_all_24_wires_and_listens_to_each_for_a_whole_cycle():
    """#272: Arty JA.2-4 and JB.2-4 end on GPIO10, 9 and 11; each Pmod sends in a turn of its own."""
    pins = ident.BOARDS["arty"]["pins"]
    assert len(pins) == 24 == ident.BOARDS["arty"]["wires"] == len({ball for _gpio, ball, _label in pins})
    by_gpio = {}
    for gpio, ball, _label in pins:
        by_gpio.setdefault(gpio, []).append(ball)
    two = {g: v for g, v in by_gpio.items() if len(v) > 1}
    assert two == {10: ["B11", "E16"], 9: ["A11", "D15"], 11: ["D12", "C15"]}
    assert ident.coverage("arty") == "All 24 signal wires of this cabling are tested."
    turns, listen_s = ident.board_turns("arty")
    assert turns == {gpio for port in ident.PMOD_HAT_PORTS.values() for gpio in port} and listen_s == 2.0
    assert ident.board_turns("tt") == ({9, 10, 11}, ident.SHARED_CAPTURE_SECONDS)
    assert ident.board_turns("acorn")[0] == set()


def test_the_tt_check_covers_all_24_wires_with_two_wires_on_each_shared_gpio():
    """#142: ui_in[1..3] (JA.2-4) and uio[1..3] (JB.2-4) end on GPIO10, 9 and 11; each wire has its own row."""
    pins = ident.BOARDS["tt"]["pins"]
    assert len(pins) == 24 == ident.BOARDS["tt"]["wires"]
    assert len({ball for _gpio, ball, _label in pins}) == 24  # 24 different FPGA pins
    by_gpio = {}
    for gpio, ball, label in pins:
        by_gpio.setdefault(gpio, []).append((ball, label))
    assert {g: [ball for ball, _ in v] for g, v in by_gpio.items() if len(v) > 1} == {
        10: ["19", "4"], 9: ["18", "3"], 11: ["21", "6"]}  # fmt: skip
    assert [label for _ball, label in by_gpio[10]] == ["HAT JA.2 <- ui_in[1]", "HAT JB.2 <- uio[1]"]
    assert ident.coverage("tt") == "All 24 signal wires of this cabling are tested."
    assert ident.coverage("acorn") == "All 4 signal wires of this cabling are tested."


TT_SHARED = {10: ("19", "4"), 9: ("18", "3"), 11: ("21", "6")}  # what a good board gives on the shared GPIOs


def _tt_good():
    alone = {gpio: ball for gpio, ball, _label in ident.BOARDS["tt"]["pins"] if gpio not in TT_SHARED}
    return {**alone, **TT_SHARED}


def test_a_wire_on_a_shared_gpio_passes_only_when_its_own_label_is_heard_there():
    all_ok, rows = ident.evaluate_board("tt", _tt_good())
    assert all_ok and len(rows) == 24 and all(r["ok"] for r in rows)
    assert [r["got"] for r in rows if r["gpio"] == 10] == ["19+4", "19+4"]
    # the JB ribbon's wire 2 is open: only ui_in[1] is heard on GPIO10, and only uio[1]'s row fails
    all_ok, rows = ident.evaluate_board("tt", {**_tt_good(), 10: ("19",)})
    assert not all_ok and [r["label"] for r in rows if not r["ok"]] == ["HAT JB.2 <- uio[1]"]
    # JA wires 2 and 3 crossed: ui_in[2]'s label arrives on GPIO10 and ui_in[1]'s on GPIO9
    crossed = {**_tt_good(), 10: ("18", "4"), 9: ("19", "3")}
    all_ok, rows = ident.evaluate_board("tt", crossed)
    assert [r["label"] for r in rows if not r["ok"]] == ["HAT JA.2 <- ui_in[1]", "HAT JA.3 <- ui_in[2]"]
    # silent, or garbled (two senders at once, as the design before #142 gave): both rows fail
    for bad in (None, "?\x93\x12"):
        all_ok, rows = ident.evaluate_board("tt", {**_tt_good(), 11: bad})
        assert [r["gpio"] for r in rows if not r["ok"]] == [11, 11]


def test_the_ja_and_jb_ribbons_swapped_as_a_whole_are_caught_by_their_unshared_wires():
    """On the shared GPIOs the Pi hears the same two numbers whichever ribbon is on which port (the HAT joins
    them: the one miswiring this test cannot tell is JA.n and JB.n swapped, n = 2 to 4). The other five wires
    of each ribbon tell the ribbons apart."""
    good = _tt_good()
    ja, jb = [8, 19, 21, 20, 18], [7, 26, 13, 3, 2]  # HAT JA and JB pins 1, 7, 8, 9, 10
    swapped = {**good, **{a: good[b] for a, b in zip(ja, jb)}, **{b: good[a] for a, b in zip(ja, jb)}}
    all_ok, rows = ident.evaluate_board("tt", swapped)
    assert not all_ok and sorted(r["gpio"] for r in rows if not r["ok"]) == sorted(ja + jb)
    assert all(r["ok"] for r in rows if r["gpio"] in TT_SHARED)  # the limit, stated


def test_a_capture_may_start_and_end_anywhere_in_the_cycle():
    turn_a = _edges_for("19\r\n" * 10)
    turn_b = _edges_for("4\r\n" * 12, start_ns=turn_a[-1][1] + 100_000_000)
    cycle = turn_a + turn_b
    for drop in range(0, 40, 3):
        frames = ident.decode_edges(cycle[drop : len(cycle) - drop // 2], max_start_candidates=24)
        assert ident.labels_from_frames(frames) == ("19", "4"), drop


def test_both_labels_are_heard_when_two_pins_take_turns_and_a_stray_one_is_not():
    """One cycle as pmod_pin_id_tt.py sends it: a dozen "19", silence, a dozen "4", silence."""
    turn_a = _edges_for("19\r\n" * 10)
    turn_b = _edges_for("4\r\n" * 12, start_ns=turn_a[-1][1] + 100_000_000)
    frames = ident.decode_edges(turn_a + turn_b, max_start_candidates=24)
    assert ident.labels_from_frames(frames) == ("19", "4")
    # a capture that starts inside a turn and ends inside the next one
    frames = ident.decode_edges((turn_a + turn_b)[7:-9], max_start_candidates=24)
    assert ident.labels_from_frames(frames) == ("19", "4")
    # a label heard only twice is not a wire: noise, or a capture's ragged ends
    stray = [(b, True) for b in b"19\r\n" * 6 + b"7\r\n" * 2]
    assert ident.labels_from_frames(stray) == ("19",)
    # nothing heard often enough: said as garbled or silent, never as a label
    assert ident.labels_from_frames([(b, True) for b in b"19\r\n" * 2]) == "?19"
    assert ident.labels_from_frames([]) is None


def test_board_mode_listens_longer_on_the_shared_gpios_and_prints_the_coverage(monkeypatch, capsys):
    seen = {}

    def scan(gpios, chip, shared=(), shared_s=0, names=()):
        seen["gpios"], seen["shared"] = list(gpios), set(shared)
        return _tt_good()

    monkeypatch.setattr(ident.sys, "argv", ["identify_pmod_pins.py", "--board", "tt"])
    monkeypatch.setattr(ident, "release_kernel_gpio_drivers", lambda: None)
    monkeypatch.setattr(ident, "detect_gpio_chip", lambda: "/dev/gpiochip0")
    monkeypatch.setattr(ident, "alt_functions", lambda gpios: {})
    monkeypatch.setattr(ident, "scan_gpios", scan)
    try:
        ident.main()
        code = 0
    except SystemExit as e:
        code = e.code
    out = capsys.readouterr().out
    assert code == 0 and seen["shared"] == {9, 10, 11} and len(seen["gpios"]) == 21
    assert "24/24 pins match expected wiring." in out
    assert "All 24 signal wires of this cabling are tested." in out and out.rstrip().endswith("RESULT: PASS")
    assert ident.SHARED_CAPTURE_SECONDS >= 1.0 + 0.25  # a whole cycle of turns and then some


ARTY_SHARED = {10: ("B11", "E16"), 9: ("A11", "D15"), 11: ("C15", "D12")}  # what a good Arty gives there


def _decoded(board):
    """What a good board gives on the GPIOs one wire ends on."""
    return {gpio: ball for gpio, ball, _label in ident.BOARDS[board]["pins"] if gpio not in TT_SHARED}


def _arty_good():
    return {**_decoded("arty"), **ARTY_SHARED}


def test_a_straight_through_arty_passes_and_welland_p12_as_cabled_fails():
    assert ident.evaluate_board("arty", _arty_good())[0]
    # pi-sw2-p12, 2026-09-29: HAT JA <- Arty JC, JB <- Arty JD, JC <- Arty JB; Arty JA not cabled.
    p12 = {8: "V12", 19: "U14", 21: "V14", 20: "T13", 18: "U13", 7: "D4", 26: "E2", 13: "D2", 3: "H2", 2: "G2",
           16: "E15", 14: "E16", 15: "D15", 17: "C15", 4: "J17", 12: "J18", 5: "K15", 6: "J15",
           10: ("D3", "U12"), 9: ("F4", "V10"), 11: ("F3", "V11")}  # fmt: skip
    all_ok, rows = ident.evaluate_board("arty", p12)
    assert not all_ok
    assert not any(r["ok"] for r in rows)


def test_a_tt_cabled_as_the_fleet_passes_and_ja_jc_swapped_fails():
    # pi-sw2-p33/p35/p36, 2026-09-29 and 2026-10-04: ui_in on HAT JA, uio on JB, uo_out on JC.
    welland = {8: "13", 19: "23", 21: "25", 20: "26", 18: "27", 7: "2", 26: "9", 13: "10", 3: "11", 2: "12",
               16: "38", 14: "42", 15: "43", 17: "44", 4: "45", 12: "46", 5: "47", 6: "48"}  # fmt: skip
    assert welland == _decoded("tt")
    assert ident.evaluate_board("tt", {**welland, **TT_SHARED})[0]
    # The JA and JC ribbons swapped (uo_out on JA, ui_in on JC): only uio on JB still matches.
    swapped = {8: "38", 19: "45", 21: "46", 20: "47", 18: "48", 7: "2", 26: "9", 13: "10", 3: "11", 2: "12",
               16: "13", 14: "19", 15: "18", 17: "21", 4: "23", 12: "25", 5: "26", 6: "27"}  # fmt: skip
    # On the shared GPIOs uo_out[1..3] then send all the time, over uio[1..3]'s turns: only uo_out's numbers
    # are heard whole there, and neither ui_in's nor uio's rows match.
    swapped.update({10: ("42",), 9: ("43",), 11: ("44",)})
    all_ok, rows = ident.evaluate_board("tt", swapped)
    assert not all_ok
    assert [r["label"].split(" <- ")[1] for r in rows if r["ok"]] == [f"uio[{i}]" for i in (0, 4, 5, 6, 7)]


# -- the routing line (the boot check's reason when wiring fails) ----------------------------------------------

# The Welland Artys as the boot check read them on 2026-10-04 (data of fpgas.online-test-designs issue #58), with
# what their cabling puts on GPIO10, 9 and 11 since each Arty Pmod has a turn there (#272).
WELLAND_P12 = {8: "V12", 19: "U14", 21: "V14", 20: "T13", 18: "U13", 7: "D4", 26: "E2", 13: "D2", 3: "H2", 2: "G2",
               16: "E15", 14: "E16", 15: "D15", 17: "C15", 4: "J17", 12: "J18", 5: "K15", 6: "J15",
               10: ("D3", "U12"), 9: ("F4", "V10"), 11: ("F3", "V11")}  # fmt: skip
WELLAND_8415 = {8: "V12", 19: "U14", 21: "V14", 20: "T13", 18: None, 7: "E15", 26: "J17", 13: "J18", 3: "K15",
                2: "J15", 16: "D4", 14: "D3", 15: "F4", 17: "F3", 4: "E2", 12: "D2", 5: "H2", 6: "G2",
                10: ("E16", "U12"), 9: ("D15", "V10"), 11: ("C15", "V11")}  # fmt: skip


def test_the_routing_line_names_the_arty_connector_each_hat_connector_reads():
    _ok, rows = ident.evaluate_board("arty", _arty_good())
    assert ident.routing("arty", rows) == "HAT JA reads Arty JA, HAT JB reads Arty JB, HAT JC reads Arty JC"
    _ok, rows = ident.evaluate_board("arty", WELLAND_P12)
    assert ident.routing("arty", rows) == "HAT JA reads Arty JC, HAT JB reads Arty JD, HAT JC reads Arty JB"
    _ok, rows = ident.evaluate_board("arty", WELLAND_8415)
    assert ident.routing("arty", rows) == (
        "HAT JA reads Arty JC, HAT JB reads Arty JB, HAT JC reads Arty JD (no signal on HAT JA.10)")


def test_the_routing_line_names_mixed_unknown_garbled_and_silent_wires():
    mixed = {**_arty_good(), 8: "E15", 19: "W12", 21: "?\x93", 20: None, 18: None}
    _ok, rows = ident.evaluate_board("arty", mixed)
    assert ident.routing("arty", rows) == (
        "HAT JA reads Arty JA and Arty JB and W12 and garbled, HAT JB reads Arty JB, HAT JC reads Arty JC "
        "(no signal on HAT JA.9, HAT JA.10)")
    _ok, rows = ident.evaluate_board("arty", {})
    nothing = "HAT JA reads nothing, HAT JB reads nothing, HAT JC reads nothing (no signal on"
    assert ident.routing("arty", rows).startswith(nothing)


def test_the_routing_line_for_the_tt_counts_a_shared_gpio_as_each_wire_heard_alone():
    _ok, rows = ident.evaluate_board("tt", _tt_good())
    assert ident.routing("tt", rows) == "HAT JA reads ui_in, HAT JB reads uio, HAT JC reads uo_out"
    # the JA and JC ribbons swapped, as the Welland TTs were before 2026-10-04
    swapped = {8: "38", 19: "45", 21: "46", 20: "47", 18: "48", 7: "2", 26: "9", 13: "10", 3: "11", 2: "12",
               16: "13", 14: "19", 15: "18", 17: "21", 4: "23", 12: "25", 5: "26", 6: "27",
               10: ("42",), 9: ("43",), 11: ("44",)}  # fmt: skip
    _ok, rows = ident.evaluate_board("tt", swapped)
    assert ident.routing("tt", rows) == (
        "HAT JA reads uo_out, HAT JB reads uio, HAT JC reads ui_in "
        "(no signal on HAT JB.2, HAT JB.3, HAT JB.4)")  # fmt: skip


def test_the_acorn_map_has_no_routing_line():
    _ok, rows = ident.evaluate_board("acorn", CANONICAL)
    assert ident.routing("acorn", rows) is None


def test_board_mode_prints_the_routing_line_for_the_boot_check(monkeypatch, capsys):
    monkeypatch.setattr(ident.sys, "argv", ["identify_pmod_pins.py", "--board", "arty"])
    monkeypatch.setattr(ident, "release_kernel_gpio_drivers", lambda: None)
    monkeypatch.setattr(ident, "detect_gpio_chip", lambda: "/dev/gpiochip0")
    monkeypatch.setattr(ident, "alt_functions", lambda gpios: {})
    monkeypatch.setattr(ident, "scan_gpios", lambda gpios, chip, shared=(), shared_s=0, names=(): dict(WELLAND_P12))
    try:
        ident.main()
        code = 0
    except SystemExit as e:
        code = e.code
    lines = capsys.readouterr().out.splitlines()
    assert code == 1 and lines[-1] == "RESULT: FAIL"
    assert lines[-2] == ("PIN-ID: 0/24 pins match: HAT JA reads Arty JC, HAT JB reads Arty JD, HAT JC reads Arty JB")


def test_an_open_or_shorted_wire_fails_its_own_row():
    # the JA ribbon's wire 3 is open: before #272 no row could say so
    all_ok, rows = ident.evaluate_board("arty", {**_arty_good(), 9: ("D15",)})
    assert not all_ok and [r["label"] for r in rows if not r["ok"]] == ["HAT JA.3 <- Arty JA.3"]
    # two names on a GPIO one wire ends on: the second is another wire shorted to it
    all_ok, rows = ident.evaluate_board("arty", {**_arty_good(), 14: ("U12", "V12")})
    bad = [(r["label"], r["got"]) for r in rows if not r["ok"]]
    assert not all_ok and bad == [("HAT JC.2 <- Arty JC.2", "U12+V12")]


def test_a_name_no_wire_should_bring_to_a_shared_gpio_fails_both_its_rows():
    """Both expected names are there, and a third: another wire is shorted to these two."""
    for board, good, extra in (("arty", _arty_good(), "V12"), ("tt", _tt_good(), "38")):
        assert ident.evaluate_board(board, good)[0], board
        all_ok, rows = ident.evaluate_board(board, {**good, 10: (*good[10], extra)})
        assert not all_ok and [r["gpio"] for r in rows if not r["ok"]] == [10, 10], board


def test_the_shared_wires_of_an_unplugged_ribbon_are_named_as_silent():
    """The JB ribbon is off: GPIO10, 9 and 11 still hear JA's pins, which say nothing about JB's."""
    unplugged = {7: None, 26: None, 13: None, 3: None, 2: None, 10: ("B11",), 9: ("A11",), 11: ("D12",)}
    _ok, rows = ident.evaluate_board("arty", {**_arty_good(), **unplugged})
    assert ident.routing("arty", rows) == (
        "HAT JA reads Arty JA, HAT JB reads nothing, HAT JC reads Arty JC (no signal on HAT JB.1, HAT JB.2, "
        "HAT JB.3, HAT JB.4, HAT JB.7, HAT JB.8, HAT JB.9, HAT JB.10)")  # fmt: skip


def test_a_discovery_scan_listens_for_the_longest_cycle_and_shows_every_name(monkeypatch, capsys):
    seen = {}

    def scan(gpios, chip, shared=(), shared_s=0, names=()):
        seen.update(shared=set(shared), shared_s=shared_s)
        return {8: ("G13",), 10: ("B11", "E16"), 9: None, 11: "?x", 19: ("D13",), 21: None, 20: None, 18: None}

    monkeypatch.setattr(ident.sys, "argv", ["identify_pmod_pins.py", "--hat-port", "JA"])
    monkeypatch.setattr(ident, "release_kernel_gpio_drivers", lambda: None)
    monkeypatch.setattr(ident, "detect_gpio_chip", lambda: "/dev/gpiochip0")
    monkeypatch.setattr(ident, "alt_functions", lambda gpios: {})
    monkeypatch.setattr(ident, "scan_gpios", scan)
    with pytest.raises(SystemExit) as e:
        ident.main()
    out = capsys.readouterr().out
    assert e.value.code == 0 and seen == {"shared": set(ident.PMOD_HAT_PORTS["JA"]), "shared_s": 2.0}
    assert "B11 and E16" in out and "3/8 pins identified (1 garbled)." in out


FOMU_GOOD = {2: "20", 3: "12", 4: "11", 18: "25", 22: "10", 7: "9"}


def test_fomu_board_map_is_the_evts_header():
    """The EVT's schematic (J1): DBG_1 to DBG_6, the iCE40 pins that reach the Pi and are no other test's (#202)."""
    assert {gpio: ball for gpio, ball, _label in ident.BOARDS["fomu"]["pins"]} == FOMU_GOOD
    assert ident.evaluate_board("fomu", FOMU_GOOD)[0]
    assert not ident.evaluate_board("fomu", {**FOMU_GOOD, 7: None})[0]
    assert not ident.evaluate_board("fomu", {**FOMU_GOOD, 2: "12", 3: "20"})[0]


def test_a_board_on_the_pis_own_header_is_not_described_by_the_pmod_hats_pins(monkeypatch, capsys):
    """GPIO2 is HAT JB pin 10 only where there is a Pmod HAT; the Fomu and the Acorn have none."""
    monkeypatch.setattr(ident, "GpioReader", _NoReader)
    monkeypatch.setattr(ident, "identify_pin", lambda reader: FOMU_GOOD[reader.gpio_num])
    monkeypatch.setattr(ident, "release_kernel_gpio_drivers", lambda: None)
    monkeypatch.setattr(ident, "detect_gpio_chip", lambda: "/dev/gpiochip0")
    monkeypatch.setattr(ident, "alt_functions", lambda gpios: {})
    monkeypatch.setattr(sys, "argv", ["identify_pmod_pins.py", "--board", "fomu"])
    with pytest.raises(SystemExit) as e:
        ident.main()
    out = capsys.readouterr().out
    assert e.value.code == 0 and "6/6 pins match" in out and "header pin 3 <- DBG_1" in out
    assert "HAT" not in out and "All 6 signal wires" in out


class _NoReader:
    def __init__(self, gpio_num, chip_path):
        self.gpio_num = gpio_num

    def open(self):
        pass

    close = open


@pytest.mark.parametrize(("stderr", "said"), [
    ("rmmod: ERROR: Module spidev is not currently loaded\n", "No kernel modules needed unloading."),
    ("rmmod: ERROR: Module spidev is in use\n", "Could not unload spidev: rmmod: ERROR: Module spidev is in use"),
])  # fmt: skip
def test_a_module_that_would_not_unload_is_said(monkeypatch, capsys, stderr, said):
    monkeypatch.setattr(ident, "_MODULES_TO_UNLOAD", ["spidev"])
    monkeypatch.setattr(ident.subprocess, "run", lambda *a, **k: ident.subprocess.CompletedProcess(a, 1, "", stderr))
    ident.release_kernel_gpio_drivers()
    assert capsys.readouterr().out.strip() == said
