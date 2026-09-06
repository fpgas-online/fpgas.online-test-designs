"""Migen simulation of the SD-bus activity probe core.

Drives the six SD input signals in the simulator (one toggling like a driven
bus, the rest idle-high like empty pull-ups), decodes the core's UART output
in the testbench, and runs the real host parser over it: the driven line
shows a non-zero edge count, the idle lines show zero.
"""

import importlib.util
import pathlib
import sys

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[2]))  # repo root, for designs._shared
sys.path.insert(0, str(_HERE))

from migen import *
from migen.sim import run_simulation
from sd_probe import SDActivityProbe

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer

_HOST = _HERE.parent / "host" / "read_sd_probe.py"
_spec = importlib.util.spec_from_file_location("read_sd_probe", _HOST)
rp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rp)

SYS_CLK = 1_000_000
BAUD = 100_000
DIVISOR = SYS_CLK // BAUD
WINDOW = 4000  # short window so the sim finishes quickly


class Bench(Module):
    def __init__(self):
        self.report = Signal(reset=1)
        # Order must match SDActivityProbe: clk, cmd, d0, d1, d2, d3.
        self.clk = Signal(reset=1)
        self.cmd = Signal(reset=1)
        self.d0 = Signal(reset=1)
        self.d1 = Signal(reset=1)
        self.d2 = Signal(reset=1)
        self.d3 = Signal(reset=1)
        self.submodules.probe = SDActivityProbe(
            report_pin=self.report,
            sd_lines=[
                ("clk", self.clk),
                ("cmd", self.cmd),
                ("d0", self.d0),
                ("d1", self.d1),
                ("d2", self.d2),
                ("d3", self.d3),
            ],
            sys_clk_freq=SYS_CLK,
            baud=BAUD,
            window_cycles=WINDOW,
        )


def _uart_rx(bench, max_cycles, out):
    cycle = 0
    data = bytearray()
    while cycle < max_cycles:
        if (yield bench.report) != 0:
            yield
            cycle += 1
            continue
        for _ in range(DIVISOR // 2):
            yield
            cycle += 1
        byte = 0
        for bit in range(8):
            for _ in range(DIVISOR):
                yield
                cycle += 1
            byte |= (yield bench.report) << bit
        for _ in range(DIVISOR):
            yield
            cycle += 1
        data.append(byte)
        for _ in range(DIVISOR // 2):
            yield
            cycle += 1
    out.append(bytes(data))


def _stimulus(bench, max_cycles):
    # Toggle the CLK line like a driven SD bus; leave the others idle-high.
    for c in range(max_cycles):
        if c % 6 == 0:
            yield bench.clk.eq(~(yield bench.clk))
        yield


def test_driven_clk_line_shows_edges_others_quiet():
    bench = Bench()
    captured = []
    run_simulation(
        bench,
        [_uart_rx(bench, 200000, captured), _stimulus(bench, 200000)],
        vcd_name=None,
    )
    frames = rp.parse_frames(captured[0])
    assert frames, f"no frames decoded from {captured[0]!r}"
    peak = max(frames, key=rp.activity_score)
    assert peak["clk"] > 0, f"CLK edges not counted: {peak}"
    # The undriven lines stayed idle-high -> zero edges.
    assert peak["cmd"] == 0 and peak["d0"] == 0 and peak["d3"] == 0, peak
    assert rp.activity_score(peak) == peak["clk"]


def test_all_quiet_reports_zero():
    bench = Bench()
    captured = []
    run_simulation(bench, [_uart_rx(bench, 120000, captured), _stimulus_quiet(bench, 120000)])
    frames = rp.parse_frames(captured[0])
    assert frames
    assert all(rp.activity_score(f) == 0 for f in frames)
    # Idle-high lines -> all level bits set.
    assert frames[-1]["levels"] == 0x3F


def _stimulus_quiet(bench, max_cycles):
    for _ in range(max_cycles):
        yield
