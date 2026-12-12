"""Tests for fpgas-verify's rules (fpgas_online_verify.runner, config and state), with stand-in boards.

* A host set up for one board checks only that board: not finding it is fatal, whatever else is attached,
  and nothing else is looked for.
* A host set up for `auto` looks for every installed board, passively (USB/PCI) before driving anything
  (the NeTV2's JTAG scan); finding none is fatal.
* With persistent state, a different board or a different flash from last time is fatal ("changed") until
  --update records it; an SRAM load or a package upgrade is not a change.
"""

import contextlib
import json
import os
import pathlib
import signal
import stat
import subprocess

import pytest
from fpgas_online_verify import config, core, identity, runner, state
from fpgas_online_verify.board import Board, installed
from fpgas_online_verify.boards.acorn import BOARD as ACORN
from fpgas_online_verify.boards.acorn import suite as acorn_suite
from fpgas_online_verify.core import Problem


class Fake(Board):
    """A board seen on USB with `seen`, or found by probing; check() reports `result` and the state given."""

    def __init__(self, name, seen=(), probes=False, probed=(), result="pass", flash="aaaa", weak=False):
        self.name = self.slug = name
        self.is_weak = weak
        self.title = name.title()
        self.probes, self.seen, self.probed = probes, list(seen), list(probed)
        self.result, self.flash = result, flash
        self.checked, self.probe_calls = [], 0

    def facts(self, port=None):
        return {"model": "Raspberry Pi 3 Model B Plus Rev 1.3", "port": port}

    def spot(self, host, usb, pci):
        return list(self.seen)

    def probe(self, host):
        self.probe_calls += 1
        return list(self.probed)

    def weak(self, found):
        return self.is_weak

    def check(self, host, found, options):
        self.checked.append(found)
        return {"board": self.name, "variant": found.get("variant"), "result": self.result,
                "state": {"serial": found.get("serial"), "flash": {"sha256": self.flash}}}  # fmt: skip


@pytest.fixture
def opts(tmp_path, monkeypatch):
    monkeypatch.setattr("fpgas_online_verify.runner.hold_lock", _no_lock)
    return {"state": tmp_path / "state.json", "no_publish": True}


class _no_lock:
    def __init__(self, *a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _boards(*boards):
    return {b.name: b for b in boards}


# -- one board -----------------------------------------------------------------------------------------------


def test_one_board_that_is_there_passes(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "210319A"}])
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "pass" and report["chosen_by"] == "configured: arty"
    assert arty.checked == [{"variant": "a7-35", "serial": "210319A"}]


def test_one_board_that_is_not_there_is_missing_even_with_another_board_attached(opts):
    arty = Fake("arty")
    fomu = Fake("fomu", seen=[{"variant": "evt"}])
    netv2 = Fake("netv2", probes=True, probed=[{"variant": "a7-35"}])
    report = runner.verify({**opts, "board": "arty"}, _boards(arty, fomu, netv2), usb=[], pci=[])
    assert report["result"] == "missing" and "nothing else is looked for" in report["reason"]
    assert fomu.checked == [] and netv2.probe_calls == 0 and netv2.checked == []


def test_a_configured_board_whose_module_is_not_installed_is_an_error(opts):
    report = runner.verify({**opts, "board": "netv2"}, _boards(Fake("arty")), usb=[], pci=[])
    assert report["result"] == "error" and "no such board module" in report["reason"]


def test_a_probing_board_configured_alone_is_probed(opts):
    netv2 = Fake("netv2", probes=True, probed=[{"variant": "a7-100", "idcode": "0x13631093"}])
    report = runner.verify({**opts, "board": "netv2"}, _boards(netv2), usb=[], pci=[])
    assert report["result"] == "pass" and netv2.probe_calls == 1


def test_the_board_can_be_named_by_its_package_slug(opts):
    tt = Fake("tt", seen=[{"variant": "tt-fpga"}])
    tt.slug = "tt-fpga"
    report = runner.verify({**opts, "board": "tt-fpga"}, _boards(tt), usb=[], pci=[])
    assert report["result"] == "pass"


# -- auto ------------------------------------------------------------------------------------------------------


def test_auto_finds_whichever_board_is_there_and_never_probes_when_one_is_seen(opts):
    arty, fomu = Fake("arty"), Fake("fomu", seen=[{"variant": "evt"}])
    netv2 = Fake("netv2", probes=True, probed=[{"variant": "a7-35"}])
    report = runner.verify(opts, _boards(arty, fomu, netv2), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["fomu"] and report["chosen_by"] == "auto: USB/PCI IDs"
    assert netv2.probe_calls == 0


def test_auto_probes_only_when_nothing_is_seen(opts):
    netv2 = Fake("netv2", probes=True, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    report = runner.verify(opts, _boards(Fake("arty"), netv2), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["netv2"] and report["chosen_by"] == "auto: probed (netv2)"


def _fomu(**kwargs):
    fomu = Fake("fomu", probes=True, **kwargs)
    fomu.probe_drives = False
    return fomu


def test_a_board_found_by_reading_the_header_keeps_every_other_board_from_driving_it(opts):
    """#313: the NeTV2's JTAG scan drives GPIO27, the Fomu's reset. With a Fomu found on the header it is not run."""
    netv2, fomu = Fake("netv2", probes=True), _fomu(probed=[{"variant": "evt", "cdone": "hi"}])
    report = runner.verify(opts, _boards(netv2, fomu), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["fomu"] and netv2.probe_calls == 0
    assert report["chosen_by"] == "auto: probed (fomu)"


def test_a_fomu_in_use_keeps_the_header_from_being_driven(opts):
    """--identify skips a board whose lock is held. That board is on the header: the NeTV2's scan would reset it."""
    netv2, fomu = Fake("netv2", probes=True), _fomu(probed=[{"variant": "evt", "cdone": "hi"}])
    options = {**opts, "probing": lambda board: contextlib.nullcontext(board.name != "fomu")}
    with pytest.raises(Problem, match="none of the installed boards") as e:
        runner.find(_boards(netv2, fomu), "auto", options, [], [])
    assert "netv2 not looked for: the fomu is in use, on the same header" in e.value.reason
    assert (fomu.probe_calls, netv2.probe_calls) == (0, 0)


def test_the_header_is_scanned_when_reading_it_found_no_board(opts):
    netv2, fomu = Fake("netv2", probes=True, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}]), _fomu()
    report = runner.verify(opts, _boards(fomu, netv2), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["netv2"] and (fomu.probe_calls, netv2.probe_calls) == (1, 1)


def test_what_was_not_taken_is_not_said_once_the_board_that_explains_it_is_found(opts):
    """A working NeTV2 reads just like one that does not answer, until its scan: then there is nothing to explain."""
    netv2, fomu = Fake("netv2", probes=True, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}]), _fomu()
    fomu.probe = lambda host: host.update(not_taken="GPIO25 is low") or []
    report = runner.verify(opts, _boards(fomu, netv2), usb=[], pci=[], mode=("auto", "test"))
    assert report["chosen_by"] == "auto: probed (netv2)"


@pytest.mark.parametrize(("mode", "boards"), [(("auto", "test"), ("netv2", "fomu")), (("fomu", "test"), ("fomu",))])
def test_a_board_that_was_nearly_claimed_is_said_when_none_is_found(opts, mode, boards):
    """The host of a NeTV2 that is off: no board, and the report says what was seen on the header."""
    fomu = _fomu()
    fomu.probe = lambda host: host.update(not_taken="GPIO25 is low") or []
    every = {"netv2": Fake("netv2", probes=True), "fomu": fomu}
    report = runner.verify(opts, _boards(*(every[b] for b in boards)), usb=[], pci=[], mode=mode)
    assert report["result"] == "missing" and "fomu not taken: GPIO25 is low" in report["reason"]
    assert fomu.checked == []


def test_only_the_fomu_is_found_without_driving_the_header():
    from fpgas_online_verify.boards import fomu, netv2

    assert (fomu.BOARD.probes, fomu.BOARD.probe_drives) == (True, False)
    assert (netv2.BOARD.probes, netv2.BOARD.probe_drives) == (True, True)


def test_auto_still_probes_when_every_claim_is_weak_and_keeps_the_claim(opts):
    """A Xilinx PCIe design the Acorn module cannot name may be a NeTV2 on PCIe: its JTAG is probed too."""
    acorn = Fake("acorn", seen=[{"kind": "vendor-xdma"}], weak=True, result="fail")
    netv2 = Fake("netv2", probes=True, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    report = runner.verify(opts, _boards(acorn, netv2), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["acorn", "netv2"]
    assert report["chosen_by"] == "auto: USB/PCI IDs and probed (netv2)" and report["result"] == "fail"
    alone = Fake("netv2", probes=True)
    weak = Fake("acorn", seen=[{"kind": "litex-other"}], weak=True)
    report = runner.verify(opts, _boards(weak, alone), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["acorn"] and alone.probe_calls == 1
    assert report["chosen_by"] == "auto: USB/PCI IDs, and probing found nothing more"


class HeldLocks:
    """Stands in for core.hold_lock: which locks are held, and that each is waited for without a bound."""

    def __init__(self):
        self.held, self.taken = [], []

    def __call__(self, path, what, timeout=None):
        assert timeout is None  # the boot check and the debug tool wait for a board however long it takes
        outer = self

        class _Held:
            def __enter__(self):
                outer.held.append(path)
                outer.taken.append(path)

            def __exit__(self, *a):
                outer.held.remove(path)
                return False

        return _Held()


class LockedProbe(Fake):
    """A Fake whose pins are driven to find it: it records whether its lock was held each time."""

    def __init__(self, name, locks, **kw):
        super().__init__(name, probes=True, **kw)
        self.locks, self.under_lock = locks, []

    def probe(self, host):
        self.under_lock.append(self.lock in self.locks.held)
        return super().probe(host)


def test_the_boot_check_drives_a_boards_pins_only_under_its_lock(opts, monkeypatch):
    locks = HeldLocks()
    monkeypatch.setattr(runner, "hold_lock", locks)
    netv2 = LockedProbe("netv2", locks, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    report = runner.verify({**opts, "board": "netv2"}, _boards(netv2), usb=[], pci=[])  # configured
    assert report["result"] == "pass" and netv2.probe_calls == 1 and netv2.under_lock == [True]
    assert locks.taken == [netv2.lock, netv2.lock] and locks.held == []  # the scan, then the check
    netv2 = LockedProbe("netv2", locks, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    weak = Fake("acorn", seen=[{"kind": "litex-other"}], weak=True)
    runner.verify(opts, _boards(weak, netv2), usb=[], pci=[], mode=("auto", "test"))  # auto, beside a weak claim
    assert netv2.probe_calls == 1 and netv2.under_lock == [True] and locks.held == []


def test_the_debug_tool_drives_a_boards_pins_only_under_its_lock(monkeypatch, capsys):
    from fpgas_online_verify import debug

    locks = HeldLocks()
    monkeypatch.setattr(runner, "hold_lock", locks)
    monkeypatch.setattr(debug, "usb_devices", lambda: [])
    monkeypatch.setattr(debug, "pci_devices", lambda: [])
    netv2 = LockedProbe("netv2", locks, probed=[{"variant": "a7-35", "idcode": "0x0362d093"}])
    assert debug.detect(netv2, netv2.facts(), None) == 0
    assert netv2.probe_calls == 1 and netv2.under_lock == [True] and locks.held == []
    assert '"idcode": "0x0362d093"' in capsys.readouterr().out


def test_a_probe_that_fails_beside_a_weak_claim_keeps_the_claim_and_says_why(opts):
    class Broken(Fake):
        def probe(self, host):
            raise Problem("error", "the JTAG chain answers with IDCODE 0x13636093, which is no NeTV2 part")

    acorn = Fake("acorn", seen=[{"kind": "litex-other"}], weak=True, result="fail")
    report = runner.verify(opts, _boards(acorn, Broken("netv2", probes=True)), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["acorn"] and report["result"] == "fail"
    assert "probing as well failed: the JTAG chain answers" in report["chosen_by"]


class _LockedFake(Fake):
    def __init__(self, name, lock, **kw):
        super().__init__(name, **kw)
        self._lock = str(lock)

    @property
    def lock(self):
        return self._lock


def test_a_lock_that_cannot_be_opened_beside_a_weak_claim_is_said_in_chosen_by(tmp_path):
    # The boot check's probing takes the NeTV2's lock with core.hold_lock: one that cannot be opened (here a
    # dangling symlink) is never followed, the NeTV2 is never driven, and the failure is said, not lost.
    lock = tmp_path / "netv2.lock"
    lock.symlink_to(tmp_path / "nowhere")
    opts = {"state": tmp_path / "state.json", "no_publish": True}
    acorn = _LockedFake("acorn", tmp_path / "acorn.lock", seen=[{"kind": "litex-other"}], weak=True, result="fail")
    netv2 = _LockedFake("netv2", lock, probes=True, probed=[{"variant": "a7-35"}])
    report = runner.verify(opts, _boards(acorn, netv2), usb=[], pci=[], mode=("auto", "test"))
    assert netv2.probe_calls == 0 and [b["board"] for b in report["boards"]] == ["acorn"]
    assert report["result"] == "fail" and "probing as well failed: the lock file" in report["chosen_by"]
    assert str(lock) in report["chosen_by"] and "symlink" in report["chosen_by"]
    # configured for the NeTV2: the check is an error naming the lock
    netv2 = _LockedFake("netv2", lock, probes=True, probed=[{"variant": "a7-35"}])
    report = runner.verify(opts, _boards(netv2), usb=[], pci=[], mode=("netv2", "test"))
    assert netv2.probe_calls == 0 and report["result"] == "error" and str(lock) in report["reason"]


def test_auto_finding_nothing_is_missing(opts):
    netv2 = Fake("netv2", probes=True)
    report = runner.verify(opts, _boards(Fake("arty"), netv2), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "missing" and "none of the installed boards (arty, netv2)" in report["reason"]


def test_auto_without_probing_never_drives_anything(opts):
    netv2 = Fake("netv2", probes=True, probed=[{"variant": "a7-35"}])
    report = runner.verify({**opts, "no_probe": True}, _boards(netv2), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "missing" and netv2.probe_calls == 0


def test_two_boards_seen_are_both_checked_and_the_worst_wins(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35"}])
    fomu = Fake("fomu", seen=[{"variant": "evt"}], result="fail")
    report = runner.verify(opts, _boards(arty, fomu), usb=[], pci=[], mode=("auto", "test"))
    assert [b["board"] for b in report["boards"]] == ["arty", "fomu"] and report["result"] == "fail"


# -- the recorded state ----------------------------------------------------------------------------------------


def test_the_first_run_records_the_state_and_passes(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "pass" and report["state"]["recorded"] == "first run"
    saved = json.loads(opts["state"].read_text())["boards"]
    assert saved == {"arty": {"serial": "A", "flash": {"sha256": "aaaa"}}}


def test_a_test_run_neither_records_nor_compares_the_state(opts):
    arty = WithTests("arty", ["uart"], seen=[{"variant": "a7-35", "serial": "A"}])
    report = runner.verify({**opts, "board": "arty", "tests": ["uart"]}, _boards(arty), usb=[], pci=[])
    assert report["state"]["recorded"] is False and not opts["state"].exists()
    full = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert full["result"] == "pass" and full["state"]["recorded"] == "first run"
    arty.flash = "bbbb"  # a partial run is no evidence either way
    assert (
        runner.verify({**opts, "board": "arty", "tests": ["uart"]}, _boards(arty), usb=[], pci=[])["result"] == "pass"
    )


class WithTests(Fake):
    """A Fake with selectable tests, which remembers the options its check was given."""

    def __init__(self, name, tests, **kw):
        super().__init__(name, **kw)
        self.tests, self.options = {t: {} for t in tests}, None

    def check(self, host, found, options):
        self.options = options
        return super().check(host, found, options)


def test_with_auto_a_board_skips_the_tests_it_does_not_have(opts):
    arty = WithTests("arty", ["uart", "ethernet"], seen=[{"variant": "a7-35", "serial": "A"}])
    tt = WithTests("tt", ["uart", "wiring"], seen=[{"variant": "tt-fpga", "serial": "T"}])
    report = runner.verify({**opts, "tests": ["uart", "ethernet"]}, _boards(arty, tt), usb=[], pci=[],
                           mode=("auto", "test"))  # fmt: skip
    assert arty.options["tests"] == ["uart", "ethernet"] and tt.options["tests"] == ["uart"]
    assert [b.get("tests_skipped") for b in report["boards"]] == [None, ["ethernet"]]


def test_with_auto_a_board_with_none_of_the_tests_is_not_checked_and_not_passed(opts):
    arty = WithTests("arty", ["uart", "ddr"], seen=[{"variant": "a7-35", "serial": "A"}])
    tt = WithTests("tt", ["uart"], seen=[{"variant": "tt-fpga", "serial": "T"}], result="fail")
    report = runner.verify({**opts, "tests": ["ddr"]}, _boards(arty, tt), usb=[], pci=[], mode=("auto", "test"))
    assert tt.options is None and tt.checked == []
    assert [b["board"] for b in report["boards"]] == ["arty"] and report["not_checked"] == ["tt"]
    assert report["result"] == "pass"  # arty's ddr ran and passed


def test_with_auto_a_board_not_checked_is_still_identified_once(opts):
    events = []
    arty = WithTests("arty", ["uart", "ddr"], seen=[{"variant": "a7-35", "usb": "1-1"}])
    fomu = WithTests("fomu", ["uart"], seen=[{"variant": "evt", "usb": "1-2", "serial": "S"}])
    report = runner.verify({**opts, "tests": ["ddr"], "event": lambda s, d: events.append((s, d))},
                           _boards(arty, fomu), usb=[], pci=[], mode=("auto", "test"))  # fmt: skip
    assert report["not_checked"] == ["fomu"]
    found = [d["board"] for s, d in events if s == "fpga-board-found"]
    identified = [d for s, d in events if s == "fpga-board-identified"]
    assert sorted(d["board"] for d in identified) == sorted(found) == ["arty", "fomu"]
    assert {"board": "fomu", "kind": "fomu", "variant": "evt", "serial": "S", "usb": "1-2",
            "schema": "fpga-identity/1"} in identified  # fmt: skip


def test_with_auto_a_test_no_board_found_has_is_an_error(opts):
    tt = WithTests("tt", ["uart"], seen=[{"variant": "tt-fpga", "serial": "T"}])
    report = runner.verify({**opts, "tests": ["ddr"]}, _boards(tt), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "error" and "has the test ddr" in report["reason"]
    assert report["boards"] == [] and tt.checked == []


def test_with_auto_a_board_with_no_selectable_tests_is_not_checked(opts):
    acorn = Fake("acorn", seen=[{"variant": "cle-215+"}])
    report = runner.verify({**opts, "tests": ["uart"]}, _boards(acorn), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "error" and acorn.checked == []


def test_configured_for_a_board_with_no_selectable_tests_test_is_an_error(opts):
    acorn = Fake("acorn", seen=[{"variant": "cle-215+"}])
    report = runner.verify({**opts, "board": "acorn", "tests": ["uart"]}, _boards(acorn), usb=[], pci=[])
    assert report["result"] == "error" and "no selectable tests" in report["boards"][0]["reason"]
    assert acorn.checked == []


def test_configured_for_one_board_the_check_sees_every_test_asked_for(opts):
    arty = WithTests("arty", ["uart"], seen=[{"variant": "a7-35", "serial": "A"}])
    runner.verify({**opts, "board": "arty", "tests": ["uart", "nope"]}, _boards(arty), usb=[], pci=[])
    assert arty.options["tests"] == ["uart", "nope"]  # TestBoard.check makes "nope" an error


def test_a_check_is_told_whether_the_host_is_set_up_for_its_board(opts):
    """#155: the Acorn tests a card it cannot name (the vendor XDMA sample) only on a host set up for an Acorn."""
    acorn = WithTests("acorn", ["jtag"], seen=[{"kind": "vendor-xdma"}])
    runner.verify({**opts, "board": "acorn"}, _boards(acorn), usb=[], pci=[])
    assert acorn.options["configured"] is True
    acorn = WithTests("acorn", ["jtag"], seen=[{"kind": "fpgas-online"}])
    runner.verify(opts, _boards(acorn), usb=[], pci=[], mode=("auto", "test"))
    assert acorn.options["configured"] is False


def test_the_same_board_and_flash_again_passes(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "pass" and "changes" not in report["state"] and "recorded" not in report["state"]


def test_a_rewritten_flash_is_changed_until_update(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    arty.flash = "bbbb"
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "changed"
    assert report["state"]["changes"] == ["arty.flash.sha256: was 'aaaa', now 'bbbb'"]
    assert "--update" in runner.summary(report)
    assert json.loads(opts["state"].read_text())["boards"]["arty"]["flash"]["sha256"] == "aaaa"  # kept
    assert runner.verify({**opts, "board": "arty", "update": True}, _boards(arty), usb=[], pci=[])["result"] == "pass"
    assert runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])["result"] == "pass"


def test_a_swapped_board_is_changed(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    arty.seen = [{"variant": "a7-35", "serial": "B"}]
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "changed" and report["state"]["changes"] == ["arty.serial: was 'A', now 'B'"]


def test_with_auto_a_different_kind_of_board_is_changed(opts):
    arty, fomu = Fake("arty", seen=[{"variant": "a7-35"}]), Fake("fomu")
    runner.verify(opts, _boards(arty, fomu), usb=[], pci=[], mode=("auto", "test"))
    arty.seen, fomu.seen = [], [{"variant": "evt"}]
    report = runner.verify(opts, _boards(arty, fomu), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "changed"
    assert report["state"]["changes"] == ["arty: recorded, not found now", "fomu: found now, not recorded before"]


def test_a_failed_test_is_not_a_state_change(opts):
    """Test results are not state: an SRAM load or a flaky UART must not need --update."""
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    arty.result = "fail"
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "fail" and "changes" not in report["state"]


OV3 = {"vendor": "1d50", "product": "607c", "serial": "OV100662", "path": "1-1.3"}
OV3_SAID = "OpenVizsla OV3 OV100662 on USB (1d50:607c at 1-1.3), a debug tool, not a board"


def test_an_openvizsla_on_the_fomus_usb_is_named_as_a_debug_tool_not_no_board(opts):
    """#200: on 8 Oct the Fomu host's USB had an OpenVizsla OV3 and no foboot, and the check said only that no
    board was found. The OV3 is named, in the report and in the reason, and is never taken for a board."""
    from fpgas_online_verify.boards.fomu import BOARD as FOMU

    events = []
    report = runner.verify({**opts, "event": lambda stage, d: events.append((stage, d))}, _boards(FOMU, Fake("arty")),
                           usb=[OV3], pci=[], mode=("auto", "test"))  # fmt: skip
    assert report["result"] == "missing" and report["boards"] == []
    assert report["usb_debug_tools"] == [OV3_SAID]
    assert report["reason"].startswith("none of the installed boards (fomu, arty) was found")
    assert report["reason"].endswith("; " + OV3_SAID)
    assert events == [("fpga-no-board", {"reason": report["reason"]})]
    # configured for the Fomu alone, the same
    alone = runner.verify({**opts, "board": "fomu"}, _boards(FOMU), usb=[OV3], pci=[])
    assert alone["result"] == "missing" and alone["reason"].endswith("; " + OV3_SAID)


def test_a_debug_tool_is_named_beside_the_boards_found_and_only_for_an_installed_board(opts):
    from fpgas_online_verify.boards.fomu import BOARD as FOMU

    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    report = runner.verify(opts, _boards(FOMU, arty), usb=[OV3], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["usb_debug_tools"] == [OV3_SAID]
    # no board module that names it is installed: it is any USB device, and not mentioned
    report = runner.verify(opts, _boards(arty), usb=[OV3], pci=[], mode=("auto", "test"))
    assert "usb_debug_tools" not in report
    # one without a serial number
    bare = {**OV3, "serial": None}
    said = runner.debug_tools(_boards(FOMU), [bare])
    assert said == ["OpenVizsla OV3 on USB (1d50:607c at 1-1.3), a debug tool, not a board"]


def test_a_missing_board_on_the_first_run_records_nothing(opts):
    report = runner.verify({**opts, "board": "arty"}, _boards(Fake("arty")), usb=[], pci=[])
    assert report["result"] == "missing" and not opts["state"].exists()


def test_a_flash_not_read_this_time_is_not_compared(opts):
    state.save({"arty": {"serial": "A", "flash": {"sha256": "aaaa"}}}, "then", opts["state"])
    assert state.differences(state.load(opts["state"]), {"arty": {"serial": "A"}}) == []


def test_an_unreadable_state_file_is_a_change_not_a_crash(opts):
    opts["state"].write_text("{broken")
    arty = Fake("arty", seen=[{"variant": "a7-35"}])
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    assert report["result"] == "changed" and "cannot be read" in report["state"]["changes"][0]


# -- configuration ------------------------------------------------------------------------------------------


def test_the_mode_package_says_which_board(tmp_path):
    mode, admin = tmp_path / "mode.d", tmp_path / "etc"
    mode.mkdir()
    (mode / "fpgas-online-arty.ini").write_text("[verify]\nfpga-board = arty\n")
    assert config.configured(mode, admin) == ("arty", mode / "fpgas-online-arty.ini")


def test_the_admin_overrides_the_mode_package(tmp_path):
    mode, admin = tmp_path / "mode.d", tmp_path / "etc"
    mode.mkdir()
    admin.mkdir()
    (mode / "fpgas-online-multi-board.ini").write_text("[verify]\nfpga-board = auto\n")
    (admin / "local.ini").write_text("[verify]\nfpga-board = netv2\n")
    assert config.configured(mode, admin)[0] == "netv2"


def test_nothing_configured_is_an_error_that_says_what_to_install(tmp_path):
    with pytest.raises(Problem) as e:
        config.configured(tmp_path / "a", tmp_path / "b")
    assert e.value.result == "error" and "fpgas-online-<board>" in e.value.reason


def test_two_mode_files_that_disagree_are_an_error(tmp_path):
    (tmp_path / "a.ini").write_text("[verify]\nfpga-board = arty\n")
    (tmp_path / "b.ini").write_text("[verify]\nfpga-board = fomu\n")
    with pytest.raises(Problem, match="conflicting"):
        config.configured(tmp_path, tmp_path / "none")


# -- the power-cycle check: opt-in, by the same files ------------------------------------------------------


def _dirs(tmp_path):
    mode, admin = tmp_path / "mode.d", tmp_path / "etc"
    mode.mkdir()
    admin.mkdir()
    (mode / "fpgas-online-multi-board.ini").write_text("[verify]\nfpga-board = auto\n")
    return mode, admin


def test_the_power_cycle_check_is_off_unless_a_file_turns_it_on(tmp_path):
    mode, admin = _dirs(tmp_path)
    assert config.power_cycle_check(mode, admin) == (False, None)
    assert config.power_cycle_check(tmp_path / "none", tmp_path / "nor-this") == (False, None)


@pytest.mark.parametrize(("text", "on"), [("on", True), ("yes", True), ("true", True), ("1", True), ("On", True),
                                          ("off", False), ("no", False), ("false", False), ("0", False)])  # fmt: skip
def test_the_fleets_root_turns_the_power_cycle_check_on_in_etc(tmp_path, text, on):
    mode, admin = _dirs(tmp_path)
    (admin / "fleet.ini").write_text(f"[verify]\npower-cycle-check = {text}\n")
    assert config.power_cycle_check(mode, admin) == (on, admin / "fleet.ini")
    assert config.configured(mode, admin)[0] == "auto"  # a file that says only this leaves the board setting alone


def test_the_admin_can_turn_off_what_a_package_turned_on(tmp_path):
    mode, admin = _dirs(tmp_path)
    (mode / "fpgas-online-multi-board.ini").write_text("[verify]\nfpga-board = auto\npower-cycle-check = on\n")
    (admin / "local.ini").write_text("[verify]\npower-cycle-check = off\n")
    assert config.power_cycle_check(mode, admin) == (False, admin / "local.ini")


def test_a_power_cycle_setting_that_is_neither_on_nor_off_is_an_error(tmp_path):
    mode, admin = _dirs(tmp_path)
    (admin / "fleet.ini").write_text("[verify]\npower-cycle-check = maybe\n")
    with pytest.raises(Problem, match=r"power-cycle-check.*maybe"):
        config.power_cycle_check(mode, admin)
    (admin / "fleet.ini").write_text("[verify]\npower-cycle-check = on\n")
    (admin / "other.ini").write_text("[verify]\npower-cycle-check = off\n")
    with pytest.raises(Problem, match="conflicting"):
        config.power_cycle_check(mode, admin)


class _Asked(Fake):
    """Records the options its check was given."""

    def check(self, host, found, options):
        self.options = options
        return super().check(host, found, options)


def test_the_setting_reaches_the_boards_check_and_the_report_says_it_was_on(opts, tmp_path):
    mode, admin = _dirs(tmp_path)
    board = _Asked("arty", seen=[{"variant": "a7-35", "serial": "1"}])
    report = runner.verify({**opts, "mode_dir": mode, "admin_dir": admin}, _boards(board), usb=[], pci=[])
    assert not board.options.get("power_cycle_check") and "power_cycle_check" not in report
    (admin / "fleet.ini").write_text("[verify]\npower-cycle-check = on\n")
    report = runner.verify({**opts, "mode_dir": mode, "admin_dir": admin}, _boards(board), usb=[], pci=[])
    assert board.options["power_cycle_check"] is True
    assert report["power_cycle_check"] == {"on": True, "configured_by": str(admin / "fleet.ini")}


def test_a_board_named_on_the_command_line_still_gets_the_setting(opts, tmp_path):
    mode, admin = _dirs(tmp_path)
    (admin / "fleet.ini").write_text("[verify]\npower-cycle-check = on\n")
    board = _Asked("arty", seen=[{"variant": "a7-35", "serial": "1"}])
    runner.verify({**opts, "board": "arty", "mode_dir": mode, "admin_dir": admin}, _boards(board), usb=[], pci=[])
    assert board.options["power_cycle_check"] is True


class _OptIn(WithTests):
    """Like the Acorn: lists its opt-in test with the others, and its check refuses it while the setting is off."""

    def check(self, host, found, options):
        if "power-cycle" in (options.get("tests") or ()) and not options.get("power_cycle_check"):
            raise Problem("error", acorn_suite.OPT_IN)
        return super().check(host, found, options)


@pytest.mark.parametrize("named", [{}, {"board": "acorn"}])  # found by `fpga-board = auto`, or named
def test_the_opt_in_test_can_be_asked_for_by_name_and_is_an_error_while_the_setting_is_off(opts, tmp_path, named):
    mode, admin = _dirs(tmp_path)
    assert "power-cycle" in ACORN.tests
    board = _OptIn("acorn", ACORN.tests, seen=[{"variant": "cle-215+", "serial": "1"}])
    asked = {**opts, **named, "tests": ["power-cycle"], "mode_dir": mode, "admin_dir": admin}
    report = runner.verify(asked, _boards(board), usb=[], pci=[])
    assert report["result"] == "error" and core.exit_code(report["result"]) == 1
    assert "opt-in: set `power-cycle-check = on`" in json.dumps(report) and board.options is None
    (admin / "fleet.ini").write_text("[verify]\npower-cycle-check = on\n")
    report = runner.verify(asked, _boards(board), usb=[], pci=[])
    assert report["result"] == "pass" and board.options["tests"] == ["power-cycle"]
    assert board.options["power_cycle_check"] is True


def test_a_bad_power_cycle_setting_makes_fpgas_verify_fail_loudly(opts, tmp_path):
    mode, admin = _dirs(tmp_path)
    (admin / "fleet.ini").write_text("[verify]\npower-cycle-check = maybe\n")
    board = _Asked("arty", seen=[{"variant": "a7-35", "serial": "1"}])
    report = runner.verify({**opts, "mode_dir": mode, "admin_dir": admin}, _boards(board), usb=[], pci=[])
    assert report["result"] == "error" and "power-cycle-check" in report["reason"]


def test_no_configuration_makes_fpgas_verify_fail_loudly(opts, tmp_path):
    report = runner.verify({**opts, "mode_dir": tmp_path / "x", "admin_dir": tmp_path / "y"}, _boards(Fake("arty")))
    assert report["result"] == "error" and "no FPGA board is configured" in report["reason"]


# -- telling people ------------------------------------------------------------------------------------------


def test_the_fleet_event_details_are_flat_strings(opts):
    arty = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}], result="fail")
    report = runner.verify({**opts, "board": "arty"}, _boards(arty), usb=[], pci=[])
    d = runner.details(report)
    assert d["result"] == "fail" and d["mode"] == "arty" and d["board0"] == "arty a7-35 fail"
    assert d["board0_state_flash_sha256"] == "aaaa"
    assert all(isinstance(v, str) for v in d.values())


def test_a_failure_is_loud(opts):
    report = runner.verify({**opts, "board": "arty"}, _boards(Fake("arty")), usb=[], pci=[])
    assert "*** FPGA VERIFY: MISSING" in runner.summary(report)


def test_only_a_pass_exits_zero(opts, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "installed", lambda: _boards(Fake("arty", seen=[{"variant": "a7-35"}])))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    out = tmp_path / "r.json"
    assert runner.run({**opts, "board": "arty", "report": str(out)}) == 0
    assert json.loads(out.read_text())["result"] == "pass"
    assert runner.run({**opts, "board": "fomu", "report": str(out)}) == 1


class Stopped(Fake):
    """A board whose check is sent SIGTERM half way, as `systemctl stop fpgas-verify` does."""

    def check(self, host, found, options):
        options["restart_later"].append("fpgas-tt.service")
        self.put_back = self.went_on = False
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            core.stop_if_asked()
            self.went_on = True
        finally:
            os.kill(os.getpid(), signal.SIGTERM)  # a second one does not cut the putting back short
            self.put_back = True


def test_a_check_stopped_by_sigterm_puts_everything_back_and_says_so(opts, tmp_path, monkeypatch):
    board = Stopped("arty", seen=[{"variant": "a7-35"}])
    monkeypatch.setattr(runner, "installed", lambda: _boards(board))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent, started = [], []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append((stage, details)))
    monkeypatch.setattr(runner, "start_services", lambda units, _runner: started.extend(units) or [])
    before, out = signal.getsignal(signal.SIGTERM), tmp_path / "r.json"
    assert runner.run({**opts, "board": "arty", "report": str(out), **_fleet(tmp_path)}) == 128 + signal.SIGTERM
    assert board.put_back and not board.went_on and started == ["fpgas-tt.service"]
    report = json.loads(out.read_text())
    assert report["result"] == "error" and report["reason"] == runner.STOPPED
    assert [s for s, _ in sent] == ["fpga-verifying", "fpga-verified"]  # the site is not left at "being verified"
    assert sent[1][1]["result"] == "error" and signal.getsignal(signal.SIGTERM) == before


def test_the_next_board_is_not_started_when_a_clean_up_hid_the_stop(opts, tmp_path, monkeypatch):
    class Hidden(Fake):
        def check(self, host, found, options):
            try:
                os.kill(os.getpid(), signal.SIGTERM)
                core.stop_if_asked()
            finally:
                raise OSError("the clean-up failed")

    arty, tt = Hidden("arty", seen=[{"variant": "a7-35"}]), Fake("tt-fpga", seen=[{"variant": "up5k"}])
    monkeypatch.setattr(runner, "installed", lambda: _boards(arty, tt))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    out = tmp_path / "r.json"
    monkeypatch.setattr(runner.config, "configured", lambda *_a: ("auto", "test"))
    assert runner.run({**opts, "report": str(out)}) == 143
    assert not tt.checked and runner.STOPPED in json.loads(out.read_text())["reason"]


def test_the_start_is_published_before_the_result(opts, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "installed", lambda: _boards(Fake("arty", seen=[{"variant": "a7-35"}])))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent = []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append((stage, details)))
    out = tmp_path / "r.json"
    assert runner.run({**opts, "board": "arty", "report": str(out), **_fleet(tmp_path)}) == 0
    assert [s for s, _ in sent] == ["fpga-verifying", "fpga-verified"]
    assert sent[0][1]["started_at"] and sent[1][1]["result"] == "pass"
    assert json.loads(out.read_text())["publish"] == {"on": True, "configured_by": str(tmp_path / "etc" / "fleet.ini")}
    sent.clear()
    runner.run({**opts, "board": "arty", "report": str(out), **_fleet(tmp_path), "no_publish": True})
    assert sent == []  # --no-publish wins over the fleet's file


def _fleet(tmp_path):
    """What the fpgas.online Pi root adds to a host: /etc/fpgas-verify/fleet.ini with `publish = on`."""
    admin = tmp_path / "etc"
    admin.mkdir(exist_ok=True)
    (admin / "fleet.ini").write_text("[verify]\npublish = on\n")
    return {"no_publish": False, "admin_dir": admin, "mode_dir": tmp_path / "no-mode.d"}


def _run_arty(opts, tmp_path, monkeypatch, admin_text=None, mode_text=None):
    """One whole run on a host with an Arty; returns (exit status, the report, the stages published)."""
    monkeypatch.setattr(runner, "installed", lambda: _boards(Fake("arty", seen=[{"variant": "a7-35"}])))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent = []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append(stage) or True)
    mode, admin = tmp_path / "mode.d", tmp_path / "etc"
    mode.mkdir()
    admin.mkdir()
    (mode / "fpgas-online-arty.ini").write_text("[verify]\nfpga-board = arty\n" + (mode_text or ""))
    if admin_text:
        (admin / "fleet.ini").write_text("[verify]\n" + admin_text)
    out = tmp_path / "r.json"
    rc = runner.run({"state": opts["state"], "report": str(out), "mode_dir": mode, "admin_dir": admin})
    return rc, json.loads(out.read_text()), sent


def test_a_host_that_only_has_the_packages_publishes_nothing(opts, tmp_path, monkeypatch, capsys):
    """No file says `publish = on`: nothing is sent, at boot or by hand, and nothing is said about it."""
    rc, report, sent = _run_arty(opts, tmp_path, monkeypatch)
    assert rc == 0 and report["result"] == "pass" and sent == []
    assert report["publish"] == {"on": False, "why": runner.NO_FILE}
    err = capsys.readouterr().err
    assert (
        "  not published: no file says `publish = on` (the fpgas.online Pi root has /etc/" in err
        and "could not" not in err
    )


def test_the_fleets_root_turns_publishing_on(opts, tmp_path, monkeypatch):
    rc, report, sent = _run_arty(opts, tmp_path, monkeypatch, admin_text="publish = on\n")
    assert rc == 0 and sent[0] == "fpga-verifying" and sent[-1] == "fpga-verified"
    assert report["publish"] == {"on": True, "configured_by": str(tmp_path / "etc" / "fleet.ini")}


def test_etc_can_turn_publishing_off_again(opts, tmp_path, monkeypatch):
    rc, report, sent = _run_arty(opts, tmp_path, monkeypatch, admin_text="publish = off\n", mode_text="publish = on\n")
    assert rc == 0 and sent == []
    assert report["publish"] == {"on": False, "configured_by": str(tmp_path / "etc" / "fleet.ini")}


def test_a_publish_setting_that_is_neither_on_nor_off_fails_loudly_and_sends_nothing(opts, tmp_path, monkeypatch):
    rc, report, sent = _run_arty(opts, tmp_path, monkeypatch, admin_text="publish = maybe\n")
    assert rc == 1 and report["result"] == "error" and sent == []
    assert "publish is 'maybe'; it is `on` or `off`" in report["reason"]
    assert report["publish"] == {"on": False, "why": "the setting could not be read"}


def test_no_publish_does_not_read_the_setting_so_a_bad_one_does_not_stop_a_private_run(opts, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "installed", lambda: _boards(Fake("arty", seen=[{"variant": "a7-35"}])))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent = []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append(stage) or True)
    admin = tmp_path / "etc"
    admin.mkdir()
    (admin / "fleet.ini").write_text("[verify]\npublish = maybe\n")
    out = tmp_path / "r.json"
    asked = {**opts, "board": "arty", "report": str(out), "admin_dir": admin, "mode_dir": tmp_path / "none"}
    assert runner.run(asked) == 0 and sent == []
    assert json.loads(out.read_text())["publish"] == {"on": False, "why": "--no-publish"}


INFRA_FLEET_INI = pathlib.Path(__file__).parent / "data" / "infra-fleet.ini"


def test_the_file_the_fleets_root_carries_turns_publishing_on(opts, tmp_path, monkeypatch, capsys):
    """tests/data/infra-fleet.ini is a copy of what fpgas.online-infra writes to /etc/fpgas-verify/fleet.ini in
    the Pi root: ansible/roles/onpi/files/etc/fpgas-verify/fleet.ini, copied by roles/onpi/tasks/fpga_verify.yml
    (infra PR #225). The section, the key and its value are an agreement between the two repositories: rename
    one here and this fails, instead of every board on the fleet going quiet. Change both together."""
    text = INFRA_FLEET_INI.read_text()
    assert "[verify]" in text and "publish = on" in text.splitlines()
    admin = tmp_path / "root-etc"
    admin.mkdir()
    (admin / "fleet.ini").write_text(text)
    assert config.publish(tmp_path / "no-mode.d", admin) == (True, admin / "fleet.ini")
    assert config.PUBLISH == "publish" and "on" in config.ON
    rc, report, sent = _run_arty(opts, tmp_path, monkeypatch, admin_text=text.split("[verify]\n", 1)[1])
    assert rc == 0 and sent[0] == "fpga-verifying" and sent[-1] == "fpga-verified" and report["publish"]["on"]
    assert "  published to the fleet: `publish = on` in " in capsys.readouterr().err


def test_the_publish_setting_reads_like_the_others(tmp_path):
    mode, admin = _dirs(tmp_path)
    assert config.publish(mode, admin) == (False, None)
    assert config.publish(tmp_path / "none", tmp_path / "nor-this") == (False, None)
    (mode / "fpgas-online-multi-board.ini").write_text("[verify]\nfpga-board = auto\npublish = yes\n")
    assert config.publish(mode, admin) == (True, mode / "fpgas-online-multi-board.ini")
    (admin / "a.ini").write_text("[verify]\npublish = on\n")
    (admin / "b.ini").write_text("[verify]\npublish = off\n")
    with pytest.raises(Problem, match="conflicting publish settings"):
        config.publish(mode, admin)


def test_a_test_run_is_never_published_nor_written_over_the_boot_report(opts, tmp_path, monkeypatch, capsys):
    arty = WithTests("arty", ["uart"], seen=[{"variant": "a7-35"}])
    monkeypatch.setattr(runner, "installed", lambda: _boards(arty))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent, written = [], []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append(stage))
    monkeypatch.setattr(runner, "write", lambda report, where: written.append(where) or where)
    assert runner.run({**opts, "board": "arty", "tests": ["uart"], **_fleet(tmp_path)}) == 0
    assert sent == [] and written == ["-"]
    written.clear()
    runner.run({**opts, "board": "arty", "tests": ["uart"], "report": "elsewhere.json"})
    assert written == ["elsewhere.json"]  # --report still says where


def test_a_publish_that_times_out_is_said_and_changes_nothing(monkeypatch, capsys):
    seen = {}

    def hung(argv, check, timeout):
        seen["timeout"] = timeout
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(core.subprocess, "run", hung)
    assert core.publish("fpga-verifying", {"started_at": "now"}, timeout=15) is False
    assert seen["timeout"] == 15
    err = capsys.readouterr().err
    assert "could not publish fpga-verifying" in err and "the report is in" not in err
    assert core.publish("fpga-verified", {"result": "pass"}, "/run/fpgas-online/verify.json") is False
    assert seen["timeout"] == 60
    assert "the report is in /run/fpgas-online/verify.json" in capsys.readouterr().err


def test_every_board_module_is_found():
    assert set(installed()) == {"acorn", "arty", "fomu", "netv2", "tt"}


# -- the progress events ---------------------------------------------------------------------------------------


class Busy(Fake):
    """A board whose check says who the board is and runs two tests, through options["event"], as the board
    modules do."""

    def check(self, host, found, options):
        who = identity.base(options["board_key"], self.name, found)
        options["event"]("fpga-board-identified", identity.details(who))
        for test, result in (("uart", "pass"), ("ddr", self.result)):
            options["event"]("fpga-test-started", {"test": test})
            options["event"]("fpga-test-finished", {"test": test, "result": result, "reason": ""})
        return super().check(host, found, options)


def test_the_site_hears_each_board_found_and_each_test_with_its_board(opts):
    events = []
    arty = Busy("arty", seen=[{"variant": "a7-35", "usb": "1-1"}], result="fail")
    runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(arty), usb=[], pci=[],
                  mode=("auto", "test"))  # fmt: skip
    assert events[0] == ("fpga-board-found", {"board": "arty", "variant": "a7-35", "where": "1-1"})
    assert events[1:] == [
        (
            "fpga-board-identified",
            {"board": "arty", "kind": "arty", "variant": "a7-35", "usb": "1-1", "schema": "fpga-identity/1"},
        ),
        ("fpga-test-started", {"board": "arty", "test": "uart"}),
        ("fpga-test-finished", {"board": "arty", "test": "uart", "result": "pass", "reason": ""}),
        ("fpga-test-started", {"board": "arty", "test": "ddr"}),
        ("fpga-test-finished", {"board": "arty", "test": "ddr", "result": "fail", "reason": ""}),
    ]


class Stops(Fake):
    """A board whose check raises `result`."""

    def check(self, host, found, options):
        raise self.result


@pytest.mark.parametrize(
    "board",
    [
        Fake("fomu", seen=[{"variant": "evt", "usb": "1-2", "serial": "S"}]),  # says nothing itself
        Stops("fomu", seen=[{"variant": "evt", "usb": "1-2", "serial": "S"}], result=Problem("error", "no tool")),
        Stops("fomu", seen=[{"variant": "evt", "usb": "1-2", "serial": "S"}], result=KeyError("x")),
    ],
)
def test_every_board_found_is_identified_once_even_when_its_check_stops_early(opts, board):
    events = []
    report = runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(board), usb=[], pci=[],
                           mode=("auto", "test"))  # fmt: skip
    identified = [d for s, d in events if s == "fpga-board-identified"]
    assert identified == [{"board": "fomu", "kind": "fomu", "variant": "evt", "serial": "S", "usb": "1-2",
                           "schema": "fpga-identity/1"}]  # fmt: skip
    assert report["boards"][0]["identity"] == {"board": "fomu", "kind": "fomu", "variant": "evt", "serial": "S",
                                               "usb": "1-2"}  # fmt: skip


class IdentifiesThenStops(Fake):
    """A board whose check says who the board is (with what it read: the IDCODE), then raises `result`."""

    def check(self, host, found, options):
        who = {**identity.base(options["board_key"], self.name, found), "idcode": "0x13631093", "idcode_version": 1}
        identity.keep(options, who)
        options["event"]("fpga-board-identified", identity.details(who))
        raise self.result


@pytest.mark.parametrize("raised", [KeyError("x"), Problem("error", "the services would not stop")])
def test_a_board_that_stops_after_identifying_itself_keeps_its_identity(opts, raised):
    events = []
    netv2 = IdentifiesThenStops("netv2", seen=[{"variant": "a7-100", "usb": "1-1"}], result=raised)
    report = runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(netv2), usb=[], pci=[],
                           mode=("auto", "test"))  # fmt: skip
    (board,) = report["boards"]
    assert board["result"] == "error"
    assert board["identity"] == {"board": "netv2", "kind": "netv2", "variant": "a7-100", "usb": "1-1",
                                 "idcode": "0x13631093", "idcode_version": 1}  # fmt: skip
    assert [s for s, _ in events].count("fpga-board-identified") == 1
    flat = runner.details(report)
    assert flat["board0_identity_idcode"] == "0x13631093" and flat["board0_identity_idcode_version"] == "1"


class KeepsABadValue(Fake):
    """A board whose check keeps an identity holding a value no event can carry, then crashes sending it."""

    def check(self, host, found, options):
        who = {**identity.base(options["board_key"], self.name, found), "idcode": "0x13631093", "volts": 1.5}
        identity.keep(options, who)
        options["event"]("fpga-board-identified", identity.details(who))
        return super().check(host, found, options)


class ReportsABadValue(Fake):
    """A board whose check passes, with a value no event can carry in the identity it reports."""

    def check(self, host, found, options):
        return {**super().check(host, found, options), "identity": {"board": options["board_key"], "x": b"\0"}}


class ReportsABadName(Fake):
    """A board whose check passes, with a field name that is not a string in the identity it reports."""

    def check(self, host, found, options):
        return {**super().check(host, found, options), "identity": {"board": options["board_key"], 5: "x"}}


class ReportsANonDict(Fake):
    """A board whose check passes, reporting an identity that is not a dict."""

    def check(self, host, found, options):
        return {**super().check(host, found, options), "identity": ["netv2"]}


def test_an_identity_field_name_that_cannot_be_sent_is_an_error_on_that_board_only(opts):
    netv2 = ReportsABadName("netv2", seen=[{"variant": "a7-100", "usb": "1-1"}])
    arty = Fake("arty", seen=[{"variant": "a7-35", "usb": "1-2"}])
    report = runner.verify(opts, _boards(netv2, arty), usb=[], pci=[], mode=("auto", "test"))
    first, second = report["boards"]
    assert first["result"] == "error" and second["result"] == "pass"
    assert "the identity field 5 cannot be sent: an identity's field names must be strings" in first["reason"]
    assert 5 not in first["identity"]
    flat = runner.details(report)
    assert "board0_identity_5" not in flat and "board0_identity_error" not in flat


def test_an_identity_that_is_not_a_dict_is_replaced_by_what_finding_the_board_showed(opts):
    events = []
    netv2 = ReportsANonDict("netv2", seen=[{"variant": "a7-100", "usb": "1-1"}])
    arty = Fake("arty", seen=[{"variant": "a7-35", "usb": "1-2"}])
    report = runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(netv2, arty), usb=[],
                           pci=[], mode=("auto", "test"))  # fmt: skip
    first, second = report["boards"]
    assert first["result"] == "error" and second["result"] == "pass"
    assert "the identity cannot be sent: an identity must be a dict, not ['netv2']" in first["reason"]
    assert first["identity"] == identity.base("netv2", "netv2", {"variant": "a7-100", "usb": "1-1"})
    identified = [d for s, d in events if s == "fpga-board-identified" and d["board"] == "netv2"]
    assert identified == [{**first["identity"], "schema": identity.SCHEMA}]
    assert runner.details(report)["result"] == "error"


@pytest.mark.parametrize(("ident", "why"), [
    (["arty"], "an identity must be a dict, not ['arty']"),
    ("arty", "an identity must be a dict, not 'arty'"),
    ({"board": "arty", 5: "x"}, "identity field 5: an identity's field names must be strings, not 5"),
])  # fmt: skip
def test_the_verified_event_says_why_a_non_dict_identity_or_a_bad_field_name_is_not_there(opts, ident, why):
    report = {"result": "pass", "boards": [{"board": "arty", "result": "pass", "identity": ident}]}
    out = runner.details(report)
    assert out["board0_identity_error"] == why
    assert not [k for k in out if k.startswith("board0_identity_") and k != "board0_identity_error"]


@pytest.mark.parametrize("bad", [KeepsABadValue, ReportsABadValue])
def test_an_identity_value_that_cannot_be_sent_is_an_error_on_that_board_only(opts, bad):
    events = []
    netv2 = bad("netv2", seen=[{"variant": "a7-100", "usb": "1-1"}])
    arty = Fake("arty", seen=[{"variant": "a7-35", "usb": "1-2"}])
    report = runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(netv2, arty), usb=[],
                           pci=[], mode=("auto", "test"))  # fmt: skip
    first, second = report["boards"]
    field = "volts" if bad is KeepsABadValue else "x"
    assert first["result"] == "error" and f"the identity field {field} cannot be sent" in first["reason"]
    assert field not in first["identity"] and second["result"] == "pass" and arty.checked
    flat = runner.details(report)  # fpga-verified is still sent
    assert flat["result"] == "error" and f"board0_identity_{field}" not in flat
    if bad is KeepsABadValue:  # the identified event its check could not send is sent without the field
        identified = [d for s, d in events if s == "fpga-board-identified" and d["board"] == "netv2"]
        assert identified == [{"board": "netv2", "kind": "netv2", "variant": "a7-100", "usb": "1-1",
                               "idcode": "0x13631093", "schema": "fpga-identity/1"}]  # fmt: skip


def test_the_verified_event_says_why_an_identity_it_cannot_carry_is_not_there(opts):
    report = {"result": "pass", "boards": [{"board": "arty", "result": "pass", "identity": {"volts": 1.5}}]}
    out = runner.details(report)
    assert out["board0_identity_error"].startswith("identity field volts: ")
    assert "board0_identity_volts" not in out


def test_a_board_that_identifies_itself_is_not_identified_again(opts):
    events = []
    runner.verify({**opts, "event": lambda s, d: events.append((s, d))},
                  _boards(Busy("arty", seen=[{"variant": "a7-35", "usb": "1-1"}])), usb=[], pci=[],
                  mode=("auto", "test"))  # fmt: skip
    assert [s for s, _ in events].count("fpga-board-identified") == 1


def test_the_identity_in_the_verified_event_is_flat_strings(opts):
    who = {"board": "acorn", "flash_quad": True, "idcode_version": 1}
    board = {"board": "acorn", "result": "pass", "identity": who}
    report = {"result": "pass", "boards": [board]}
    out = runner.details(report)
    assert out["board0_identity_flash_quad"] == "true" and out["board0_identity_idcode_version"] == "1"
    assert "board0_identity_schema" not in out


def test_two_boards_of_a_kind_are_told_apart_in_the_events(opts):
    events = []
    acorns = Busy("acorn", seen=[{"variant": "cle-215+", "bdf": "0001:01:00.0"},
                                    {"variant": "cle-101", "bdf": "0002:01:00.0"}])  # fmt: skip
    runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(acorns), usb=[], pci=[],
                  mode=("auto", "test"))  # fmt: skip
    found = [d["board"] for s, d in events if s == "fpga-board-found"]
    assert found == ["acorn@0001:01:00.0", "acorn@0002:01:00.0"]
    assert {d["board"] for s, d in events if s == "fpga-test-started"} == set(found)


def test_no_board_is_an_event_too(opts):
    events = []
    runner.verify({**opts, "event": lambda s, d: events.append((s, d))}, _boards(Fake("arty")), usb=[], pci=[],
                  mode=("auto", "test"))  # fmt: skip
    assert [s for s, _ in events] == ["fpga-no-board"]
    assert "none of the installed boards" in events[0][1]["reason"]


def test_the_events_go_out_in_order_and_a_dead_broker_stops_the_progress_ones(opts, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "installed", lambda: _boards(Busy("arty", seen=[{"variant": "a7-35"}])))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent = []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append((stage, details)) or True)
    out = tmp_path / "r.json"
    runner.run({**opts, "board": "arty", "report": str(out), **_fleet(tmp_path)})
    assert [s for s, _ in sent] == ["fpga-verifying", "fpga-board-found", "fpga-board-identified",
                                    "fpga-test-started", "fpga-test-finished", "fpga-test-started",
                                    "fpga-test-finished", "fpga-verified"]  # fmt: skip
    assert all(isinstance(v, str) for _, d in sent for v in d.values())
    assert sent[1][1] == {"board": "arty", "variant": "a7-35", "where": "-"}
    sent.clear()
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append(stage) and False)
    runner.run({**opts, "board": "arty", "report": str(out), **_fleet(tmp_path)})
    assert sent == ["fpga-verifying", "fpga-verified"]  # one timeout, not one per test; the result is still tried


def test_the_gate_events_are_the_ones_the_site_reads():
    """fpgas.online-site's fpga_states() reads only fpga-verifying and fpga-verified (FPGA_STAGES); the rest are
    progress, and must not be mistaken for them."""
    assert {"fpga-verifying", "fpga-verified"} <= set(runner.EVENTS)
    # pi-identified is the Pi's, not a board's: the site's label builder reads it (fleet/hwid.py PI_STAGE, #76)
    assert all(s.startswith("fpga-") for s in runner.EVENTS if s != "pi-identified")


class Crashes(Fake):
    def check(self, host, found, options):
        raise IndexError("list index out of range")


def test_a_board_check_that_crashes_is_an_error_and_the_others_are_still_checked(opts):
    bad, good = Crashes("acorn", seen=[{"variant": "cle-215+"}]), Fake("arty", seen=[{"variant": "a7-35"}])
    report = runner.verify(opts, _boards(bad, good), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "error"
    assert report["boards"][0]["reason"] == "the check crashed: IndexError: list index out of range"
    assert report["boards"][1]["result"] == "pass"


def test_even_a_crash_outside_any_board_gives_a_report_and_fpga_verified(opts, tmp_path, monkeypatch):
    def broken(options):
        raise KeyError("boards")

    monkeypatch.setattr(runner, "verify", broken)
    sent = []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append((stage, details)) or True)
    out = tmp_path / "r.json"
    assert runner.run({**opts, "report": str(out), **_fleet(tmp_path)}) == 1
    report = json.loads(out.read_text())
    assert report["result"] == "error" and "KeyError" in report["reason"]
    assert sent[-1][0] == "fpga-verified" and sent[-1][1]["result"] == "error"


def test_a_fact_the_old_record_lacks_is_added_quietly_not_a_change(opts):
    """An upgrade that reads more (the Acorn's DNA) must not make every stateful host report "changed" once."""
    old = Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    runner.verify(opts, _boards(old), usb=[], pci=[], mode=("auto", "test"))
    _record(opts, state.load(opts["state"]), 1)  # recorded by the version before dna

    class Reads(Fake):
        def check(self, host, found, options):
            report = super().check(host, found, options)
            report["state"]["dna"] = "0x54b48664b04854"
            return report

    report = runner.verify(opts, _boards(Reads("arty", seen=[{"variant": "a7-35", "serial": "A"}])), usb=[], pci=[],
                           mode=("auto", "test"))  # fmt: skip
    assert report["result"] == "pass" and "changes" not in report["state"] and report["state"]["added"]
    assert state.load(opts["state"])["arty"]["dna"] == "0x54b48664b04854"
    # and the next run sees the same facts: nothing to add, nothing changed
    report = runner.verify(opts, _boards(Reads("arty", seen=[{"variant": "a7-35", "serial": "A"}])), usb=[], pci=[],
                           mode=("auto", "test"))  # fmt: skip
    assert report["result"] == "pass" and "added" not in report["state"]


def test_a_fact_that_differs_is_still_a_change(opts):
    runner.verify(opts, _boards(Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}])), usb=[], pci=[],
                  mode=("auto", "test"))  # fmt: skip
    report = runner.verify(opts, _boards(Fake("arty", seen=[{"variant": "a7-35", "serial": "A"}], flash="bbbb")),
                           usb=[], pci=[], mode=("auto", "test"))  # fmt: skip
    assert report["result"] == "changed"


class Seen(Fake):
    """A board whose state this run is `facts`."""

    def __init__(self, name, facts, **kw):
        super().__init__(name, seen=[{"variant": "cle-215+"}], **kw)
        self.now = facts

    def check(self, host, found, options):
        return {"board": self.name, "variant": "cle-215+", "result": self.result, "state": dict(self.now)}


def _record(opts, boards, version):
    state.save(boards, "then", opts["state"])
    data = json.loads(opts["state"].read_text())
    data["schema_version"] = version
    opts["state"].write_text(json.dumps(data))


def test_a_swapped_board_whose_flash_was_not_read_last_time_is_changed(opts):
    """Recorded when BAR0 could not be read (no flash, no DNA); then the Acorn was swapped for another of the
    same variant. Its flash IDs were never recorded, so they are not an upgrade's new facts: changed."""
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "variant": "cle-215+"}}, state.SCHEMA_VERSION)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "variant": "cle-215+", "dna": "0x1", "flash": {"jedec": "0x010219"}})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "changed"
    assert any("flash: not recorded before" in c for c in report["state"]["changes"])
    assert any("dna: not recorded before" in c for c in report["state"]["changes"])  # the record's version has dna


def test_on_a_record_from_before_dna_only_dna_is_added_quietly(opts):
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "flash": {"jedec": "0x010219"}}}, 1)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "flash": {"jedec": "0x010219"}, "dna": "0x1"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"]
    boards, version = state.load_record(opts["state"])
    assert boards["acorn"]["dna"] == "0x1" and version == state.SCHEMA_VERSION
    _record(opts, {"acorn": {"bdf": "0001:01:00.0"}}, 1)
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "changed"  # the flash is not one of the version's new facts


def test_an_idcode_recorded_without_its_version_gets_its_version_quietly(opts):
    """Before schema 3 a NeTV2 on a Pi 5 recorded openFPGALoader's masked IDCODE; now the whole one is read."""
    _record(opts, {"netv2": {"variant": "a7-35", "idcode": "0x0362d093"}}, 2)
    now = Seen("netv2", {"variant": "a7-35", "idcode": "0x1362d093"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"]
    boards, version = state.load_record(opts["state"])
    assert boards["netv2"]["idcode"] == "0x1362d093" and version == state.SCHEMA_VERSION


def test_an_idcode_of_another_part_or_version_is_still_a_change(opts):
    _record(opts, {"netv2": {"variant": "a7-35", "idcode": "0x03631093"}}, 2)  # another part, old record
    now = Seen("netv2", {"variant": "a7-35", "idcode": "0x1362d093"})
    assert runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))["result"] == "changed"
    _record(opts, {"netv2": {"variant": "a7-35", "idcode": "0x0362d093"}}, 3)  # a whole IDCODE: another chip
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["state"]["changes"] == ["netv2.idcode: was '0x0362d093', now '0x1362d093'"]


def test_an_arty_idcode_on_a_record_from_before_it_is_added_quietly(opts):
    _record(opts, {"arty": {"variant": "a7-35", "serial": "A"}}, 2)
    now = Seen("arty", {"variant": "a7-35", "serial": "A", "idcode": "0x0362d093"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"]


@pytest.mark.parametrize("name", ["arty", "netv2"])
def test_an_arty_or_netv2_dna_on_a_record_from_before_it_is_added_quietly(opts, name):
    """Before schema 5 only the Acorn read its DNA: the Arty's and NeTV2's first one is not a change."""
    facts = {"variant": "a7-35", "idcode": "0x0362d093", **({"serial": "A"} if name == "arty" else {})}
    _record(opts, {name: facts}, 4)
    now = Seen(name, {**facts, "dna": "0x0054b48664b04854"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"] and "changes" not in report["state"]
    boards, version = state.load_record(opts["state"])
    assert boards[name]["dna"] == "0x0054b48664b04854" and version == state.SCHEMA_VERSION
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))  # and stays so
    assert report["result"] == "pass" and "added" not in report["state"]
    other = Seen(name, {**facts, "dna": "0x0011223344556677"})  # then another board of the same part: changed
    report = runner.verify(opts, _boards(other), usb=[], pci=[], mode=("auto", "test"))
    assert report["state"]["changes"] == [f"{name}.dna: was '0x0054b48664b04854', now '0x0011223344556677'"]


def test_a_dna_missing_from_a_record_of_this_version_is_a_change(opts):
    """Recorded when the DNA could not be read; a DNA now may be a board swapped meanwhile."""
    _record(opts, {"arty": {"variant": "a7-35", "serial": "A"}}, state.SCHEMA_VERSION)
    now = Seen("arty", {"variant": "a7-35", "serial": "A", "dna": "0x0054b48664b04854"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "changed"
    assert report["state"]["changes"] == ["arty.dna: not recorded before, now '0x0054b48664b04854'"]


def test_a_dna_recorded_without_its_leading_zeros_is_respelled_quietly(opts):
    """Before schema 4 the Acorn's DNA was recorded as f"{dna:#x}"; identity.py writes all 16 digits."""
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "dna": "0x54b48664b04854"}}, 3)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "dna": "0x0054b48664b04854"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"]
    boards, version = state.load_record(opts["state"])
    assert boards["acorn"]["dna"] == "0x0054b48664b04854" and version == state.SCHEMA_VERSION
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and "added" not in report["state"]


def test_another_dna_is_still_a_change_and_a_respelling_is_one_on_a_new_record(opts):
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "dna": "0x54b48664b04855"}}, 3)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "dna": "0x0054b48664b04854"})
    assert runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))["result"] == "changed"
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "dna": "0x54b48664b04854"}}, 4)
    assert runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))["result"] == "changed"


S25FS = {"part": "S25FS256S", "jedec": "0x010219", "unique_id": "ab" * 16, "slots": {"operational": "1"}}


def test_a_flash_part_renamed_with_the_same_ids_is_recorded_quietly(opts):
    """Before schema 4 an S25FS256S was called an S25FL256S (bytes 1-3 only): a naming correction."""
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "flash": {**S25FS, "part": "S25FL256S"}}}, 3)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "flash": S25FS})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"]
    boards, version = state.load_record(opts["state"])
    assert boards["acorn"]["flash"] == S25FS and version == state.SCHEMA_VERSION


@pytest.mark.parametrize(
    "recorded",
    [
        {**S25FS, "part": "S25FL256S", "unique_id": "cd" * 16},  # another flash of the same kind
        {**S25FS, "part": "S25FL512S", "jedec": "0x010220"},  # another kind of flash
        {**S25FS, "part": "S25FL256S", "slots": {"operational": "0"}},  # renamed, and rewritten
    ],
)
def test_a_flash_that_really_changed_is_still_a_change_through_a_rename(opts, recorded):
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "flash": recorded}}, 3)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "flash": S25FS})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "changed"


def test_a_flash_part_renamed_on_a_new_record_is_a_change(opts):
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "flash": {**S25FS, "part": "S25FL256S"}}}, 4)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "flash": S25FS})
    assert runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))["result"] == "changed"


def test_an_acorns_7_digit_idcode_takes_its_whole_one_quietly(opts):
    """Before schema 3 the Acorn recorded `f"{idcode & 0x0FFFFFFF:#x}"`: 0x3636093, seven hex digits."""
    acorn = {"bdf": "0001:01:00.0", "variant": "cle-215+", "dna": "0x1"}
    _record(opts, {"acorn": {**acorn, "idcode": "0x3636093"}}, 2)
    now = Seen("acorn", {**acorn, "idcode": "0x13636093"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"] and "changes" not in report["state"]
    boards, version = state.load_record(opts["state"])
    assert boards["acorn"]["idcode"] == "0x13636093" and version == state.SCHEMA_VERSION
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))  # and stays so
    assert report["result"] == "pass" and "added" not in report["state"]


def test_an_idcode_on_a_schema_1_record_is_widened_too(opts):
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "idcode": "0x3636093"}}, 1)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "idcode": "0x13636093", "dna": "0x1"})
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["result"] == "pass" and report["state"]["added"]  # the DNA (schema 2) is added quietly too
    boards, _ = state.load_record(opts["state"])
    assert (boards["acorn"]["idcode"], boards["acorn"]["dna"]) == ("0x13636093", "0x1")
    _record(opts, {"acorn": {"bdf": "0001:01:00.0", "idcode": "0x3631093"}}, 1)  # another part
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert report["state"]["changes"] == ["acorn.idcode: was '0x3631093', now '0x13636093'"]


def test_a_run_that_errs_adds_nothing_to_the_record(opts):
    _record(opts, {"acorn": {"bdf": "0001:01:00.0"}}, 1)
    now = Seen("acorn", {"bdf": "0001:01:00.0", "dna": "0x1"}, result="error")
    report = runner.verify(opts, _boards(now), usb=[], pci=[], mode=("auto", "test"))
    assert "added" not in report["state"]
    assert "dna" not in state.load(opts["state"])["acorn"]


# -- lock files ------------------------------------------------------------------------------------------------


class Opens:
    """Wraps os.open: records each (path, flags), and can refuse with EACCES as fs.protected_regular does."""

    def __init__(self, monkeypatch, module, refuse=False):
        self.calls, self.refuse, self.real = [], refuse, module.os.open
        monkeypatch.setattr(module.os, "open", self)

    def __call__(self, path, flags, mode=0o777):
        self.calls.append((str(path), flags))
        if self.refuse:
            raise PermissionError(13, "Permission denied", str(path))
        return self.real(path, flags, mode)


def test_an_existing_lock_file_is_opened_without_o_creat(tmp_path, monkeypatch):
    import os

    lock = tmp_path / "board.lock"
    lock.write_text("")
    opens = Opens(monkeypatch, core)
    _hold(lock)
    assert opens.calls and all(not flags & os.O_CREAT for _, flags in opens.calls)
    assert all(not flags & (os.O_WRONLY | os.O_RDWR | os.O_TRUNC) for _, flags in opens.calls)


def test_a_missing_lock_file_is_created_0644_with_o_excl(tmp_path, monkeypatch):
    import os

    old = os.umask(0o022)
    try:
        lock = tmp_path / "run" / "board.lock"
        opens = Opens(monkeypatch, core)
        _hold(lock)
    finally:
        os.umask(old)
    assert (lock.stat().st_mode & 0o777) == 0o644
    created = [flags for _, flags in opens.calls if flags & os.O_CREAT]
    assert created and all(flags & os.O_EXCL for flags in created)


def test_a_lock_file_that_cannot_be_opened_is_a_clear_error(tmp_path, monkeypatch):
    lock = tmp_path / "board.lock"
    lock.write_text("")
    Opens(monkeypatch, core, refuse=True)
    with pytest.raises(Problem) as refused:
        _hold(lock)
    assert str(lock) in str(refused.value) and "owned by" in str(refused.value)


def _hold(lock):
    with core.hold_lock(lock, "board"):
        pass


def test_a_normal_lock_file_is_opened(tmp_path):
    lock = tmp_path / "board.lock"
    lock.write_text("")
    _hold(lock)
    assert lock.is_file() and not lock.is_symlink()


@pytest.mark.parametrize("target", ["dangling", "real"])
def test_a_lock_file_that_is_a_symlink_is_refused_and_named(tmp_path, target):
    # A dangling link made the plain open fail with ENOENT and the O_EXCL create with EEXIST, for ever, at 100%
    # CPU, before the bounded wait. A link, dangling or to a real file, is never followed: a clear error.
    real = tmp_path / "elsewhere"
    if target == "real":
        real.write_text("keep")
    lock = tmp_path / "board.lock"
    lock.symlink_to(real)
    with pytest.raises(Problem) as refused:
        _hold(lock)
    assert str(lock) in refused.value.reason and "symlink" in refused.value.reason
    assert lock.is_symlink() and (real.read_text() == "keep" if target == "real" else not real.exists())


def test_a_lock_file_that_keeps_vanishing_is_an_error_not_a_spin(tmp_path, monkeypatch):
    import os

    lock = tmp_path / "board.lock"
    calls = []

    def racing(path, flags, mode=0o777):  # gone for the plain open, there for the create: every time
        calls.append(flags)
        raise FileExistsError(17, "File exists") if flags & os.O_CREAT else FileNotFoundError(2, "No such file")

    monkeypatch.setattr(core.os, "open", racing)
    with pytest.raises(Problem, match="gone, then there") as refused:
        _hold(lock)
    assert str(lock) in refused.value.reason and len(calls) == 2 * core.LOCK_OPEN_TRIES
    assert all(flags & os.O_NOFOLLOW for flags in calls)


def test_hold_lock_flock_works_on_the_read_only_descriptor(tmp_path):
    import fcntl

    lock = tmp_path / "board.lock"
    with core.hold_lock(lock, "board"), open(lock) as other, pytest.raises(BlockingIOError):
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


# -- the report file -----------------------------------------------------------------------------------------


def test_the_report_replaces_the_old_one_whole_and_stays_readable_by_everyone(tmp_path):
    out = tmp_path / "run" / "verify.json"
    assert runner.write({"result": "pass"}, str(out)) == str(out)
    assert json.loads(out.read_text()) == {"result": "pass"}
    runner.write({"result": "fail"}, str(out))
    assert json.loads(out.read_text()) == {"result": "fail"}
    assert out.stat().st_mode & 0o777 == 0o644  # fpgas-tt and the pi user read it
    assert [p.name for p in out.parent.iterdir()] == ["verify.json"]  # nothing left beside it


def test_a_report_that_cannot_be_finished_leaves_the_old_one_untouched(tmp_path, monkeypatch):
    out = tmp_path / "verify.json"
    runner.write({"result": "pass"}, str(out))

    def refuse(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(runner.os, "replace", refuse)
    with pytest.raises(OSError):
        runner.write({"result": "fail"}, str(out))
    assert json.loads(out.read_text()) == {"result": "pass"}  # a reader never sees half a report
    assert [p.name for p in tmp_path.iterdir()] == ["verify.json"]


# -- the services a check stops -------------------------------------------------------------------------------


class Stops(Fake):
    """A board whose check stops a service, as the TT FPGA's does, and leaves the start to the runner."""

    def check(self, host, found, options):
        options["restart_later"].append("fpgas-tt.service")
        return super().check(host, found, options)


def _stopping_run(monkeypatch, start=(0, ""), on_start=None):
    monkeypatch.setattr(runner, "installed", lambda: _boards(Stops("tt", seen=[{"variant": "tt-fpga"}])))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    order = []
    real_write = runner.write

    def write(report, where):
        order.append(("write", report["result"]))
        return real_write(report, where)

    def command(argv, timeout):
        order.append(("run", argv))
        if on_start:
            on_start()
        return start

    monkeypatch.setattr(runner, "write", write)
    monkeypatch.setattr(runner, "run_command", command)
    return order


def test_a_stopped_service_is_started_only_after_the_report_is_written(opts, tmp_path, monkeypatch):
    order = _stopping_run(monkeypatch)
    out = tmp_path / "verify.json"
    assert runner.run({**opts, "board": "tt", "report": str(out)}) == 0
    assert order == [("write", "pass"), ("run", ["systemctl", "start", "--no-block", "fpgas-tt.service"])]
    assert "services_failed" not in json.loads(out.read_text())


def test_a_service_that_cannot_be_started_again_is_an_error_in_the_report(opts, tmp_path, monkeypatch):
    order = _stopping_run(monkeypatch, start=(5, "Unit fpgas-tt.service not found."))
    out = tmp_path / "verify.json"
    assert runner.run({**opts, "board": "tt", "report": str(out)}) == 1
    assert [o[0] for o in order] == ["write", "run", "write"] and order[-1] == ("write", "error")
    report = json.loads(out.read_text())
    assert report["result"] == "error"
    assert report["services_failed"] == ["fpgas-tt.service was not started again: Unit fpgas-tt.service not found."]
    assert "fpgas-tt.service was not started again" in report["reason"]


def test_a_report_on_stdout_is_one_document_printed_after_the_start(opts, monkeypatch, capsys):
    order = _stopping_run(monkeypatch, start=(5, "Unit fpgas-tt.service not found."))
    assert runner.run({**opts, "board": "tt", "report": "-"}) == 1
    assert [o[0] for o in order] == ["run", "write"]
    assert json.loads(capsys.readouterr().out)["result"] == "error"  # one JSON document, not two


def test_a_board_that_stops_nothing_starts_nothing(opts, tmp_path, monkeypatch):
    order = _stopping_run(monkeypatch)
    monkeypatch.setattr(runner, "installed", lambda: _boards(Fake("arty", seen=[{"variant": "a7-35"}])))
    assert runner.run({**opts, "board": "arty", "report": str(tmp_path / "r.json")}) == 0
    assert order == [("write", "pass")]


def test_the_report_on_disk_is_whole_when_the_service_is_started(opts, tmp_path, monkeypatch):
    out = tmp_path / "verify.json"
    seen = []
    _stopping_run(monkeypatch, on_start=lambda: seen.append(json.loads(out.read_text())["result"]))
    assert runner.run({**opts, "board": "tt", "report": str(out)}) == 0
    assert seen == ["pass"]  # what a service reading the report as it starts finds


def test_a_report_that_cannot_be_written_still_starts_the_service_and_is_loud(opts, tmp_path, monkeypatch):
    order = _stopping_run(monkeypatch)

    def full(report, where):
        raise OSError("No space left on device")

    monkeypatch.setattr(runner, "write", full)
    with pytest.raises(OSError):
        runner.run({**opts, "board": "tt", "report": str(tmp_path / "verify.json")})
    assert order == [("run", ["systemctl", "start", "--no-block", "fpgas-tt.service"])]


def test_an_interrupted_check_still_starts_the_service(opts, tmp_path, monkeypatch):
    order = _stopping_run(monkeypatch)

    def interrupted(options, *a, **k):
        options["restart_later"].append("fpgas-tt.service")
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "verify", interrupted)
    with pytest.raises(KeyboardInterrupt):
        runner.run({**opts, "board": "tt", "report": str(tmp_path / "verify.json")})
    assert order == [("run", ["systemctl", "start", "--no-block", "fpgas-tt.service"])]


def test_a_report_path_that_is_not_a_plain_file_is_written_through_not_replaced(tmp_path):
    """As root, renaming a file over /dev/null or /dev/stdout would replace the device for everyone."""
    real = tmp_path / "real.json"
    real.write_text("old")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    assert runner.write({"result": "pass"}, str(link)) == str(link)
    assert link.is_symlink() and json.loads(real.read_text()) == {"result": "pass"}
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        runner.write({"result": "fail"}, str(fifo))
        assert json.loads(os.read(reader, 4096)) == {"result": "fail"}
    finally:
        os.close(reader)
    assert stat.S_ISFIFO(fifo.stat().st_mode)  # still the pipe, not a file renamed over it
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link.json", "pipe", "real.json"]


def test_a_temporary_file_is_not_left_when_the_report_cannot_be_made_readable(tmp_path, monkeypatch):
    def refuse(path, mode):
        raise PermissionError("chmod")

    monkeypatch.setattr(runner.os, "chmod", refuse)
    with pytest.raises(PermissionError):
        runner.write({"result": "pass"}, str(tmp_path / "verify.json"))
    assert list(tmp_path.iterdir()) == []


def test_a_failed_check_says_whether_it_was_published_before_its_conclusion(opts, tmp_path, monkeypatch, capsys):
    """The publish line is with the run's own lines; the plain conclusion (conclusion.py) still comes last and
    names the report that was written."""
    monkeypatch.setattr(runner, "installed", lambda: _boards(Fake("arty", seen=[{"variant": "a7-35"}], result="fail")))
    monkeypatch.setattr(runner, "usb_devices", lambda: [])
    monkeypatch.setattr(runner, "pci_devices", lambda: [])
    sent = []
    monkeypatch.setattr(runner, "publish", lambda stage, details, *a, **k: sent.append(stage) or True)
    fleet = _fleet(tmp_path)
    out = tmp_path / "r.json"
    assert runner.run({"state": opts["state"], "board": "arty", "report": str(out), **fleet}) == 1
    err = capsys.readouterr().err
    assert err.index("  published to the fleet: ") < err.index("RESULT: FAIL: a board did not pass.")
    assert f"(JSON): {out}" in err.split("RESULT:")[1]
    assert sent[0] == "fpga-verifying" and sent[-1] == "fpga-verified"


# -- what each board's check should run (checks.py, #340, #339) -----------------------------------------------


class Planned(Fake):
    """A Fake whose whole check plans uart, ddr and wiring, and cannot have jtag."""

    def planned(self, variant, options=None, found=None):
        return ["uart", "ddr", "wiring"]

    def not_applicable(self, variant, found=None):
        return {"jtag": "it has no JTAG port"}

    def about(self, variant, found=None):
        return {"uart": "text echoes back", "ddr": "the memory test passes", "wiring": "each wire"}


class PlanStops(Planned):
    def check(self, host, found, options):
        raise Problem("error", "no bitstreams installed")


class PlanCrashes(Planned):
    def check(self, host, found, options):
        raise KeyError("x")


def test_a_board_report_says_what_its_whole_check_plans_and_what_cannot_apply(opts):
    board = Planned("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    (b,) = runner.verify(opts, _boards(board), usb=[], pci=[], mode=("arty", "test"))["boards"]
    assert b["planned"] == ["uart", "ddr", "wiring"]
    assert b["groups"] == {"uart": "peripherals", "ddr": "memory", "wiring": "basic"}
    assert b["not_applicable"] == {"jtag": "it has no JTAG port"}
    # the stand-in's check ran none of them and gave no reason: each planned test says it did not run
    assert b["not_run"] == dict.fromkeys(["uart", "ddr", "wiring"], "the check stopped before it")


@pytest.mark.parametrize(
    "board, why", [(PlanStops, "no bitstreams installed"), (PlanCrashes, "the check crashed: KeyError: 'x'")]
)
def test_a_check_that_stops_early_still_lists_its_planned_tests_as_not_run_with_why(opts, board, why):
    """#339: a refusal, a Problem or a crash before the first test used to leave the event with no tests at all."""
    stopped = board("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    report = runner.verify(opts, _boards(stopped), usb=[], pci=[], mode=("arty", "test"))
    (b,) = report["boards"]
    assert b["planned"] == ["uart", "ddr", "wiring"] and b["reason"] == why
    assert b["not_run"] == dict.fromkeys(b["planned"], f"the check stopped before it: {why}")
    d = runner.details(report)
    assert d["board0_planned"] == "uart ddr wiring" and d["board0_groups"] == "uart=peripherals ddr=memory wiring=basic"
    assert d["board0_not_run"] == "uart, ddr, wiring"
    assert d["board0_not_run_ddr"] == f"the check stopped before it: {why}"
    assert d["board0_not_applicable_jtag"] == "it has no JTAG port"
    assert all(isinstance(v, str) and len(v) < 300 for v in d.values())  # the site cuts a value at 300


def test_a_run_of_named_tests_reports_no_plan(opts):
    """--test runs part of the check: what the whole check plans is not said, and nothing is published."""
    board = Planned("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    board.tests = {"uart": {}}
    (b,) = runner.verify({**opts, "tests": ["uart"]}, _boards(board), usb=[], pci=[], mode=("arty", "test"))["boards"]
    assert not {"planned", "groups", "not_applicable", "not_run"} & set(b)


def test_a_reason_a_board_gave_for_a_test_not_run_is_kept(opts):
    class OwnReason(Planned):
        def check(self, host, found, options):
            return {"board": self.name, "variant": "a7-35", "result": "fail", "reason": "uart fail: no banner",
                    "tests": [{"test": "uart", "result": "fail"}],
                    "not_run": {"ddr": "it needs uart to pass first"}}  # fmt: skip

    board = OwnReason("arty", seen=[{"variant": "a7-35", "serial": "A"}])
    (b,) = runner.verify(opts, _boards(board), usb=[], pci=[], mode=("arty", "test"))["boards"]
    assert b["not_run"] == {"ddr": "it needs uart to pass first",
                            "wiring": "the check stopped before it: uart fail: no banner"}  # fmt: skip


def test_a_not_run_entry_that_is_not_a_planned_test_gets_no_key_of_its_own(opts):
    """The Acorn's not_run can hold "scratch over P2 UART" (part of `scratch`, which ran): a key with spaces would
    not be a test the site has a column for. It stays in board<i>_not_run."""

    class PartOf(Planned):
        def check(self, host, found, options):
            return {"board": self.name, "variant": "a7-35", "result": "pass",
                    "tests": [{"test": t, "result": "pass"} for t in ("uart", "ddr", "wiring")],
                    "not_run": {"ddr over P2 UART": "this host's setup is not known"}}  # fmt: skip

    report = runner.verify(opts, _boards(PartOf("arty", seen=[{"variant": "a7-35"}])), usb=[], pci=[],
                           mode=("arty", "test"))  # fmt: skip
    d = runner.details(report)
    assert d["board0_not_run"] == "ddr over P2 UART"
    assert not [k for k in d if k.startswith("board0_not_run_")]


def test_a_board_whose_plan_cannot_be_made_is_an_error_and_its_results_stand(opts):
    class BadPlan(Planned):
        def planned(self, variant, options=None, found=None):
            return ["uart", "no-such-test"]

    report = runner.verify(opts, _boards(BadPlan("arty", seen=[{"variant": "a7-35"}])), usb=[], pci=[],
                           mode=("arty", "test"))  # fmt: skip
    (b,) = report["boards"]
    assert report["result"] == b["result"] == "error" and "planned" not in b
    assert b["reason"] == "what its check plans could not be said: KeyError: 'no-such-test'"


def test_every_per_test_reason_in_the_event_fits_what_the_site_keeps(opts):
    class LongStop(Planned):
        def check(self, host, found, options):
            raise Problem("error", "y" * 500)

    d = runner.details(runner.verify(opts, _boards(LongStop("arty", seen=[{"variant": "a7-35"}])), usb=[], pci=[],
                                     mode=("arty", "test")))  # fmt: skip
    per_test = {k: v for k, v in d.items() if k.startswith(("board0_not_run_", "board0_not_applicable_"))}
    assert per_test and all(len(v) <= 300 for v in per_test.values())
    assert d["board0_not_run_ddr"].endswith(" … (the whole reason is the board's)") and len(d["board0_reason"]) == 500


def test_a_crashed_check_has_its_derived_wiring_not_run_and_says_where_it_comes_from(opts):
    class DerivesThenCrashes(PlanCrashes):
        def derived(self, variant, found=None):
            return {"wiring": (("uart", "ddr"), "its UART and DDR lines")}

    report = runner.verify(opts, _boards(DerivesThenCrashes("arty", seen=[{"variant": "a7-35"}])), usb=[], pci=[],
                           mode=("arty", "test"))  # fmt: skip
    (b,) = report["boards"]
    assert b["result"] == "error" and b["not_run"]["wiring"] == "it is derived from uart, ddr: uart, ddr did not run"
    assert runner.details(report)["board0_wiring_from"] == "its UART and DDR lines"


def test_the_event_says_what_each_planned_test_checks(opts):
    class Described(Planned):
        def about(self, variant, found=None):
            return {"uart": "text echoes back", "ddr": "the memory test passes", "wiring": "each wire", "x": "unused"}

    report = runner.verify(opts, _boards(Described("arty", seen=[{"variant": "a7-35"}])), usb=[], pci=[],
                           mode=("arty", "test"))  # fmt: skip
    d = runner.details(report)
    assert {k: v for k, v in d.items() if k.startswith("board0_about_")} == {
        "board0_about_uart": "text echoes back", "board0_about_ddr": "the memory test passes",
        "board0_about_wiring": "each wire"}  # fmt: skip


def test_a_planned_test_with_no_description_is_a_board_error_not_a_silent_gap(opts):
    class Undescribed(Planned):
        def about(self, variant, found=None):
            return {"uart": "text echoes back"}

    (b,) = runner.verify(opts, _boards(Undescribed("arty", seen=[{"variant": "a7-35"}])), usb=[], pci=[],
                         mode=("arty", "test"))["boards"]  # fmt: skip
    assert b["result"] == "error" and b["reason"] == "what its check plans could not be said: KeyError: 'ddr'"
