"""docs/hardware/arty-a7.md's Pmod diagram, its pin table and the wiring the pin-ID test checks say the same thing.

Until 25 Dec 2026 the diagram put pins 5 to 8 on the bottom row, with GND and VCC beside them, while the table under
it said the bottom row's signals are pins 7 to 10 (test-designs issue 455). A reader wiring from the diagram puts
signals on GND and VCC. These tests hold the three together, so one cannot change alone.
"""

import importlib.util
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[1]
PAGE = REPO / "docs/hardware/arty-a7.md"
PINID = REPO / "designs/pmod-pin-id/host/identify_pmod_pins.py"
spec = importlib.util.spec_from_file_location("identify_pmod_pins", PINID)
pinid = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pinid)

# A Digilent 12-pin Pmod: pins 1-6 on the top row, 7-12 on the bottom, pin 7 below pin 1; 5 and 11 GND, 6 and 12 VCC.
TOP = ["VCC6", "GND5", "Pin4", "Pin3", "Pin2", "Pin1"]
BOTTOM = ["VCC12", "GND11", "Pin10", "Pin9", "Pin8", "Pin7"]
SIGNALS = [1, 2, 3, 4, 7, 8, 9, 10]  # LiteX index 0-7 -> physical pin


def section():
    text = PAGE.read_text()
    return text.split("### PMOD Pin Numbering", 1)[1].split("### PMOD Usage", 1)[0]


def diagram_rows():
    rows = dict(re.findall(r"^(Top|Bottom) row:\s*│(.*?)│", section(), re.M))
    return rows["Top"].split(), rows["Bottom"].split()


def table():
    """{(connector, physical pin): ball} and the pin each LiteX index is said to be."""
    balls, pins = {}, {}
    for index, where, pin, cells in re.findall(r"^\| (\d) \((top|bottom) pin (\d+)\) \|(.*)\|$", section(), re.M):
        pins[int(index)] = (where, int(pin))
        for conn, ball in zip("ABCD", cells.split("|"), strict=True):
            balls[(f"J{conn}", int(pin))] = ball.strip()
    return balls, pins


def test_the_diagram_is_a_digilent_pmod_seen_from_the_front():
    assert diagram_rows() == (TOP, BOTTOM)


def test_the_table_numbers_the_signals_as_the_diagram_does():
    _, pins = table()
    drawn_top, drawn_bottom = diagram_rows()
    top = {int(label[3:]) for label in drawn_top if label.startswith("Pin")}
    bottom = {int(label[3:]) for label in drawn_bottom if label.startswith("Pin")}
    assert pins == {i: ("top" if p in top else "bottom", p) for i, p in enumerate(SIGNALS)}
    assert top | bottom == set(SIGNALS)


def test_the_sentence_says_what_the_diagram_draws():
    text = " ".join(section().split())
    assert "pins 7-10 the bottom row's" in text
    assert "pins 5 and 11 are GND, and 6 and 12 are VCC" in text
    assert "pins 5-8 are the bottom row" not in text


def test_the_table_agrees_with_the_wiring_the_pin_id_test_checks():
    """Every Arty pin the pin-ID test names is in the table at the same physical pin, with the same ball, except the
    one difference identify_pmod_pins.py records: on every Arty its JC pins 1 and 2 read V12 and U12, the reverse of
    Digilent's order, which the table keeps."""
    balls, _ = table()
    # every cell, all four connectors, against the copy the pin-ID test names wires by
    assert balls == {
        (conn[5:], pin): ball for conn, row in pinid.ARTY_PMODS.items() for pin, ball in zip(SIGNALS, row, strict=True)
    }
    seen = 0
    for _gpio, ball, label in pinid.BOARDS["arty"]["pins"]:
        conn, pin = re.fullmatch(r"HAT \S+ <- Arty (J[ABCD])\.(\d+)", label).groups()
        expected = {("JC", 1): "U12", ("JC", 2): "V12"}.get((conn, int(pin)), ball)
        if (conn, int(pin)) in (("JC", 1), ("JC", 2)):
            assert ball == {"U12": "V12", "V12": "U12"}[expected]
        assert balls[(conn, int(pin))] == expected, label
        seen += 1
    assert seen == len(pinid.BOARDS["arty"]["pins"]) == 18
