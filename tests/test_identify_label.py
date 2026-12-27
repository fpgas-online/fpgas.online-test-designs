"""Tests for fpgas-verify --identify (identify.py), --label (label.py), and the nesting between them and rpi-hwid.

* --identify prints exactly one identity document (identity.document()), read live with the reads that
  disturb nothing, each board under its own lock; fields only the boot check can read come from the boot
  report when the board there is this one, and are named in "from_report".
* It exits 0 only when every board's identity is whole; the document is printed either way.
* With FPGAS_VERIFY_IDENTITY set (inside fpgas-verify --label), --identify prints that file unchanged and
  touches nothing: no lock, no board module, no hardware, even when the file is missing or bad. Every other
  mode refuses.
* --label reads the identity, releases every lock, hands it to `rpi-hwid labels --this-host` in a file named
  by FPGAS_VERIFY_IDENTITY, and deletes the file. rpi-hwid is run, never imported; without it, exit 2.
"""

import ast
import json
import os
import pathlib
import signal
import subprocess
import sys

import pytest
from fpgas_online_verify import cli, debug, identify, identity, label
from fpgas_online_verify.boards.acorn import BOARD as ACORN
from fpgas_online_verify.core import Problem

from tests import acorn_fakes as fk
from tests.test_acorn_verify import Rig
from tests.test_spi_flash import sf
from tests.test_verify_boards import ARTY, ARTY_FOUND, DNA, NETV2, Runner, _host
from tests.test_verify_runner import Fake

GOLDEN = pathlib.Path(__file__).parent / "data" / "identity-v1-acorn-p48.json"
WRITES = {0x06, 0x12, 0x21, 0xDC, 0x01, 0xC7, 0x60}  # WREN, program, erase, write registers, chip erase


@pytest.fixture
def images(tmp_path):
    return fk.release(tmp_path / "images")


class Identified(Fake):
    """A Fake board whose identify() adds `read` to how it was found."""

    def __init__(self, name, read=None, label_fields=(), report_fields=(), **kw):
        super().__init__(name, **kw)
        self.read, self.label_fields, self.report_fields = dict(read or {}), label_fields, report_fields
        self.identified = []

    def identify(self, host, found, options):
        self.identified.append(options["board_key"])
        return {**identity.base(options["board_key"], self.name, found), **self.read}


class Locks:
    """Stands in for core.hold_lock: records each lock taken (and in `log`, when it was), and which are held."""

    def __init__(self, log=None):
        self.taken, self.held, self.log = [], [], log if log is not None else []

    def __call__(self, path, what, timeout=None):
        outer = self
        assert timeout == identify.LOCK_WAIT  # --identify never waits without a bound

        class _Held:
            def __enter__(self):
                outer.taken.append(path)
                outer.held.append(path)
                outer.log.append(["lock", path])

            def __exit__(self, *a):
                outer.held.remove(path)
                outer.log.append(["unlock", path])
                return False

        return _Held()


@pytest.fixture
def locks(monkeypatch):
    held = Locks()
    monkeypatch.setattr(identify, "hold_lock", held)
    monkeypatch.delenv(identify.ENV, raising=False)
    return held


def _read(boards, tmp_path, **options):
    return identify.read({"board": next(iter(boards)), "boot_report": tmp_path / "verify.json", **options},
                         boards, usb=[], pci=[])  # fmt: skip


# -- the document --------------------------------------------------------------------------------------------


def test_the_document_is_identity_document_with_every_board(tmp_path, locks):
    arty = Identified("arty", seen=[{"variant": "a7-35", "serial": "210319B", "usb": "1-1"}],
                      read={"idcode": "0x0362d093"}, label_fields=("idcode",))  # fmt: skip
    doc, gaps = _read({"arty": arty}, tmp_path)
    assert gaps == []
    assert {k: doc[k] for k in ("schema", "identity_version", "source")} == {
        "schema": "fpgas-verify/identity", "identity_version": 1, "source": "live"}  # fmt: skip
    assert doc["tool"].startswith("fpgas-online-verify ") and doc["read_at"].endswith("+00:00")
    assert doc["boards"] == [{"board": "arty", "kind": "arty", "variant": "a7-35", "serial": "210319B",
                              "usb": "1-1", "idcode": "0x0362d093"}]  # fmt: skip
    assert arty.checked == []  # the check itself never runs


def test_each_board_is_read_under_its_own_lock(tmp_path, locks):
    class Seen(Identified):
        def identify(self, host, found, options):
            assert locks.held == [self.lock]
            return super().identify(host, found, options)

    a = Seen("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    f = Seen("fomu", seen=[{"variant": "evt", "serial": "F"}])
    doc, _ = _read_auto({"arty": a, "fomu": f}, tmp_path)
    assert [b["board"] for b in doc["boards"]] == ["arty", "fomu"]
    assert locks.taken == [a.lock, f.lock]


class LockedAt(Identified):
    """An Identified board whose lock is a file of the test's."""

    def __init__(self, name, lock, **kw):
        super().__init__(name, **kw)
        self._lock = str(lock)

    @property
    def lock(self):
        return self._lock


@pytest.fixture
def held_lock(tmp_path):
    """A lock file someone else holds (flock is per open file, so this process's own open of it waits too)."""
    import fcntl

    path = tmp_path / "board.lock"
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield path


def test_a_board_whose_lock_is_held_is_busy_within_the_bound(tmp_path, held_lock, monkeypatch):
    import time

    monkeypatch.delenv(identify.ENV, raising=False)
    arty = LockedAt("arty", held_lock, seen=[{"variant": "a7-35", "serial": "A"}], read={"idcode": "0x0362d093"},
                    label_fields=("idcode", "dna"))  # fmt: skip
    started = time.monotonic()
    doc, gaps = _read({"arty": arty}, tmp_path, lock_wait=0.5)
    assert 0.5 <= time.monotonic() - started < 5
    assert arty.identified == []  # nothing of the board ran
    assert doc["boards"] == [{"board": "arty", "kind": "arty", "variant": "a7-35", "serial": "A"}]
    assert gaps == ["arty: idcode: board busy", "arty: dna: board busy"]


def test_a_sigterm_during_the_read_exits_143_with_everything_put_back(tmp_path, locks):
    import os
    import signal

    before = signal.getsignal(signal.SIGTERM)
    put_back = []

    class Killed(Identified):
        def identify(self, host, found, options):
            try:
                os.kill(os.getpid(), signal.SIGTERM)  # rpi-hwid gave up on a slow --identify
                raise AssertionError("SIGTERM did not stop the read")
            finally:
                os.kill(os.getpid(), signal.SIGTERM)  # a second one does not cut the putting back short
                put_back.append(locks.held == [self.lock])  # pins, PCI COMMAND: still under the lock

    arty = Killed("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    with pytest.raises(SystemExit) as stopped:
        _read({"arty": arty}, tmp_path)
    assert stopped.value.code == 128 + signal.SIGTERM
    assert put_back == [True] and locks.held == []  # the board's finally ran, then its lock was let go
    assert signal.getsignal(signal.SIGTERM) == before
    _read({"arty": Identified("arty", seen=[{"variant": "a7-35", "serial": "A"}])}, tmp_path)
    assert signal.getsignal(signal.SIGTERM) == before


def test_identify_waits_30_s_at_most_and_the_boot_check_without_a_bound():
    import inspect

    from fpgas_online_verify import core, runner

    assert identify.LOCK_WAIT == 30
    assert inspect.signature(core.hold_lock).parameters["timeout"].default is None
    # the boot check waits for its board however long it takes
    assert "hold_lock(board.lock, board.title):" in inspect.getsource(runner)


def test_a_bounded_lock_gives_up_with_busy_and_an_unbounded_one_waits(tmp_path, held_lock):
    import fcntl
    import threading

    from fpgas_online_verify import core

    ticks = iter(range(100))
    with pytest.raises(core.Busy, match="board busy"), \
            core.hold_lock(held_lock, "board", timeout=3, clock=lambda: next(ticks), sleep=lambda s: None):  # fmt: skip
        pass
    free = tmp_path / "free.lock"
    with core.hold_lock(free, "board", timeout=3):  # free: taken at once
        pass
    other = open(free, "w")  # noqa: SIM115
    fcntl.flock(other, fcntl.LOCK_EX)
    threading.Timer(0.3, other.close).start()
    with core.hold_lock(free, "board"):  # no bound: it waits until the other user lets go
        pass


class Probed(Identified):
    """A board found only by driving its pins (as the NeTV2's JTAG scan): its probe checks its lock is held."""

    def __init__(self, name, locks, **kw):
        super().__init__(name, probes=True, **kw)
        self.locks = locks

    def probe(self, host):
        assert self.lock in self.locks.held, "a board's pins were driven before its lock was held"
        return super().probe(host)

    def identify(self, host, found, options):
        assert self.lock in self.locks.held
        return super().identify(host, found, options)


def test_a_board_found_by_driving_its_pins_is_looked_for_under_its_lock(tmp_path, locks):
    netv2 = Probed("netv2", locks, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    doc, _ = _read({"netv2": netv2}, tmp_path)  # configured
    assert netv2.probe_calls == 1 and [b["board"] for b in doc["boards"]] == ["netv2"]
    assert locks.taken == [netv2.lock, netv2.lock]  # taken before the scan, let go, and taken again for the read
    locks.taken.clear()
    netv2 = Probed("netv2", locks, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    doc, _ = _read_auto({"arty": Identified("arty"), "netv2": netv2}, tmp_path)  # auto: nothing seen, so probed
    assert netv2.probe_calls == 1 and [b["board"] for b in doc["boards"]] == ["netv2"]
    assert locks.taken == [netv2.lock, netv2.lock] and locks.held == []


def test_identify_holds_one_boards_lock_at_a_time(tmp_path, monkeypatch):
    # A weak claim seen (a Xilinx PCIe design the Acorn module cannot name) makes `auto` probe the NeTV2 as well.
    # Holding the NeTV2's lock from its scan through the Acorn's read would take acorn under netv2, the reverse
    # of rpi-hwid's acorn < arty < netv2: the NeTV2's lock is let go after the scan, before the Acorn's is taken.
    log = []
    locks = Locks(log)
    monkeypatch.setattr(identify, "hold_lock", locks)
    monkeypatch.delenv(identify.ENV, raising=False)
    acorn = Identified("acorn", seen=[{"variant": "cle-215+", "bdf": "0000:01:00.0"}], weak=True)
    netv2 = Probed("netv2", locks, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    doc, _ = _read_auto({"acorn": acorn, "netv2": netv2}, tmp_path)
    assert [b["board"] for b in doc["boards"]] == ["acorn", "netv2"] and netv2.probe_calls == 1
    assert log == [["lock", netv2.lock], ["unlock", netv2.lock],  # the scan
                   ["lock", acorn.lock], ["unlock", acorn.lock],  # the reads, one board at a time
                   ["lock", netv2.lock], ["unlock", netv2.lock]]  # fmt: skip
    depth = 0
    for op, _ in log:
        depth += 1 if op == "lock" else -1
        assert 0 <= depth <= 1  # never two boards' locks at once


def test_a_busy_board_found_by_driving_its_pins_is_never_driven(tmp_path, held_lock, monkeypatch):
    monkeypatch.delenv(identify.ENV, raising=False)

    class Busy(LockedAt):
        def __init__(self, *a, **kw):
            super().__init__(*a, probes=True, **kw)

    netv2 = Busy("netv2", held_lock, probed=[{"variant": "a7-35"}], label_fields=("idcode",))
    doc, gaps = _read({"netv2": netv2}, tmp_path, lock_wait=0.2)
    assert netv2.probe_calls == 0 and netv2.identified == []
    assert doc["boards"] == [{"board": "netv2", "kind": "netv2"}] and gaps == ["netv2: idcode: board busy"]
    netv2 = Busy("netv2", held_lock, probed=[{"variant": "a7-35"}], label_fields=("idcode",))
    doc, gaps = identify.read({"mode_dir": _auto_dir(tmp_path), "admin_dir": tmp_path / "admin", "lock_wait": 0.2,
                               "boot_report": tmp_path / "v.json"}, {"netv2": netv2}, usb=[], pci=[])  # fmt: skip
    assert netv2.probe_calls == 0 and doc["boards"] == [{"board": "netv2", "kind": "netv2"}]
    assert gaps == ["netv2: idcode: board busy"]


def test_a_busy_board_is_not_dropped_when_a_weak_claim_was_seen(tmp_path, held_lock, monkeypatch, capsys):
    # A Xilinx PCIe design the Acorn module cannot name (a weak claim) makes `auto` probe as well; a NeTV2 whose
    # lock is busy then could not be looked for. runner.find keeps the weak claim and says the probe failed only
    # in its `how`: --identify must still put the NeTV2 in the document, as busy, and exit 1.
    monkeypatch.delenv(identify.ENV, raising=False)
    acorn = LockedAt("acorn", tmp_path / "acorn.lock", seen=[{"variant": "cle-215+", "bdf": "0000:01:00.0"}],
                     weak=True)  # fmt: skip
    netv2 = LockedAt("netv2", held_lock, probes=True, probed=[{"variant": "a7-35"}], label_fields=("idcode",))
    options = {"mode_dir": _auto_dir(tmp_path), "admin_dir": tmp_path / "admin", "lock_wait": 0.2,
               "boot_report": tmp_path / "v.json"}  # fmt: skip
    doc, gaps = identify.read(options, {"acorn": acorn, "netv2": netv2}, usb=[], pci=[])
    assert netv2.probe_calls == 0 and netv2.identified == [] and acorn.identified == ["acorn"]
    assert [b["board"] for b in doc["boards"]] == ["acorn", "netv2"]
    assert doc["boards"][1] == {"board": "netv2", "kind": "netv2"} and gaps == ["netv2: idcode: board busy"]
    netv2 = LockedAt("netv2", held_lock, probes=True, probed=[{"variant": "a7-35"}])  # no label fields: still not whole
    assert identify.run(options, boards={"acorn": acorn, "netv2": netv2}) == 1
    out = capsys.readouterr()
    assert [b["board"] for b in json.loads(out.out)["boards"]] == ["acorn", "netv2"]
    assert "--identify: netv2: read: board busy" in out.err


def test_a_busy_board_lists_only_the_fields_it_is_missing(tmp_path, held_lock, monkeypatch):
    # Found by its JTAG scan, the NeTV2 already has its IDCODE (and the decoded part) in the document: busy for
    # its read, only the fields not there are missing. A board whose finding gave every field is still not whole.
    monkeypatch.delenv(identify.ENV, raising=False)
    found = {"variant": "a7-35", "idcode": "0x0362d093"}
    netv2 = LockedAt("netv2", held_lock, seen=[found], label_fields=("idcode", "dna", "flash_jedec"))
    doc, gaps = _read({"netv2": netv2}, tmp_path, lock_wait=0.2)
    assert doc["boards"][0]["idcode"] == "0x0362d093" and "dna" not in doc["boards"][0]
    assert gaps == ["netv2: dna: board busy", "netv2: flash_jedec: board busy"]
    fomu = LockedAt("fomu", held_lock, seen=[{"variant": "evt", "serial": "F"}], label_fields=("serial",))
    doc, gaps = _read({"fomu": fomu}, tmp_path, lock_wait=0.2)
    assert doc["boards"][0]["serial"] == "F" and gaps == ["fomu: read: board busy"]


def test_a_failed_look_is_not_lost_when_a_weak_claim_was_seen(tmp_path, locks, capsys):
    # runner.find keeps a weak claim when the NeTV2's probe fails and says so only in its `how`: --identify must
    # still put the NeTV2 in the document, its fields missing for the probe's reason, and exit 1 saying why.
    class Stuck(Probed):
        def probe(self, host):
            super().probe(host)
            raise Problem("error", "after the NeTV2's JTAG scan: GPIO4 left driven")

    def boards():
        acorn = Identified("acorn", seen=[{"variant": "cle-215+", "bdf": "0000:01:00.0"}], weak=True)
        return {"acorn": acorn, "netv2": Stuck("netv2", locks, label_fields=("idcode", "dna"))}

    reason = "error: after the NeTV2's JTAG scan: GPIO4 left driven"
    doc, gaps = _read_auto(boards(), tmp_path)
    assert [b["board"] for b in doc["boards"]] == ["acorn", "netv2"]
    assert doc["boards"][1] == {"board": "netv2", "kind": "netv2"}
    assert gaps == [f"netv2: idcode: {reason}", f"netv2: dna: {reason}"]
    options = {"mode_dir": _auto_dir(tmp_path), "admin_dir": tmp_path / "admin", "boot_report": tmp_path / "v.json"}
    capsys.readouterr()
    assert identify.run(options, boards=boards()) == 1
    out = capsys.readouterr()
    assert [b["board"] for b in json.loads(out.out)["boards"]] == ["acorn", "netv2"]
    assert f"--identify: netv2: idcode: {reason}" in out.err
    # configured for the NeTV2 alone, the failed look is said once, by the board
    doc, gaps = _read({"netv2": Stuck("netv2", locks, label_fields=("idcode",))}, tmp_path)
    assert doc["boards"] == [{"board": "netv2", "kind": "netv2"}] and gaps == [f"netv2: idcode: {reason}"]


def _unopenable(how, lock, monkeypatch):
    """Make `lock` a lock file that cannot be opened: a dangling symlink, or one whose open is refused (EACCES)."""
    from fpgas_online_verify import core

    if how == "dangling symlink":
        lock.symlink_to(lock.parent / "nowhere")
        return "is a symlink"
    lock.write_text("")
    real = core.os.open

    def refusing(path, flags, mode=0o777):
        if str(path) == str(lock):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, flags, mode)

    monkeypatch.setattr(core.os, "open", refusing)
    return "Permission denied"


@pytest.mark.parametrize("how", ["dangling symlink", "permission error"])
def test_a_lock_that_cannot_be_opened_is_a_failed_look_not_lost(tmp_path, monkeypatch, capsys, how):
    # The NeTV2's lock cannot be opened, so it is never looked for (its pins never driven). Beside a weak claim,
    # runner.find keeps the claim and says so only in its `how`: --identify must still put the NeTV2 in the
    # document, its fields missing for the lock's reason, and exit 1. Configured for the NeTV2 alike.
    monkeypatch.delenv(identify.ENV, raising=False)
    lock = tmp_path / "netv2.lock"
    said = _unopenable(how, lock, monkeypatch)

    def boards():
        acorn = LockedAt("acorn", tmp_path / "acorn.lock", seen=[{"variant": "cle-215+", "bdf": "0000:01:00.0"}],
                         weak=True)  # fmt: skip
        netv2 = LockedAt("netv2", lock, probes=True, probed=[{"variant": "a7-35"}], label_fields=("idcode", "dna"))
        return {"acorn": acorn, "netv2": netv2}

    options = {"mode_dir": _auto_dir(tmp_path), "admin_dir": tmp_path / "admin", "lock_wait": 0.2,
               "boot_report": tmp_path / "v.json"}  # fmt: skip
    found = boards()
    doc, gaps = identify.read(options, found, usb=[], pci=[])
    assert found["netv2"].probe_calls == 0 and found["acorn"].identified == ["acorn"]
    assert [b["board"] for b in doc["boards"]] == ["acorn", "netv2"]
    assert doc["boards"][1] == {"board": "netv2", "kind": "netv2"}
    assert [g.split(": ")[:2] for g in gaps] == [["netv2", "idcode"], ["netv2", "dna"]]
    assert all(str(lock) in g and said in g for g in gaps)
    capsys.readouterr()
    assert identify.run(options, boards=boards()) == 1
    out = capsys.readouterr()
    assert [b["board"] for b in json.loads(out.out)["boards"]] == ["acorn", "netv2"]
    assert "--identify: netv2: idcode: error: " in out.err and str(lock) in out.err
    # configured for the NeTV2 alone: the board is in the document, unread, each field said once
    netv2 = boards()["netv2"]
    doc, gaps = _read({"netv2": netv2}, tmp_path, lock_wait=0.2)
    assert netv2.probe_calls == 0 and doc["boards"] == [{"board": "netv2", "kind": "netv2"}]
    assert len(gaps) == 2 and all(g.startswith("netv2: ") and said in g for g in gaps)


def test_the_netv2_is_scanned_under_its_lock_and_its_pins_put_back_before_it_is_let_go(tmp_path, monkeypatch):
    log = []
    monkeypatch.setattr(identify, "hold_lock", Locks(log))
    monkeypatch.delenv(identify.ENV, raising=False)
    run = Runner([("pinctrl get", (0, "4: op dh pn | hi\n17: ip pu | hi\n27: ip pd | lo\n22: ip pd | lo\n")),
                  ("init; exit", (0, "tap/device found: 0x03631093"))])  # fmt: skip

    def logged(argv, timeout, **kw):
        log.append([str(a) for a in argv][:3])
        return run(argv, timeout, **kw)

    probe = type(NETV2).probe  # patched on the class, so undo leaves nothing on the board object (#510)
    monkeypatch.setattr(type(NETV2), "probe", lambda self, *a, **k: probe(self, *a, runner=logged, **k))
    monkeypatch.setattr(type(NETV2), "facts", lambda self, port=None: _host(NETV2))
    doc, _ = _read({"netv2": NETV2}, tmp_path)
    assert doc["boards"][0]["idcode"] == "0x03631093"
    assert log == [["lock", NETV2.lock], ["pinctrl", "get", "4,17,27,22"], ["openocd", "-c", log[2][2]],
                   ["pinctrl", "set", "4"], ["pinctrl", "set", "17"], ["pinctrl", "set", "22"],
                   ["pinctrl", "set", "27"], ["unlock", NETV2.lock],
                   ["lock", NETV2.lock], ["unlock", NETV2.lock]]  # fmt: skip
    assert run.calls[2] == ["pinctrl", "set", "4", "ip", "pn"]  # left driven by openocd: back to an input


def _auto_dir(tmp_path):
    mode = tmp_path / "mode"
    mode.mkdir(exist_ok=True)
    (mode / "auto.ini").write_text("[verify]\nfpga-board = auto\n")
    return mode


def _read_auto(boards, tmp_path):
    mode = tmp_path / "mode"
    mode.mkdir(exist_ok=True)
    (mode / "auto.ini").write_text("[verify]\nfpga-board = auto\n")
    return identify.read({"mode_dir": mode, "admin_dir": tmp_path / "admin", "boot_report": tmp_path / "v.json"},
                         boards, usb=[], pci=[])  # fmt: skip


def test_no_board_found_is_an_empty_document_and_says_why(tmp_path, locks):
    arty = Identified("arty")
    doc, gaps = _read({"arty": arty}, tmp_path)
    assert doc["boards"] == [] and gaps and gaps[0].startswith("missing: no Arty found")


def test_run_prints_one_document_and_exits_0_only_when_every_field_was_read(tmp_path, locks, capsys):
    whole = Identified("arty", seen=[{"variant": "a7-35", "serial": "A"}], read={"idcode": "0x0362d093"},
                       label_fields=("idcode",))  # fmt: skip
    options = {"board": "arty", "boot_report": tmp_path / "v.json"}
    assert identify.run(options, boards={"arty": whole}) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["boards"][0]["idcode"] == "0x0362d093" and out.err == ""
    part = Identified("arty", seen=[{"variant": "a7-35", "serial": "A"}], read={"idcode_error": "no chain"},
                      label_fields=("idcode", "dna"))  # fmt: skip
    assert identify.run(options, boards={"arty": part}) == 1
    out = capsys.readouterr()
    assert json.loads(out.out)["boards"][0]["idcode_error"] == "no chain"  # printed all the same
    # each field with why: a read that failed says its own error
    assert out.err.splitlines() == ["fpgas-verify --identify: arty: idcode: no chain",
                                    "fpgas-verify --identify: arty: dna: not read"]  # fmt: skip
    flash = Identified("arty", seen=[{"variant": "a7-35", "serial": "A"}], read={"flash_error": "no bridge"},
                       label_fields=("dna",))  # fmt: skip
    assert identify.run(options, boards={"arty": flash}) == 1
    assert capsys.readouterr().err.splitlines() == ["fpgas-verify --identify: arty: dna: not read",
                                                    "fpgas-verify --identify: arty: flash: no bridge"]  # fmt: skip


def test_a_board_whose_read_crashes_is_not_whole_and_the_others_are_still_read(tmp_path, locks):
    class Broken(Identified):
        def identify(self, host, found, options):
            raise RuntimeError("bug")

    a = Broken("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    f = Identified("fomu", seen=[{"variant": "evt", "serial": "F"}])
    doc, gaps = _read_auto({"arty": a, "fomu": f}, tmp_path)
    assert [b["board"] for b in doc["boards"]] == ["arty", "fomu"]
    assert gaps == ["arty: read: the read crashed: RuntimeError: bug"]
    a = Broken("arty", seen=[{"variant": "a7-35", "serial": "A"}], label_fields=("idcode",))
    assert _read({"arty": a}, tmp_path)[1] == ["arty: idcode: the read crashed: RuntimeError: bug"]


# -- the boot report -----------------------------------------------------------------------------------------


def _boot_report(tmp_path, *identities):
    path = tmp_path / "verify.json"
    path.write_text(json.dumps({"schema_version": 2, "boards": [{"board": "arty", "identity": i} for i in identities]}))
    return path


ARTY_BOOT = {"board": "arty", "kind": "arty", "serial": "210319B", "idcode": "0x0362d093", "dna": "0x0011223344556677",
             "flash_jedec": "0xc22018", "flash_uid": "0123456789abcdef", "flash_source": "jtag"}  # fmt: skip


def test_what_only_a_loaded_design_reads_comes_from_the_boot_report_of_the_same_board(tmp_path, locks):
    _boot_report(tmp_path, ARTY_BOOT)
    arty = Identified("arty", seen=[ARTY_FOUND], read={"idcode": "0x0362d093"}, report_fields=("flash",))
    (board,) = _read({"arty": arty}, tmp_path)[0]["boards"]
    assert board["flash_jedec"] == "0xc22018" and board["flash_uid"] == "0123456789abcdef"
    assert board["from_report"] == ["flash_jedec", "flash_source", "flash_uid"]
    assert "dna" not in board  # only the report fields: a DNA is read live or not at all


def test_another_boards_boot_report_is_never_used(tmp_path, locks):
    _boot_report(tmp_path, {**ARTY_BOOT, "serial": "OTHER"})
    arty = Identified("arty", seen=[ARTY_FOUND], report_fields=("flash",))
    (board,) = _read({"arty": arty}, tmp_path)[0]["boards"]
    assert "flash_jedec" not in board and "from_report" not in board


def test_a_board_known_only_by_its_idcode_takes_nothing_from_the_boot_report(tmp_path, locks):
    netv2_boot = {"board": "netv2", "kind": "netv2", "idcode": "0x0362d093", "flash_jedec": "0xc22018"}
    _boot_report(tmp_path, netv2_boot)
    netv2 = Identified("netv2", seen=[{"variant": "a7-35", "idcode": "0x0362d093"}], read={"idcode": "0x0362d093"},
                       label_fields=("idcode", "flash_jedec"), report_fields=("flash",))  # fmt: skip
    doc, gaps = _read({"netv2": netv2}, tmp_path)
    (board,) = doc["boards"]
    assert board["kind"] == "netv2" and board["idcode"] == "0x0362d093"  # the same part, maybe not the same board
    assert "flash_jedec" not in board and "from_report" not in board
    assert gaps == ["netv2: flash_jedec: no board-unique match in the boot report"]


def test_a_netv2_whose_dna_was_read_live_matches_the_boot_report_by_dna(tmp_path, locks):
    netv2_boot = {"board": "netv2", "kind": "netv2", "idcode": "0x0362d093", "dna": DNA, "flash_jedec": "0xc22018"}
    _boot_report(tmp_path, netv2_boot)
    found = {"variant": "a7-35", "idcode": "0x0362d093"}
    for dna, jedec in [(DNA, "0xc22018"), ("0x0011223344556677", None)]:  # this board, then another of the part
        netv2 = Identified("netv2", seen=[found], read={"idcode": "0x0362d093", "dna": dna},
                           label_fields=("idcode", "dna", "flash_jedec"), report_fields=("flash",))  # fmt: skip
        (board,) = _read({"netv2": netv2}, tmp_path)[0]["boards"]
        assert board.get("flash_jedec") == jedec


def test_the_arty_matches_by_usb_serial_and_the_acorn_by_pci_slot(tmp_path, locks):
    _boot_report(tmp_path, {**ARTY_BOOT, "idcode": "0x0362d093"},
                 {"board": "acorn", "kind": "acorn", "bdf": "0001:01:00.0", "flash_uid": "aa"})  # fmt: skip
    arty = Identified("arty", seen=[ARTY_FOUND], report_fields=("flash",), label_fields=("flash_uid",))
    assert _read({"arty": arty}, tmp_path)[0]["boards"][0]["flash_uid"] == "0123456789abcdef"
    acorn = Identified("acorn", seen=[{"variant": "cle-215+", "kind": "fpgas-online", "bdf": "0001:01:00.0"}],
                       report_fields=("flash",))  # fmt: skip
    (board,) = _read({"acorn": acorn}, tmp_path)[0]["boards"]
    assert board["from_report"] == ["flash_uid"]
    other = Identified("arty", seen=[{**ARTY_FOUND, "serial": "OTHER"}], report_fields=("flash",),
                       label_fields=("flash_uid",))  # fmt: skip
    assert _read({"arty": other}, tmp_path)[1] == ["arty: flash_uid: this board is not in the boot report"]


def test_a_live_read_is_never_replaced_by_the_report(tmp_path, locks):
    _boot_report(tmp_path, ARTY_BOOT)
    arty = Identified("arty", seen=[ARTY_FOUND], read={"flash_jedec": "0xef4018"}, report_fields=("flash",))
    (board,) = _read({"arty": arty}, tmp_path)[0]["boards"]
    assert board["flash_jedec"] == "0xef4018" and "flash_jedec" not in board["from_report"]


TT_USB = [{"vendor": "2e8a", "product": "0005", "serial": "E661", "path": "1-2"}]
TT_BOOT = {"board": "tt", "kind": "tt", "variant": "tt-fpga", "serial": "E661", "usb": "1-2", "usb_serial": "E661",
           "mcu": "RP2350", "shuttle": None, "chip": "fpga", "repo": None, "commit": None,
           "demoboard": "TTDBv3 [3.2]", "demoboard_version": None, "sdk": "v3.1.0"}  # fmt: skip
TT_REPORT_FIELDS = ["chip", "commit", "demoboard", "demoboard_version", "mcu", "repo", "sdk", "shuttle", "variant"]


def _read_tt(tmp_path, usb=TT_USB):
    from fpgas_online_verify.boards.tt_fpga import BOARD as TT

    return identify.read({"board": "tt", "boot_report": tmp_path / "verify.json"}, {"tt": TT}, usb=usb, pci=[])


def test_a_fomu_on_the_header_takes_its_flash_ids_from_the_boot_report_of_the_one_fomu_there(tmp_path, locks):
    """#200: a Fomu has no USB serial, DNA or PCI slot, and reading its flash resets it, so --identify takes its
    label (flash_uid) from the boot report: one per host, since it sits on the Pi's header."""
    from fpgas_online_verify.boards.fomu import BOARD as FOMU

    fomu_boot = {"board": "fomu", "kind": "fomu", "variant": "evt", "flash_jedec": "0xef7018",
                 "flash_uid": "e467286593241321", "flash_source": "header"}  # fmt: skip
    _boot_report(tmp_path, ARTY_BOOT, fomu_boot)
    fomu = Identified("fomu", seen=[{"variant": "evt", "cdone": "hi"}], label_fields=FOMU.label_fields,
                      report_fields=FOMU.report_fields)  # fmt: skip
    fomu.one_per_host = FOMU.one_per_host
    doc, gaps = _read({"fomu": fomu}, tmp_path)
    (board,) = doc["boards"]
    assert board["flash_uid"] == "e467286593241321" and gaps == []
    assert board["from_report"] == ["flash_jedec", "flash_source", "flash_uid"]
    # no Fomu in the report, or two (which no Pi has): nothing is taken
    _boot_report(tmp_path, ARTY_BOOT)
    assert _read({"fomu": fomu}, tmp_path)[1] == ["fomu: flash_uid: this board is not in the boot report"]
    _boot_report(tmp_path, fomu_boot, {**fomu_boot, "flash_uid": "00"})
    assert _read({"fomu": fomu}, tmp_path)[1] == ["fomu: flash_uid: no board-unique match in the boot report"]
    # a board that is not one per host still needs a board-unique key
    fomu.one_per_host = False
    _boot_report(tmp_path, fomu_boot)
    assert _read({"fomu": fomu}, tmp_path)[1] == ["fomu: flash_uid: no board-unique match in the boot report"]


def test_the_tt_boards_rpi_hwid_fields_come_from_the_boot_report_by_its_usb_serial(tmp_path, locks):
    _boot_report(tmp_path, {**TT_BOOT, "usb_serial": "OTHER", "serial": "OTHER", "mcu": "RP2040"}, TT_BOOT)
    doc, gaps = _read_tt(tmp_path)
    (board,) = doc["boards"]
    assert board == {**TT_BOOT, "from_report": TT_REPORT_FIELDS} and gaps == []
    assert locks.taken == ["/run/fpgas-online/tt-fpga.lock"]  # the board's lock: nothing else is run


def test_a_tt_board_whose_boot_check_had_no_rpi_hwid_says_so_and_is_not_whole(tmp_path, locks):
    from fpgas_online_verify.boards import tt_fpga

    note = {"tinytapeout_note": tt_fpga.NOT_INSTALLED}
    _boot_report(tmp_path, {k: v for k, v in TT_BOOT.items() if k not in TT_REPORT_FIELDS} | note)
    doc, gaps = _read_tt(tmp_path)
    (board,) = doc["boards"]
    assert board["tinytapeout_note"] == tt_fpga.NOT_INSTALLED and board["from_report"] == ["tinytapeout_note"]
    assert board["usb_serial"] == "E661"  # read live: the site drops a TT board without one
    assert gaps == [f"tt: {f}: not read" for f in ("mcu", "chip", "demoboard", "demoboard_version", "sdk")]


def test_a_tt_board_whose_boot_read_failed_or_another_tt_board_in_the_report(tmp_path, locks):
    failed = {"tinytapeout_error": "rpi-hwid tinytapeout --json --no-stop-service exited 1: boom"}
    _boot_report(tmp_path, {k: v for k, v in TT_BOOT.items() if k not in TT_REPORT_FIELDS} | failed)
    doc, gaps = _read_tt(tmp_path)
    assert doc["boards"][0]["tinytapeout_error"] == failed["tinytapeout_error"]
    assert gaps[-1] == f"tt: tinytapeout: {failed['tinytapeout_error']}"
    _boot_report(tmp_path, {**TT_BOOT, "usb_serial": "OTHER", "serial": "OTHER"})
    doc, gaps = _read_tt(tmp_path)
    assert "mcu" not in doc["boards"][0] and "from_report" not in doc["boards"][0]
    assert gaps[0] == "tt: mcu: this board is not in the boot report"


def test_no_boot_report_or_a_damaged_one_is_only_the_live_read(tmp_path, locks):
    arty = Identified("arty", seen=[ARTY_FOUND], report_fields=("flash",))
    assert "from_report" not in _read({"arty": arty}, tmp_path)[0]["boards"][0]
    (tmp_path / "verify.json").write_text("{not json")
    assert "from_report" not in _read({"arty": arty}, tmp_path)[0]["boards"][0]


# -- the boards' live reads ----------------------------------------------------------------------------------


def test_the_arty_reads_only_its_idcode_and_dna_and_loads_nothing(tmp_path):
    run = Runner()
    out = ARTY.identify(_host(ARTY), ARTY_FOUND, {"board_key": "arty"}, runner=run)
    assert run.calls == [["openFPGALoader", "-b", "arty", "--detect", "--verbose-level", "2"],
                         ["openFPGALoader", "-b", "arty", "--read-dna"]]  # fmt: skip
    assert out == {
        "board": "arty", "kind": "arty", "variant": "a7-35", "serial": "210319B", "usb": "1-1",
        "idcode": "0x0362d093", "idcode_version": 0, "idcode_part_number": "0x362d",
        "idcode_manufacturer_id": "0x049", "idcode_manufacturer": "Xilinx", "idcode_device": "XC7A35T",
        "dna": DNA,
    }  # fmt: skip
    assert ARTY.report_fields == ("flash",)
    # whole but for the flash, whose identity only the boot check reads (the bridge replaces the running design)
    assert identify.missing(ARTY, out) == [("flash_jedec", "not read"), ("flash_uid_state", "not read")]


def test_an_arty_whose_dna_cannot_be_read_says_why_in_dna_error(tmp_path):
    run = Runner([("--read-dna", (1, "Error: Failed to claim FPGA device: unable to open ftdi device\n"))])
    out = ARTY.identify(_host(ARTY), ARTY_FOUND, {"board_key": "arty"}, runner=run)
    assert "dna" not in out and out["idcode"] == "0x0362d093"
    assert out["dna_error"] == ("openFPGALoader --read-dna read no device DNA (exit 1): "
                                "Error: Failed to claim FPGA device: unable to open ftdi device")  # fmt: skip
    assert ("dna", out["dna_error"]) in identify.missing(ARTY, out)


def test_an_arty_with_no_jtag_chain_is_an_idcode_error(tmp_path):
    run = Runner([("--detect", (1, "JTAG init failed"))])
    out = ARTY.identify(_host(ARTY), ARTY_FOUND, {"board_key": "arty"}, runner=run)
    assert "(exit 1)" in out["idcode_error"] and "idcode" not in out  # the check's own reason (testbench.jtag)


def test_the_netv2_uses_the_idcode_its_scan_found_and_reads_only_its_dna():
    run = Runner()
    scan = {"tool": "openocd", "exit": 0, "output": ["tap/device found: 0x13631093"]}
    found = {"variant": "a7-100", "idcode": "0x13631093", "idcodes": ["0x13631093"], "idcode_scan": scan}
    out = NETV2.identify(_host(NETV2), found, {"board_key": "netv2"}, runner=run)
    assert out["idcode"] == "0x13631093" and out["idcode_device"] == "XC7A100T" and out["dna"] == DNA
    # no second scan: only the DNA read, on the same pins, which go back as they were found
    assert run.calls[0] == ["pinctrl", "get", "4,17,27,22"]
    assert run.calls[1] == ["openFPGALoader", "--cable", "libgpiod", "--pins", "27:22:4:17", "--read-dna"]
    assert [c[:3] for c in run.calls[2:]] == [["pinctrl", "set", g] for g in ("4", "17", "22", "27")]


def test_the_acorn_reads_the_same_identity_as_its_check_without_reading_a_slot_or_writing(tmp_path, images,
                                                                                           monkeypatch):  # fmt: skip
    monkeypatch.setattr(sf, "SLOT_SIZE", 0x14000)
    full = Rig(tmp_path / "a", images).check(board_key="acorn")["identity"]
    rig = Rig(tmp_path / "b", images)
    live = ACORN.identify({}, rig.found(), rig.options(board_key="acorn"))
    assert live == full
    assert live["dna"] == "0x0054b48664b04854" and live["idcode"] == "0x13636093"
    assert live["flash_jedec"] == "0x010219" and live["flash_extended_id"] == "0x4d0180"
    assert sf.READ4 not in rig.soc.flash.opcodes  # identity only: no page of either slot is read
    assert not set(rig.soc.flash.opcodes) & WRITES
    assert all(not c[0].startswith("openFPGALoader") or "--detect" in c or "--read-dna" in c for c in rig.pi.calls)
    assert rig.events == []  # nothing is sent to the fleet
    assert not [f for f in ACORN.label_fields if f not in live]


def test_the_acorn_writes_only_the_spi_master_and_chip_select_over_bar0(tmp_path, images):
    from fpgas_online_verify.boards.acorn import check

    rig = Rig(tmp_path, images)
    written, write = [], rig.soc.write
    rig.soc.write = lambda addr, value: written.append(addr) or write(addr, value)
    live = ACORN.identify({}, rig.found(), rig.options(board_key="acorn"))
    assert live["flash_jedec"] == "0x010219" and written  # the flash's RDID and OTPR were sent
    assert live["flash_sfdp"] == "none" and 0x5A in rig.soc.flash.opcodes  # and Read SFDP, through the same writes
    assert set(written) <= check.IDENTIFY_WRITES
    assert fk.REGS["ctrl_scratch"] - 4 not in written  # ctrl_reset, the CSR before ctrl_scratch


def test_identify_refuses_any_other_write_ctrl_reset_above_all():
    from fpgas_online_verify.boards.acorn import check

    written = []

    class Bus:
        def read(self, addr):
            return 0

        def write(self, addr, value):
            written.append(addr)

    bus = check.IdentifyBus(Bus())
    ctrl_reset = fk.REGS["ctrl_scratch"] - 4
    for addr in (ctrl_reset, fk.REGS["ctrl_scratch"], fk.REGS["p2_gpio_oe"]):
        with pytest.raises(Problem, match="refused to write CSR"):
            bus.write(addr, 1)
    bus.write(sf.FLASH_CS_N, 1)
    assert written == [sf.FLASH_CS_N]


def test_the_acorn_never_touches_the_flash_of_a_build_it_does_not_know(tmp_path, images):
    rig = Rig(tmp_path, images, identifier="fpgas-online Acorn PCIe SoC cle-215+ 2026-10-01 09:00:00")
    live = ACORN.identify({}, rig.found(), rig.options(board_key="acorn"))
    assert not rig.soc.flash_touched and "flash" not in live


def test_the_acorn_never_opens_the_bar_of_a_factory_board(tmp_path, images):
    rig = Rig(tmp_path, images, ids=fk.FACTORY)
    live = ACORN.identify({}, rig.found(), rig.options(board_key="acorn", open_bar=fk.refuse))
    assert live["kind"] == "acorn" and "flash" not in live and "identifier" not in live
    assert live["dna"] == "0x0054b48664b04854"  # over P1 JTAG, which needs nothing of the design


def test_the_acorn_binds_a_driver_it_unbound_again(tmp_path, images):
    rig = Rig(tmp_path, images, driver="litepcie")
    ACORN.identify({}, rig.found(), rig.options(board_key="acorn"))
    assert (tmp_path / "sys" / "drivers" / "litepcie" / "bind").read_text() == "0001:01:00.0"


def test_fpgas_acorn_debug_identify_prints_what_fpgas_acorn_verify_identify_does(monkeypatch, capsys):
    monkeypatch.delenv(identify.ENV, raising=False)
    asked = []

    def read(options, boards=None, usb=None, pci=None):
        asked.append((options.get("board"), sorted(boards)))
        return identity.document([{"board": "acorn", "kind": "acorn"}], read_at="2026-10-02T00:00:00+00:00"), []

    monkeypatch.setattr(identify, "read", read)
    assert cli.board_main(["--identify"], "fpgas-acorn-verify") == 0
    verify_out = capsys.readouterr().out
    assert cli.board_main(["identify"], "fpgas-acorn-debug") == 0
    assert capsys.readouterr().out == verify_out
    assert asked == [("acorn", ["acorn"])] * 2
    assert debug.commands(ACORN)["identify"][0] is debug.acorn_identify


def test_identify_cannot_be_given_with_update_or_test(monkeypatch, capsys):
    monkeypatch.delenv(identify.ENV, raising=False)
    for argv in (["--identify", "--update"], ["--identify", "--test", "flash"]):
        with pytest.raises(SystemExit):
            cli.board_main(argv, "fpgas-acorn-verify")


# -- nesting -------------------------------------------------------------------------------------------------


def _outer(tmp_path):
    """The outer run's document: the golden fixture."""
    return GOLDEN


def forbid_hardware(monkeypatch):
    """Patch every lock, board module and board method to fail the test.

    The boards' methods are patched on their classes, never on the board objects (#510): Board.facts is patched
    first, so an object's getattr would record that patch as the old value, and monkeypatch's undo would leave it
    on the object for every later test. A class's old value is read from its own __dict__, so a method it only
    inherits is deleted again on undo."""

    def no(*a, **k):
        raise AssertionError("nested --identify must not touch locks, boards or hardware")

    for target in ("fpgas_online_verify.cli.installed", "fpgas_online_verify.identify.installed",
                   "fpgas_online_verify.identify.hold_lock", "fpgas_online_verify.runner.hold_lock",
                   "fpgas_online_verify.debug.hold_lock", "fpgas_online_verify.identify.read",
                   "fpgas_online_verify.runner.run", "fpgas_online_verify.debug.run",
                   "fpgas_online_verify.core.pci_devices", "fpgas_online_verify.core.usb_devices",
                   "fpgas_online_verify.board.Board.identify", "fpgas_online_verify.board.Board.check",
                   "fpgas_online_verify.board.Board.find", "fpgas_online_verify.board.Board.facts"):  # fmt: skip
        monkeypatch.setattr(target, no)
    # A method left on a board object by an earlier test would shadow the class's patch: fail loud instead.
    left = [f"{type(b).__name__}.{name}" for b in (ACORN, ARTY) for name in UNTOUCHABLE_METHODS if name in vars(b)]
    assert not left, f"an earlier test left {left} on the board object: patch the board's class instead (#510)"
    for name in UNTOUCHABLE_METHODS:
        for board in (ACORN, ARTY):
            monkeypatch.setattr(type(board), name, no, raising=False)


UNTOUCHABLE_METHODS = ("check", "identify", "find", "spot", "facts")


@pytest.fixture
def untouchable(monkeypatch):
    """Nothing but the file may be used: any lock, board module or board method fails the test."""
    forbid_hardware(monkeypatch)


def test_forbid_hardware_leaves_nothing_behind_after_undo():
    """#510: the patches are undone in full. They once left Board.facts's patch on the Acorn board object, and
    tests/test_acorn_verify.py's no-PCI-bus test then failed when this file ran first."""
    boards = (ACORN, ARTY)
    objects = {board: dict(vars(board)) for board in boards}
    methods = {(board, name): getattr(type(board), name, None) for board in boards for name in UNTOUCHABLE_METHODS}
    patch = pytest.MonkeyPatch()
    forbid_hardware(patch)
    with pytest.raises(AssertionError, match="must not touch"):
        ACORN.facts(None)
    patch.undo()
    assert {board: dict(vars(board)) for board in boards} == objects
    assert all(getattr(type(board), name, None) is method for (board, name), method in methods.items())


@pytest.mark.parametrize(("main", "argv", "prog"), [
    (cli.verify_main, ["--identify"], None),
    (cli.verify_main, ["--identify", "--board", "acorn"], None),
    (cli.board_main, ["--identify"], "fpgas-acorn-verify"),
    (cli.board_main, ["--identify"], "fpgas-arty-verify"),
    (cli.board_main, ["identify"], "fpgas-acorn-debug"),
])  # fmt: skip
def test_nested_identify_prints_the_outer_document_byte_for_byte_and_touches_nothing(
    main, argv, prog, tmp_path, monkeypatch, untouchable, capsysbinary
):
    outer = _outer(tmp_path)
    monkeypatch.setenv(identify.ENV, str(outer))
    assert (main(argv) if prog is None else main(argv, prog)) == 0
    assert capsysbinary.readouterr().out == outer.read_bytes()


@pytest.mark.parametrize(("main", "argv", "prog"), [
    (cli.verify_main, [], None),
    (cli.verify_main, ["--update"], None),
    (cli.verify_main, ["--list"], None),
    (cli.verify_main, ["--test", "flash"], None),
    (cli.verify_main, ["--label"], None),
    (cli.verify_main, ["--label", "--list"], None),
    (cli.board_main, [], "fpgas-acorn-verify"),
    (cli.board_main, ["detect"], "fpgas-acorn-debug"),
    (cli.board_main, ["identify"], "fpgas-arty-debug"),
])  # fmt: skip
def test_nested_every_other_mode_refuses(main, argv, prog, tmp_path, monkeypatch, untouchable, capsys):
    monkeypatch.setenv(identify.ENV, str(_outer(tmp_path)))
    assert (main(argv) if prog is None else main(argv, prog)) == 2
    out = capsys.readouterr()
    assert out.out == "" and "only --identify may run" in out.err


@pytest.mark.parametrize(("content", "why"), [
    (None, "cannot read"),
    ("{not json", "is not JSON"),
    ("[]", "is not an identity document"),
    ('{"schema": "rpi-hwid/label-input", "identity_version": 1, "boards": []}', "is not an identity document"),
    ('{"schema": "fpgas-verify/identity", "identity_version": 2, "boards": []}', "identity_version 2"),
    ('{"schema": "fpgas-verify/identity", "identity_version": "1", "boards": []}', "identity_version '1'"),
    ('{"schema": "fpgas-verify/identity", "identity_version": true, "boards": []}', "identity_version True"),
    ('{"schema": "fpgas-verify/identity", "identity_version": 1}', "no list of boards"),
])  # fmt: skip
def test_nested_a_missing_or_bad_document_is_an_error_and_never_the_hardware(
    content, why, tmp_path, monkeypatch, untouchable, capsys
):
    path = tmp_path / "identity-1.json"
    if content is not None:
        path.write_text(content)
    monkeypatch.setenv(identify.ENV, str(path))
    assert cli.verify_main(["--identify"]) == 1
    out = capsys.readouterr()
    assert out.out == "" and why in out.err


def test_an_empty_variable_is_not_nested(tmp_path, monkeypatch):
    monkeypatch.setenv(identify.ENV, "")
    assert identify.outer_path() is None
    ran = []
    monkeypatch.setattr(identify, "run", lambda options, prog="fpgas-verify", boards=None: ran.append(prog) or 0)
    monkeypatch.setattr(cli.runner, "run", lambda options, prog="fpgas-verify": ran.append("check") or 0)
    assert cli.verify_main(["--identify"]) == 0
    assert cli.verify_main([]) == 0  # the boot unit's plain fpgas-verify runs the check, not exit 2
    assert cli.board_main(["--identify"], "fpgas-acorn-verify") == 0
    assert ran == ["fpgas-verify", "check", "fpgas-acorn-verify"]


def test_the_golden_document_is_one_this_reader_takes():
    assert identify.load_outer(GOLDEN) == GOLDEN.read_text()
    (board,) = json.loads(GOLDEN.read_text())["boards"]
    assert board["dna"] == "0x0054b48664b04854" and board["idcode"] == "0x13636093"


def test_a_live_document_is_printed_as_the_golden_one_is_written():
    assert identify.dumps(json.loads(GOLDEN.read_text())) == GOLDEN.read_text()


# -- --label -------------------------------------------------------------------------------------------------

DOC = identity.document([{"board": "acorn", "kind": "acorn", "dna": "0x0054b48664b04854"}],
                        tool="fpgas-online-verify 0.0.post1", read_at="2026-10-02T00:00:00+00:00")  # fmt: skip


@pytest.fixture
def labelling(tmp_path, monkeypatch, locks):
    """--label with rpi-hwid on PATH and the identity read stubbed (under the locks, as identify.read does)."""
    monkeypatch.setattr(label.shutil, "which", lambda tool: f"/usr/bin/{tool}" if tool == "rpi-hwid" else None)

    def read(options, boards=None):
        with locks("/run/lock/fpgas-acorn.lock", "Sqrl Acorn", timeout=identify.LOCK_WAIT):
            return DOC, []

    monkeypatch.setattr(identify, "read", read)
    return {"identity_dir": tmp_path / "run"}


class RpiHwid:
    """Stands in for subprocess.run of rpi-hwid: records what it was given and what it could see."""

    def __init__(self, locks, rc=0, raises=None):
        self.locks, self.rc, self.raises, self.seen = locks, rc, raises, {}

    def __call__(self, argv, env, check):
        path = pathlib.Path(env[identify.ENV])
        self.seen = {"argv": argv, "path": path, "text": path.read_text(), "held": list(self.locks.held)}
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.rc)


def test_label_hands_rpi_hwid_the_identity_with_every_lock_released_and_deletes_it(labelling, locks):
    rpi_hwid = RpiHwid(locks, rc=3)
    assert label.run(labelling, out="labels.pdf", listing=True, runner=rpi_hwid) == 3  # rpi-hwid's own status
    seen = rpi_hwid.seen
    assert seen["argv"] == ["/usr/bin/rpi-hwid", "labels", "--this-host", "--out", "labels.pdf", "--list"]
    assert seen["path"] == labelling["identity_dir"] / f"identity-{os.getpid()}.json"
    assert seen["text"] == identify.dumps(DOC)
    assert locks.taken == ["/run/lock/fpgas-acorn.lock"] and seen["held"] == []  # read under it, then let go
    assert not seen["path"].exists()


def test_label_without_out_or_list_asks_for_just_this_hosts_labels(labelling, locks):
    rpi_hwid = RpiHwid(locks)
    assert label.run(labelling, runner=rpi_hwid) == 0
    assert rpi_hwid.seen["argv"] == ["/usr/bin/rpi-hwid", "labels", "--this-host"]


def test_label_deletes_the_identity_even_when_rpi_hwid_cannot_run(labelling, locks):
    rpi_hwid = RpiHwid(locks, raises=OSError("exec format error"))
    with pytest.raises(OSError):
        label.run(labelling, runner=rpi_hwid)
    assert not rpi_hwid.seen["path"].exists()


def test_label_deletes_the_identity_on_ctrl_c(labelling, locks):
    rpi_hwid = RpiHwid(locks, raises=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        label.run(labelling, runner=rpi_hwid)
    assert not rpi_hwid.seen["path"].exists()


def test_label_deletes_the_identity_on_sigterm_and_puts_the_handler_back(labelling, locks):
    before = signal.getsignal(signal.SIGTERM)

    class Terminated(RpiHwid):
        def __call__(self, argv, env, check):
            super().__call__(argv, env, check)
            os.kill(os.getpid(), signal.SIGTERM)  # as systemd or kill would, while rpi-hwid runs
            raise AssertionError("SIGTERM did not stop --label")

    rpi_hwid = Terminated(locks)
    with pytest.raises(SystemExit) as stopped:
        label.run(labelling, runner=rpi_hwid)
    assert stopped.value.code == 128 + signal.SIGTERM
    assert not rpi_hwid.seen["path"].exists()
    assert signal.getsignal(signal.SIGTERM) == before
    assert label.run(labelling, runner=RpiHwid(locks)) == 0 and signal.getsignal(signal.SIGTERM) == before


def test_label_writes_the_identity_for_root_alone_and_never_over_a_file_or_link(labelling, locks, capsys):
    class Mode(RpiHwid):
        def __call__(self, argv, env, check):
            self.mode = os.stat(env[identify.ENV]).st_mode & 0o777
            return super().__call__(argv, env, check)

    rpi_hwid = Mode(locks)
    assert label.run(labelling, runner=rpi_hwid) == 0 and rpi_hwid.mode == 0o600
    run_dir = labelling["identity_dir"]
    path = run_dir / f"identity-{os.getpid()}.json"
    path.write_text("someone else's")
    rpi_hwid = RpiHwid(locks)
    assert label.run(labelling, runner=rpi_hwid) == 2
    assert rpi_hwid.seen == {} and path.read_text() == "someone else's"  # not run, not overwritten, not deleted
    assert "is already there" in capsys.readouterr().err
    path.unlink()
    target = run_dir / "elsewhere"
    path.symlink_to(target)
    assert label.run(labelling, runner=rpi_hwid) == 2
    assert rpi_hwid.seen == {} and not target.exists() and path.is_symlink()


def test_label_that_cannot_write_the_identity_says_so_and_exits_2(tmp_path, labelling, locks, capsys):
    (tmp_path / "not-a-directory").write_text("")
    rpi_hwid = RpiHwid(locks)
    options = {**labelling, "identity_dir": tmp_path / "not-a-directory" / "run"}
    assert label.run(options, runner=rpi_hwid) == 2 and rpi_hwid.seen == {}
    err = capsys.readouterr().err
    assert "cannot write the identity for rpi-hwid" in err and "Not a directory" in err
    assert "run it as root" not in err and "Traceback" not in err


class FailingWrite:
    """Stands in for os.fdopen in label.py: the file is made (by os.open), then its write raises `exc`."""

    def __init__(self, exc):
        self.exc = exc

    def __call__(self, fd, mode):
        os.close(fd)
        exc = self.exc

        class _File:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def write(self, text):
                raise exc

        return _File()


def _identity_files(labelling):
    return sorted(p.name for p in labelling["identity_dir"].iterdir())


def test_label_whose_write_fails_deletes_the_file_and_gives_the_real_error(labelling, locks, monkeypatch, capsys):
    import errno

    monkeypatch.setattr(label.os, "fdopen", FailingWrite(OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))))
    rpi_hwid = RpiHwid(locks)
    assert label.run(labelling, runner=rpi_hwid) == 2 and rpi_hwid.seen == {}
    assert _identity_files(labelling) == []  # the file _create made is deleted
    err = capsys.readouterr().err
    assert "cannot write the identity for rpi-hwid" in err and os.strerror(errno.ENOSPC) in err
    assert "run it as root" not in err


def test_label_that_may_not_create_the_file_says_permission_denied_and_run_as_root(labelling, locks, monkeypatch,
                                                                                    capsys):  # fmt: skip
    import errno

    def refused(path, flags, mode=0o777):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))

    labelling["identity_dir"].mkdir()
    monkeypatch.setattr(label.os, "open", refused)
    rpi_hwid = RpiHwid(locks)
    assert label.run(labelling, runner=rpi_hwid) == 2 and rpi_hwid.seen == {}
    assert _identity_files(labelling) == []
    err = capsys.readouterr().err
    assert os.strerror(errno.EACCES) in err and "(run it as root)" in err


def test_label_interrupted_while_writing_deletes_the_file(labelling, locks, monkeypatch):
    before = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(label.os, "fdopen", FailingWrite(KeyboardInterrupt()))
    rpi_hwid = RpiHwid(locks)
    with pytest.raises(KeyboardInterrupt):
        label.run(labelling, runner=rpi_hwid)
    assert rpi_hwid.seen == {} and _identity_files(labelling) == []
    assert signal.getsignal(signal.SIGTERM) == before


def test_rpi_hwid_killed_by_a_signal_is_128_plus_the_signal(labelling, locks, capsys):
    assert label.run(labelling, runner=RpiHwid(locks, rc=-signal.SIGKILL)) == 128 + signal.SIGKILL
    assert "rpi-hwid was killed by signal 9 (SIGKILL)" in capsys.readouterr().err


def test_rpi_hwid_killed_by_a_signal_with_no_name_is_still_128_plus_the_signal(labelling, locks, capsys):
    with pytest.raises(ValueError):
        signal.Signals(40)  # a real-time signal: the enum has no member for it
    assert label.run(labelling, runner=RpiHwid(locks, rc=-40)) == 128 + 40
    err = capsys.readouterr().err
    assert "rpi-hwid was killed by signal 40\n" in err and "Traceback" not in err


@pytest.mark.parametrize("extra", [["--report", "r.json"], ["--state", "s.json"], ["--no-publish"]])
def test_label_refuses_the_check_s_report_state_and_publish_options(extra, monkeypatch, untouchable, capsys):
    monkeypatch.delenv(identify.ENV, raising=False)
    with pytest.raises(SystemExit) as refused:
        cli.verify_main(["--label", *extra])
    assert refused.value.code == 2
    assert f"{extra[0]} does not go with it" in capsys.readouterr().err


def test_without_state_the_check_still_uses_the_recorded_state(monkeypatch):
    monkeypatch.delenv(identify.ENV, raising=False)
    seen = []
    monkeypatch.setattr(cli.runner, "run", lambda options, prog="fpgas-verify": seen.append(options) or 0)
    assert cli.verify_main([]) == 0 and "state" not in seen[0]  # runner.verify falls back to state.STATE
    assert cli.verify_main(["--state", "s.json"]) == 0 and seen[1]["state"] == pathlib.Path("s.json")


def test_label_without_rpi_hwid_exits_2_says_how_to_install_it_and_reads_nothing(monkeypatch, untouchable, capsys):
    monkeypatch.delenv(identify.ENV, raising=False)
    monkeypatch.setattr(label.shutil, "which", lambda tool: None)
    assert cli.verify_main(["--label"]) == 2
    err = capsys.readouterr().err
    assert "python3-rpi-hwid" in err and "uv tool install 'rpi-hwid[labels]'" in err


def test_out_goes_only_with_label(monkeypatch):
    monkeypatch.delenv(identify.ENV, raising=False)
    with pytest.raises(SystemExit):
        cli.verify_main(["--out", "labels.pdf"])
    with pytest.raises(SystemExit):
        cli.verify_main(["--label", "--identify"])


def test_label_and_rpi_hwid_and_the_inner_identify_go_round_once(tmp_path, labelling, monkeypatch):
    """The whole loop, with a stand-in rpi-hwid that runs the real inner fpgas-verify --identify as rpi-hwid
    does: the inner run prints the outer run's document, byte for byte."""
    src = pathlib.Path(__file__).resolve().parents[1] / "verify" / "src"
    tool = tmp_path / "rpi-hwid"
    tool.write_text(
        f"#!{sys.executable}\n"
        "import os, subprocess, sys\n"
        f"env = {{**os.environ, 'PYTHONPATH': {str(src)!r}}}\n"
        f"inner = [{sys.executable!r}, '-m', 'fpgas_online_verify', '--identify']\n"
        "r = subprocess.run(inner, capture_output=True, env=env)\n"
        "open(sys.argv[sys.argv.index('--out') + 1], 'wb').write(r.stdout)\n"
        "sys.exit(r.returncode)\n"
    )
    tool.chmod(0o755)
    monkeypatch.setattr(label.shutil, "which", lambda name: str(tool))
    out = tmp_path / "labels.txt"
    assert label.run(labelling, out=out) == 0
    assert out.read_text() == identify.dumps(DOC)
    assert list(labelling["identity_dir"].iterdir()) == []


def test_no_module_imports_rpi_hwid():
    """rpi-hwid is a command fpgas-verify runs (shutil.which), never a library it imports."""
    src = pathlib.Path(__file__).resolve().parents[1] / "verify" / "src"
    for path in src.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not any(n.split(".")[0] == "rpi_hwid" for n in names), path
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "import_module":
                assert "rpi_hwid" not in ast.unparse(node), path


def test_identify_tells_each_board_whether_the_host_is_set_up_for_it(tmp_path, locks):
    """#155: as runner.verify does, so --identify reads a card the Acorn cannot name by its IDs (the vendor XDMA
    sample) only on a host set up for an Acorn, and the label matches what the check read."""
    seen = []

    class Told(Identified):
        def identify(self, host, found, options):
            seen.append(options["configured"])
            return super().identify(host, found, options)

    _read({"acorn": Told("acorn", seen=[{"kind": "vendor-xdma", "bdf": "0000:01:00.0"}])}, tmp_path)
    _read_auto({"acorn": Told("acorn", seen=[{"kind": "fpgas-online", "bdf": "0000:01:00.0"}])}, tmp_path)
    assert seen == [True, False]
