"""What a board module provides, and finding the installed ones.

Each board is a module in the `fpgas_online_verify.boards` namespace package with a `BOARD` object; each
ships in its own package (fpgas-online-<board>-tools), so the boards this host can verify are exactly the
modules that are installed. A board module is the only place that knows its board.
"""

import importlib
import pkgutil
from typing import ClassVar

from . import identity
from .core import host_facts


class Board:
    """The interface. `found` is whatever `spot`/`probe` returned for one board: a dict with at least
    "variant", and what identifies it (a USB serial, a PCI slot, an IDCODE)."""

    name = ""  # as written in fpga-board = ..., and in reports
    slug = ""  # in package and command names: fpgas-online-<slug>-tools, fpgas-<slug>-verify
    title = ""
    probes = False  # True when finding it means using the Pi's header (a JTAG scan, or reading its lines)
    # False for a board whose probe only reads the header's lines (the Fomu). `auto` runs those probes first, and
    # when one finds its board, no probe that drives the header is run: its lines belong to the board found (#313).
    probe_drives = True
    # fpgas-verify --identify (identify.py): the fields a whole identity has (any missing makes it exit 1), and
    # the prefixes of the fields only the boot check can read (they need a design loaded, or a port only the
    # check holds), which --identify takes from the boot report instead.
    label_fields = ()
    report_fields = ()
    # True for a board that sits on the Pi's own header (the Fomu EVT): there is at most one per host, and changing
    # it means powering the Pi off, which runs the boot check again. So --identify takes the boot report's fields
    # from the one board of its kind there, when the live read has no board-unique key to match on.
    one_per_host = False
    # USB devices that sit beside this board as debug tools, never boards: {(vendor, product): name} (the Fomu's
    # OpenVizsla, inline on its USB). The report names each one seen, and a board not found is not blamed on it.
    debug_usb: ClassVar[dict] = {}
    # Whether the board is wired to the header's user bus, GPIO2/3 (I2C1): True, the boot check never scans that bus
    # for the Pi's HAT (pi_identity.py), which would drive the board's lines; False, it may. None, not said, counts
    # as wired: a board nobody checked is never scanned under. tests/test_pi_identity.py holds each board's flag to
    # its wiring source, so every board says one.
    user_bus = None

    def facts(self, port=None):
        """What the check needs to know about this host."""
        return {**host_facts(), "port": port}

    @property
    def lock(self):
        """Held while the board is used: one user at a time, the verify or fpgas-<board>-debug."""
        return f"/run/fpgas-online/{self.slug}.lock"

    @property
    def package(self):
        return f"fpgas-online-{self.slug}-tools"

    def recover(self):
        """Before the check looks for boards: put right what hides one of this kind from the Pi, and return a
        sentence for each thing done or left undone ([] for nothing). The check calls it, with --test too; what
        only identifies (--identify, --label) never does."""
        return []

    def spot(self, host, usb, pci):
        """The boards of this kind visible without driving anything: from USB and PCI IDs."""
        return []

    def probe(self, host):
        """The boards found by looking on the Pi's header (only for `probes` boards). One that was nearly taken for
        this board leaves why it was not in host["not_taken"], for the report."""
        return []

    def weak(self, found):
        """True if `found` may be some other kind of board (an Acorn claim on a Xilinx PCIe design we cannot
        name): with only weak claims, `auto` still probes, so a NeTV2 on PCIe is found by its JTAG as well."""
        return False

    def find(self, host, usb, pci):
        return self.spot(host, usb, pci) or (self.probe(host) if self.probes else [])

    def identify(self, host, found, options):
        """Who `found` is (identity.py), read live and without disturbing it: no design loaded, nothing
        reconfigured, no test run. options["board_key"] is its state key. By default, how it was found."""
        return identity.base(options.get("board_key", self.name), self.name, found)

    def check(self, host, found, options):
        """Verify one found board: a dict with "result", maybe "reason", and the details; "state" holds the
        facts that must not change between runs (see state.py). It can be stopped at any moment: a loop that waits
        calls core.stop_if_asked(), and what is changed is put back in a `finally` (verify/README.md)."""
        raise NotImplementedError

    # -- what the check should run (checks.py) ----------------------------------------------------------------

    def planned(self, variant, options=None, found=None):
        """Every test the board's whole check runs for `variant` (None: not known), in running order, with the
        ones not written yet (untested). The report carries it however far the check got. `found` is how the
        board was found (the Acorn module plans nothing for a card it names as another board)."""
        return []

    def untested(self, variant):
        """{test: the test-designs issue that adds it}: tests the board's hardware calls for that its check does
        not run yet. They are planned, and not run with checks.NO_TEST_YET."""
        return {}

    def about(self, variant, found=None):
        """{test: what it checks, in one line under checks.ABOUT_MAX characters} for every test the board plans
        (#346): the site's check headers and should-have-run titles say it, so it is never guessed there."""
        return {}

    def derived(self, variant, found=None):
        """{test: (its source tests, what they cover)} for a test whose result is derived from others (checks.derive):
        the `wiring` of a board whose wires to the Pi are each checked by a test of their own."""
        return {}

    def not_applicable(self, variant, found=None):
        """{common check (checks.COMMON): why this board cannot have it}, for each one it does not plan."""
        return {}


def installed():
    """{name: Board} for every board module installed."""
    from . import boards

    found = {}
    for info in pkgutil.iter_modules(boards.__path__, boards.__name__ + "."):
        module = importlib.import_module(info.name)
        board = getattr(module, "BOARD", None)
        if isinstance(board, Board):
            found[board.name] = board
    return dict(sorted(found.items()))
