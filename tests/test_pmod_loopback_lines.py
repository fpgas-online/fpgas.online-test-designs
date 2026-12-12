"""The loopback test's lines, and where verify_hardware.py puts the script."""

import importlib.util
import pathlib
import sys
import types

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
LOOPBACK = "designs/pmod-loopback/host/test_pmod_loopback.py"


@pytest.mark.parametrize("path", [LOOPBACK, "designs/pmod-pin-id/host/identify_pmod_pins.py"])
def test_it_starts_from_roots_home(monkeypatch, path):
    """verify_hardware.py uploads it there, its helpers beside it."""
    monkeypatch.setitem(sys.modules, "gpiod", types.ModuleType("gpiod"))
    monkeypatch.syspath_prepend(str(REPO / "designs/_host"))
    there = "/root/test_x.py"
    exec(compile((REPO / path).read_text(), there, "exec"), {"__name__": "x", "__file__": there})


@pytest.fixture
def loopback(monkeypatch):
    def load(gpiod):
        monkeypatch.setitem(sys.modules, "gpiod", gpiod)
        spec = importlib.util.spec_from_file_location("test_pmod_loopback", REPO / LOOPBACK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    return load


def _v1(events):
    class Line:
        def __init__(self, pin):
            self.pin = pin

        def request(self, consumer, type, **_kw):
            events.append(("output" if type == "out" else "input", [self.pin]))

        def set_direction_output(self, _level):
            events.append(("output", [self.pin]))

        def set_direction_input(self):
            events.append(("input", [self.pin]))

        def release(self):
            pass

    chip = types.SimpleNamespace(get_line=Line, close=lambda: None)
    return types.SimpleNamespace(Chip=lambda path: chip, LINE_REQ_DIR_IN="in", LINE_REQ_DIR_OUT="out")


def _v2(events):
    def note(config):
        for pins, how in config.items():
            events.append((how["direction"], list(pins)))

    def request_lines(path, consumer, config):
        note(config)
        return types.SimpleNamespace(reconfigure_lines=lambda config: note(config), release=lambda: None)

    line = types.SimpleNamespace(
        Direction=types.SimpleNamespace(INPUT="input", OUTPUT="output"), Value=types.SimpleNamespace(INACTIVE=0)
    )
    return types.SimpleNamespace(request_lines=request_lines, LineSettings=lambda **kw: kw, line=line)


@pytest.mark.parametrize("api", [_v1, _v2])
def test_a_stop_while_a_line_is_made_an_output_still_gives_it_back(loopback, api):
    """close() must know of a line before it is driven."""
    events = []

    class Stopped(Exception):
        pass

    class Events(list):
        def append(self, event):
            super().append(event)
            if event[0] == "output" and not self.over:
                self.over = True
                raise Stopped

        over = False

    events = Events()
    gpio = loopback(api(events)).PmodHatGpio([8, 19], [7, 26], chip_path="x")
    with pytest.raises(Stopped):
        gpio.open()
    gpio.close()
    last = {pin: direction for direction, pins in events for pin in pins}
    assert "output" in [direction for direction, _ in events] and "output" not in last.values()
