"""Board-agnostic SD-bus activity probe.

Watches a set of SD-card bus lines (CLK, CMD, DAT0-3) as inputs and, once per
window, transmits a fixed 9-byte frame on a UART pin:

    0x55 0xAA <clk> <cmd> <dat0> <dat1> <dat2> <dat3> <levels>

Each ``<line>`` byte is a saturating count of edges seen on that line during
the window (how much the line is being driven); ``<levels>`` is a bitmask of
the lines' current levels. An empty SD slot sits idle-high and quiet (all
counts zero); a card being clocked, or a device cabled into the SD pins and
driving them, produces edges. No CPU, no DDR — pure gateware.

The core works on single-ended signals only, so it runs in the migen
simulator; the board top synchronises the real pads into it.
"""

from migen import *


class UARTTxByte(Module):
    """Minimal 8N1 UART byte transmitter. Pulse ``start`` with ``data`` valid
    while ``busy`` is low; ``tx`` idles high."""

    def __init__(self, divisor):
        self.data = Signal(8)
        self.start = Signal()
        self.busy = Signal()
        self.tx = Signal(reset=1)

        counter = Signal(max=divisor)
        bits_left = Signal(max=11)
        shift = Signal(10, reset=0x3FF)

        self.comb += [
            self.busy.eq(bits_left != 0),
            If(self.busy, self.tx.eq(shift[0])).Else(self.tx.eq(1)),
        ]
        self.sync += [
            If(
                ~self.busy,
                If(
                    self.start,
                    shift.eq(Cat(C(0, 1), self.data, C(1, 1))),
                    bits_left.eq(10),
                    counter.eq(0),
                ),
            )
            .Elif(
                counter == divisor - 1,
                counter.eq(0),
                shift.eq(Cat(shift[1:], C(1, 1))),
                bits_left.eq(bits_left - 1),
            )
            .Else(
                counter.eq(counter + 1),
            ),
        ]


class SDActivityProbe(Module):
    """Edge-count every SD line over a window and report frames on ``report_pin``.

    Parameters
    ----------
    report_pin : Signal(1)
        UART TX pin (driven by this core).
    sd_lines : list of (name, Signal)
        The SD input signals, in frame order (clk, cmd, d0, d1, d2, d3).
        Already synchronised by the caller.
    sys_clk_freq, baud : int
        Clock and UART rate.
    window_cycles : int
        Length of each measurement window in clocks (default ~0.5 s).
    """

    def __init__(self, report_pin, sd_lines, sys_clk_freq, baud=115200, window_cycles=None):
        divisor = int(sys_clk_freq // baud)
        if window_cycles is None:
            window_cycles = int(sys_clk_freq * 0.5)
        n = len(sd_lines)

        # -- Per-line edge counters (saturating 8-bit), accumulated over a window.
        counters = [Signal(8, name=f"cnt_{name}") for name, _ in sd_lines]
        snapshot = [Signal(8, name=f"snap_{name}") for name, _ in sd_lines]
        levels_now = Signal(n)
        levels_snap = Signal(8)
        prev = [Signal(name=f"prev_{name}") for name, _ in sd_lines]

        timer = Signal(max=window_cycles)
        window_done = Signal()
        self.comb += window_done.eq(timer == window_cycles - 1)
        self.sync += If(window_done, timer.eq(0)).Else(timer.eq(timer + 1))

        # ``prev`` resets to 0 but the lines may idle high, which would look like
        # an edge on the first sample. Prime once (load ``prev``) before counting.
        primed = Signal()
        self.sync += primed.eq(1)

        for i, (_name, sig) in enumerate(sd_lines):
            edge = Signal()
            self.comb += [edge.eq(sig ^ prev[i]), levels_now[i].eq(sig)]
            self.sync += [
                prev[i].eq(sig),
                If(
                    window_done,
                    snapshot[i].eq(counters[i]),
                    counters[i].eq(0),
                ).Elif(
                    primed & edge & (counters[i] != 0xFF),
                    counters[i].eq(counters[i] + 1),
                ),
            ]
        self.sync += If(window_done, levels_snap.eq(levels_now))

        # -- Reporter: send [0x55, 0xAA, snapshot*, levels] whenever a snapshot is ready.
        self.submodules.uart = uart = UARTTxByte(divisor)
        frame = [C(0x55, 8), C(0xAA, 8), *snapshot, levels_snap]
        idx = Signal(max=len(frame))
        have_snapshot = Signal()
        self.sync += If(window_done, have_snapshot.eq(1))

        self.comb += [
            report_pin.eq(uart.tx),
            Case(idx, {i: uart.data.eq(v) for i, v in enumerate(frame)}),
        ]

        self.submodules.fsm = fsm = FSM(reset_state="WAIT")
        fsm.act(
            "WAIT",
            If(
                have_snapshot & ~uart.busy,
                uart.start.eq(1),  # load byte 0 (idx is 0 here)
                NextValue(idx, 1),
                NextState("SEND"),
            ),
        )
        fsm.act(
            "SEND",
            If(
                ~uart.busy,
                uart.start.eq(1),  # load byte 'idx' (the previous one has finished)
                If(
                    idx == len(frame) - 1,
                    NextValue(idx, 0),
                    NextState("WAIT"),  # last byte is now transmitting; WAIT lets it finish
                ).Else(
                    NextValue(idx, idx + 1),
                ),
            ),
        )
