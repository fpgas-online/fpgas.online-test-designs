"""Board-agnostic HDMI loopback tracing core.

Every "TMDS" output signal handed to :class:`HDMILoopbackCore` continuously
transmits its own label (an FPGA ball name such as ``"W19"``) as 8N1 UART.
A reporter owns the host UART TX pin and, forever, walks a fixed script:

    \\r\\n#HDMI-LOOP <board> v1\\r\\n
    #HPD U17=<0|1> U18=<0|1> V17=<0|1>\\r\\n
    for each input signal:                (in the order given)
        "<label>+:" <raw input forwarded for one window> "\\r\\n"
        "<label>-:" <raw input, inverted, forwarded for one window> "\\r\\n"
    #END\\r\\n

Whatever label an input pair is receiving therefore appears on the host
UART inside that input's ``+`` window (straight polarity) or ``-`` window
(inverted polarity). The host decodes the text; the FPGA decodes nothing.

The core works on single-ended signals only. The board top wraps the
outputs in OBUFDS and the inputs in IBUFDS (LiteX ``DifferentialOutput`` /
``DifferentialInput``) and requests the pads; that keeps this module
runnable in the migen simulator (see ``test_hdmi_loopback_sim.py``).
"""

import sys
from pathlib import Path

# The sender of a pin's own name is the pin identification design's.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pmod-pin-id" / "gateware"))

from migen import *
from migen.genlib.fsm import FSM, NextState, NextValue
from pmod_pin_id import UARTTxIdentifier

# Script ROM ops (word[9:8]); word[7:0] is the payload.
OP_CHAR = 0  # payload = ASCII byte to send
OP_HPD = 1  # payload = index of the HPD sense input; sends '0' or '1'
OP_FORWARD = 2  # payload[3:0] = input index, payload[4] = invert


def build_script(board, rx_labels, hpd_labels):
    """Return the reporter script as a list of (op, payload) words."""
    assert len(rx_labels) <= 16, "FORWARD payload has a 4-bit input index"
    words = []

    def chars(text):
        words.extend((OP_CHAR, ord(c)) for c in text)

    chars(f"\r\n#HDMI-LOOP {board} v1\r\n")
    if hpd_labels:
        chars("#HPD")
        for k, label in enumerate(hpd_labels):
            chars(f" {label}=")
            words.append((OP_HPD, k))
        chars("\r\n")
    for i, label in enumerate(rx_labels):
        for invert, sign in ((0, "+"), (1, "-")):
            chars(f"{label}{sign}:")
            words.append((OP_FORWARD, i | (invert << 4)))
            chars("\r\n")
    chars("#END\r\n")
    return words


class UARTTxByte(Module):
    """Single-byte 8N1 UART transmitter.

    Pulse ``start`` with ``data`` valid for one cycle while ``busy`` is low;
    ``tx`` carries start bit, 8 data bits (LSB first) and stop bit, each
    ``divisor`` clocks long, then idles high.
    """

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
            ).Elif(
                counter == divisor - 1,
                counter.eq(0),
                shift.eq(Cat(shift[1:], C(1, 1))),
                bits_left.eq(bits_left - 1),
            ).Else(
                counter.eq(counter + 1),
            ),
        ]


class HDMILoopbackCore(Module):
    """Identifiers on every output, reporter/forwarder on ``report_pin``.

    Parameters
    ----------
    report_pin : Signal(1)
        Host UART TX pin (driven by this core).
    tx_pairs : list of (label, Signal)
        Single-ended output signals; each transmits ``label + "\\r\\n"``.
    rx_pairs : list of (label, Signal)
        Single-ended input signals, forwarded one at a time.
    hpd_pins : list of (label, Signal)
        Level inputs reported once per scan as raw '0'/'1'.
    sys_clk_freq, baud : int
        Clock and UART rate shared by identifiers and reporter.
    window_cycles : int
        Length of each forward window in clocks (default 300 ms).
    gap_bits : int
        Idle-high bit times after each window, so a window cut mid-character
        cannot corrupt the "\\r\\n" that follows.
    board : str
        Name printed in the banner.
    """

    def __init__(
        self,
        report_pin,
        tx_pairs,
        rx_pairs,
        hpd_pins,
        sys_clk_freq,
        baud=1200,
        window_cycles=None,
        gap_bits=12,
        board="netv2",
    ):
        divisor = int(sys_clk_freq // baud)
        if window_cycles is None:
            window_cycles = int(sys_clk_freq * 0.3)
        gap_cycles = gap_bits * divisor

        # -- Identifiers on every output --------------------------------------
        for label, sig in tx_pairs:
            self.submodules += UARTTxIdentifier(sig, f"{label}\r\n", int(sys_clk_freq), baud=baud)

        # -- Synchronise the asynchronous inputs ------------------------------
        rx_sync = []
        for label, sig in rx_pairs:
            meta = Signal(name=f"rx_meta_{label}", reset=1)
            sync = Signal(name=f"rx_sync_{label}", reset=1)
            self.sync += [meta.eq(sig), sync.eq(meta)]
            rx_sync.append(sync)
        hpd_sync = []
        for label, sig in hpd_pins:
            sync = Signal(name=f"hpd_sync_{label}")
            self.sync += sync.eq(sig)
            hpd_sync.append(sync)

        # -- Script ROM --------------------------------------------------------
        words = build_script(board, [label for label, _ in rx_pairs], [label for label, _ in hpd_pins])
        pc = Signal(max=len(words))
        pc_next = Signal(max=len(words))
        word = Signal(10)
        self.comb += [
            Case(pc, {i: word.eq((op << 8) | payload) for i, (op, payload) in enumerate(words)}),
            If(pc == len(words) - 1, pc_next.eq(0)).Else(pc_next.eq(pc + 1)),
        ]
        op = word[8:10]
        payload = word[0:8]

        # -- Operand muxes -----------------------------------------------------
        rx_index_bits = max(1, bits_for(len(rx_sync) - 1))
        rx_selected = Signal()
        self.comb += rx_selected.eq(Array(rx_sync)[payload[0:rx_index_bits]] ^ payload[4])
        hpd_selected = Signal()
        if hpd_sync:
            hpd_index_bits = max(1, bits_for(len(hpd_sync) - 1))
            self.comb += hpd_selected.eq(Array(hpd_sync)[payload[0:hpd_index_bits]])

        # -- Reporter ----------------------------------------------------------
        self.submodules.uart = uart = UARTTxByte(divisor)
        forwarding = Signal()
        timer = Signal(max=max(window_cycles, gap_cycles))
        self.comb += [
            uart.data.eq(Mux(op == OP_HPD, Cat(hpd_selected, C(0x30 >> 1, 7)), payload)),
            If(forwarding, report_pin.eq(rx_selected)).Else(report_pin.eq(uart.tx)),
        ]

        self.submodules.fsm = fsm = FSM(reset_state="FETCH")
        fsm.act(
            "FETCH",
            If(op == OP_FORWARD, NextValue(timer, 0), NextState("FORWARD")).Else(
                uart.start.eq(1), NextState("WAIT_UART")
            ),
        )
        fsm.act(
            "WAIT_UART",
            If(~uart.busy, NextValue(pc, pc_next), NextState("FETCH")),
        )
        fsm.act(
            "FORWARD",
            forwarding.eq(1),
            NextValue(timer, timer + 1),
            If(timer == window_cycles - 1, NextValue(timer, 0), NextState("GAP")),
        )
        fsm.act(
            "GAP",
            NextValue(timer, timer + 1),
            If(timer == gap_cycles - 1, NextValue(pc, pc_next), NextState("FETCH")),
        )
