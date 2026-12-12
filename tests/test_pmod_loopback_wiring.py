"""The loopback's host table drives and reads the pins its design listens on and drives, by the wiring that the pin-ID
scan has measured (identify_pmod_pins.BOARDS), and no wire is driven from two ends (#265)."""

import importlib.util
import pathlib
import re
import sys
import types

import pytest

pytest.importorskip("migen")
pytest.importorskip("litex_boards")

REPO = pathlib.Path(__file__).resolve().parents[1]


def _load(path):
    path = REPO / path
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setitem(sys.modules, "gpiod", types.ModuleType("gpiod"))  # only a Pi has it
    return _load("designs/pmod-loopback/host/test_pmod_loopback.py")


def _balls(board):
    """(the balls the design listens on, the balls it drives), bit 0 first."""
    gateware = _load(f"designs/pmod-loopback/gateware/gpio_loopback_{board}.py")
    if board == "arty":
        platform, names = gateware.Platform(variant="a7-35"), ("loopback_in", "loopback_out")
        platform.add_extension(gateware._loopback_io)
    else:
        platform, names = gateware.Platform(toolchain="icestorm"), ("ui_in", "uo_out")
    gateware.GPIOLoopback(platform)
    pins = {resource[0]: balls for _sig, balls, _others, resource in platform.constraint_manager.get_sig_constraints()}
    return tuple(pins[name] for name in names)


@pytest.mark.parametrize("board", ["arty", "tt"])
def test_the_table_is_the_designs_pins_by_the_measured_wiring(host, board):
    config = host.BOARD_CONFIGS[board]
    wires = [(gpio, ball) for gpio, ball, _label in _load(
        "designs/pmod-pin-id/host/identify_pmod_pins.py").BOARDS[board]["pins"]]  # fmt: skip
    listens, drives = _balls(board)
    assert config["width"] == len(config["drive_pins"]) == len(config["read_pins"]) == len(listens) == len(drives)
    assert list(zip(config["drive_pins"], listens)) == [w for ball in listens for w in wires if w[1] == ball]
    assert list(zip(config["read_pins"], drives)) == [w for ball in drives for w in wires if w[1] == ball]
    # What the design drives reaches no Pi pin that the host drives, nor one that another of its inputs is on.
    assert not {gpio for gpio, ball in wires if ball in drives} & {gpio for gpio, ball in wires if ball in listens}


def test_the_tests_page_has_the_same_arty_pins(host):
    """Somebody cables a board by it."""
    page = (REPO / "docs/tests/pmod-loopback.md").read_text()
    rows = re.findall(r"^\| \d \| \d+ \| GPIO (\d+) \| \w+ \| GPIO (\d+) \|", page, re.M)
    arty = host.BOARD_CONFIGS["arty"]
    assert [(int(a), int(b)) for a, b in rows] == list(zip(arty["drive_pins"], arty["read_pins"]))
