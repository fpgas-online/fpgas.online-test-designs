"""Migen simulation of the board-agnostic HDMI loopback core.

The core is built with scaled-down timing (10 clocks per UART bit, short
forward windows), its 8 "TMDS" outputs are wired to its 8 inputs in the
simulator with a chosen inversion pattern, and the reporter's UART output is
decoded by the testbench and fed through the real host-side parser. This
proves the whole chain (identifier -> loopback -> forwarder -> serial text
-> parser -> verdict) without hardware.

Run with: uv run --extra build --with pytest pytest designs/hdmi-loopback
"""

import importlib.util
import pathlib
import sys

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[2]))  # repo root, for designs._shared
sys.path.insert(0, str(_HERE))

import pytest
from hdmi_loopback import HDMILoopbackCore
from migen import *
from migen.sim import run_simulation

import designs._shared.migen_compat  # noqa: F401  -- patches migen tracer

# The real host parser, imported by path (hyphenated directory).
_HOST = _HERE.parent / "host" / "trace_hdmi_loopback.py"
_spec = importlib.util.spec_from_file_location("trace_hdmi_loopback", _HOST)
tr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tr)

TX_LABELS = list(tr.OUTPUT_PAIRS)  # W19 W21 U20 T21 G21 E22 C22 B21
RX_LABELS = list(tr.INPUT_ORDER)  # L19 K21 J20 J22 Y18 AA18 AA19 AB21
HPD_LABELS = ["U17", "U18", "V17"]

SYS_CLK = 1000
BAUD = 100
DIVISOR = SYS_CLK // BAUD  # 10 clocks per bit
# 240 bit times per window: ~4.8 repetitions of a 5-char label, so at least
# two survive the resync garbage at the start of each window. (Hardware uses
# 300 ms = 360 bit times.)
WINDOW_CYCLES = 2400
GAP_BITS = 12

# rx = tx ^ inv for a straight HDMI cable, from the platform Inverted() flags.
STRAIGHT_OUT0_IN0 = {"L19": ("W19", 0), "K21": ("W21", 1), "J20": ("U20", 1), "J22": ("T21", 1)}
STRAIGHT_OUT1_IN1 = {"Y18": ("G21", 0), "AA18": ("E22", 1), "AA19": ("C22", 0), "AB21": ("B21", 0)}


class Bench(Module):
    def __init__(self, wiring, hpd_levels):
        self.report = Signal(reset=1)
        self.tx = {label: Signal(name=f"tx_{label}", reset=1) for label in TX_LABELS}
        self.rx = {label: Signal(name=f"rx_{label}", reset=1) for label in RX_LABELS}
        self.hpd = {label: Signal(name=f"hpd_{label}", reset=hpd_levels[label]) for label in HPD_LABELS}
        self.submodules.core = HDMILoopbackCore(
            report_pin=self.report,
            tx_pairs=[(label, self.tx[label]) for label in TX_LABELS],
            rx_pairs=[(label, self.rx[label]) for label in RX_LABELS],
            hpd_pins=[(label, self.hpd[label]) for label in HPD_LABELS],
            sys_clk_freq=SYS_CLK,
            baud=BAUD,
            window_cycles=WINDOW_CYCLES,
            gap_bits=GAP_BITS,
            board="netv2",
        )
        for rx_label, (tx_label, inv) in wiring.items():
            self.comb += self.rx[rx_label].eq(self.tx[tx_label] ^ inv)
        # Unwired inputs idle high (a terminated but unconnected TMDS pair
        # sits at a constant level).


def _uart_decode(bench, max_cycles, out):
    """Testbench generator: software 8N1 receiver on the report pin."""
    cycle = 0
    data = bytearray()
    while cycle < max_cycles:
        level = yield bench.report
        if level != 0:
            yield
            cycle += 1
            continue
        # Start bit seen: move to the middle of it, then sample 8 data bits.
        for _ in range(DIVISOR // 2):
            yield
            cycle += 1
        byte = 0
        for bit in range(8):
            for _ in range(DIVISOR):
                yield
                cycle += 1
            byte |= (yield bench.report) << bit
        # Skip to the middle of the stop bit, then past it.
        for _ in range(DIVISOR):
            yield
            cycle += 1
        data.append(byte)
        for _ in range(DIVISOR // 2):
            yield
            cycle += 1
    out.append(data.decode("ascii", errors="replace"))


def _run(wiring, hpd_levels, max_cycles=75000):
    bench = Bench(wiring, hpd_levels)
    captured = []
    run_simulation(bench, _uart_decode(bench, max_cycles, captured))
    text = captured[0]
    scan = tr.parse_scan(text)
    assert scan is not None, f"no complete scan in captured text: {text!r}"
    return scan, text


def test_straight_cables_out0_in0_and_out1_in1_pass():
    wiring = dict(STRAIGHT_OUT0_IN0)
    wiring.update(STRAIGHT_OUT1_IN1)
    scan, _text = _run(wiring, {"U17": 0, "U18": 1, "V17": 0})

    assert scan.hpd == {"U17": 0, "U18": 1, "V17": 0}
    mapping = tr.build_mapping(scan)
    for rx_label, (tx_label, inv) in wiring.items():
        assert mapping[rx_label] == (tx_label, "-" if inv else "+"), rx_label
    passed, conns = tr.evaluate(mapping)
    assert passed is True
    assert [(c.out_connector, c.in_connector) for c in conns] == [
        ("hdmi_out 0", "hdmi_in 0"),
        ("hdmi_out 1", "hdmi_in 1"),
    ]
    assert tr.evaluate(mapping, expect=["out0:in0", "out1:in1"])[0] is True


def test_crossed_channels_and_unwired_input_fail():
    wiring = dict(STRAIGHT_OUT0_IN0)
    wiring["K21"], wiring["J20"] = ("U20", 1), ("W21", 1)  # data0/data1 swapped
    scan, _text = _run(wiring, {"U17": 1, "U18": 1, "V17": 1})

    mapping = tr.build_mapping(scan)
    assert mapping["K21"] == ("U20", "-")
    assert mapping["J20"] == ("W21", "-")
    for rx_label in STRAIGHT_OUT1_IN1:
        assert mapping[rx_label] is None, rx_label
    passed, conns = tr.evaluate(mapping)
    assert passed is False
    assert len(conns) == 1
    assert conns[0].complete is True
    assert conns[0].channels_straight is False


@pytest.mark.parametrize("variant", ["a7-35", "a7-100"])
@pytest.mark.parametrize("toolchain", ["openxc7", "vivado"])
def test_the_netv2_target_elaborates_and_the_host_s_pin_tables_are_the_platform_s(variant, toolchain):
    from hdmi_loopback_netv2 import design

    platform, outputs, inputs, module = design(variant, toolchain)
    assert {p: (conn, ch, inv) for _label, conn, ch, p, _n, inv in outputs} == tr.OUTPUT_PAIRS
    assert {p: (conn, ch, inv) for _label, conn, ch, p, _n, inv in inputs} == tr.INPUT_PAIRS
    fragment = module.get_fragment()
    platform.finalize(fragment)
    assert "endmodule" in str(platform.get_verilog(fragment, name=platform.name))
