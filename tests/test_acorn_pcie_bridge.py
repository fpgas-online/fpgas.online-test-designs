"""Tests for the Acorn's re-bind of a PCIe host bridge the kernel gave up at boot (boards/acorn/bridge.py, #328).

The kernel lines are from acorn-linden's host (a Raspberry Pi 5): the boot of 26 November 2026, when the card did
not answer the first configuration read, and the re-bind of 12 December 2026, which brought it back. AGAIN is the probe
line of the boot after the power cycle of 18 December 2026, when the card answered.
"""

import json

import pytest
from fpgas_online_verify import core, runner
from fpgas_online_verify.boards.acorn import BOARD as ACORN
from fpgas_online_verify.boards.acorn import bridge
from fpgas_online_verify.core import Problem

PI5 = "Raspberry Pi 5 Model B Rev 1.1"
NAME = "1000110000.pcie"
UP = f"[    2.101038] brcm-pcie {NAME}: link up, 2.5 GT/s PCIe x1 (!SSC)\n"
DOWN = f"[    2.317000] brcm-pcie {NAME}: link down\n"
OTHER = "[    2.445301] brcm-pcie 1000120000.pcie: link up, 5.0 GT/s PCIe x4 (!SSC)\n"
AGAIN = f"[   20.701220] brcm-pcie {NAME}: link up, 5.0 GT/s PCIe x1 (!SSC)\n"


class Kernel:
    """/sys/bus/platform as the Pi 5 has it (the RP1's bridge bound), and the driver's answer to a bind."""

    def __init__(self, root, log, bound=False, answers=True, error=None, rc=0, beaten=False, after=""):
        self.root, self.log, self.answers, self.error, self.binds = root, log, answers, error, []
        self.rc, self.beaten, self.after = rc, beaten, after
        self.driver = root / "drivers" / "brcm-pcie"
        self.driver.mkdir(parents=True)
        for name, has_driver in (("1000120000.pcie", True), (NAME, bound)):
            (root / "devices" / name).mkdir(parents=True)
            if has_driver:
                (root / "devices" / name / "driver").symlink_to(self.driver)
        (root / "devices" / "1f00100000.ethernet").mkdir()

    def run(self, argv, timeout, **kw):
        assert argv == ["dmesg"]
        if isinstance(self.log, Problem):
            raise self.log
        return self.rc, self.log

    def bind(self, path, name):
        assert path == self.driver / "bind"
        self.binds.append(name)
        if self.beaten:
            (self.root / "devices" / name / "driver").symlink_to(self.driver)
        if self.error:
            raise self.error
        # the driver's probe logs its link line before the write returns
        self.log = self.after if isinstance(self.after, Problem) else self.log + self.after
        if self.answers:
            (self.root / "devices" / name / "driver").symlink_to(self.driver)

    def recover(self, model=PI5):
        return bridge.recover(model, run=self.run, root=self.root, bind=self.bind)


def test_a_bridge_dropped_after_its_link_came_up_is_bound_again_and_it_is_said(tmp_path):
    kernel = Kernel(tmp_path, UP + OTHER)
    said = kernel.recover()
    assert kernel.binds == [NAME]
    assert len(said) == 1 and NAME in said[0] and "bound it again" in said[0] and "#328" in said[0]


def test_a_bridge_with_its_driver_is_left_alone(tmp_path):
    kernel = Kernel(tmp_path, UP + OTHER, bound=True)
    assert kernel.recover() == [] and kernel.binds == []


def test_an_empty_slot_is_left_alone(tmp_path):
    """The link never came up: no card is there, and nothing is said about one."""
    kernel = Kernel(tmp_path, DOWN + OTHER)
    assert kernel.recover() == [] and kernel.binds == []


def test_the_last_link_line_counts(tmp_path):
    """After a re-bind that found nothing the log has both; the card has gone since it was up."""
    kernel = Kernel(tmp_path, UP + DOWN)
    assert kernel.recover() == [] and kernel.binds == []


def test_with_the_boot_log_gone_nothing_is_bound_and_it_is_said(tmp_path):
    """The log is a ring: on a Pi up for days the boot's lines can be gone."""
    kernel = Kernel(tmp_path, OTHER)
    said = kernel.recover()
    assert kernel.binds == []
    assert len(said) == 1 and "the kernel log no longer says why" in said[0] and "left alone" in said[0]


@pytest.mark.parametrize(
    ("log", "rc", "why"),
    [
        (Problem("error", "dmesg is not installed"), 0, "dmesg is not installed"),
        ("dmesg: read kernel buffer failed: Operation not permitted\n", 1, "Operation not permitted"),
        (UP, 1, "dmesg exited 1"),
    ],
)
def test_with_no_readable_log_nothing_is_bound_and_it_is_said(tmp_path, log, rc, why):
    kernel = Kernel(tmp_path, log, rc=rc)
    said = kernel.recover()
    assert kernel.binds == [] and len(said) == 1 and why in said[0] and "left alone" in said[0]


def test_a_log_that_is_not_utf_8_is_read_all_the_same(tmp_path):
    """Through the real run(): one bad byte in the kernel log must not crash the check."""
    (tmp_path / "log").write_bytes(b"\xff\xfe some driver\n" + UP.encode())
    log = bridge.kernel_log(lambda argv, timeout, **kw: core.run(["cat", tmp_path / "log"], timeout, **kw))
    assert UP in log


def test_a_bridge_something_else_bound_first_is_not_called_a_failure(tmp_path):
    kernel = Kernel(tmp_path, UP, error=OSError(16, "Device or resource busy"), beaten=True)
    said = kernel.recover()
    assert "something else bound it" in said[0] and "failed" not in said[0]


def test_two_dropped_bridges_are_judged_each_by_its_own_link(tmp_path):
    kernel = Kernel(tmp_path, UP + "[ 2.3] brcm-pcie 1000100000.pcie: link down\n")
    (tmp_path / "devices" / "1000100000.pcie").mkdir()
    assert len(kernel.recover()) == 1 and kernel.binds == [NAME]


def test_a_card_that_still_does_not_answer_is_said_and_tried_once(tmp_path):
    kernel = Kernel(tmp_path, UP, answers=False)
    said = kernel.recover()
    assert kernel.binds == [NAME] and "still has no driver" in said[0]


@pytest.mark.parametrize(
    ("answers", "after", "said"),
    [
        (True, AGAIN, 'the kernel\'s probe after it said "link up, 5.0 GT/s PCIe x1 (!SSC)"'),
        # a link that trained while the card still did not answer: the FPGA was up (#328 again)
        (False, UP.replace("2.101038", "20.648704"), 'said "link up, 2.5 GT/s PCIe x1 (!SSC)"'),
        # no link at all: the card was not presenting PCIe (not configured, or its design not running)
        (False, DOWN, 'the kernel\'s probe after it said "link down"'),
        (True, OTHER, "the kernel logged no link line for it after the bind"),
        (True, "", "the kernel logged no link line for it after the bind"),
        (True, Problem("error", "dmesg is gone"), "the kernel log after it cannot be read (dmesg is gone)"),
    ],
)
def test_the_report_quotes_what_the_probe_after_the_bind_said_about_the_link(tmp_path, answers, after, said):
    """On 18 December 2026 a bind did not bring acorn-linden's card back, and no record told a card that was not
    configured from one that did not answer: the probe's line after the bind tells them apart."""
    kernel = Kernel(tmp_path, UP + OTHER, answers=answers, after=after)
    out = kernel.recover()
    assert kernel.binds == [NAME] and len(out) == 1 and said in out[0] and out[0].endswith("(#328)")


def test_only_lines_logged_after_the_bind_are_quoted(tmp_path):
    """The boot's own "link up" is in the log before the bind; it is not the probe's answer."""
    kernel = Kernel(tmp_path, UP + UP + OTHER, after="")
    assert "no link line" in kernel.recover()[0]


def test_a_bind_the_kernel_refuses_is_said(tmp_path):
    kernel = Kernel(tmp_path, UP, error=OSError(19, "No such device"))
    said = kernel.recover()
    assert kernel.binds == [NAME] and "No such device" in said[0]


@pytest.mark.parametrize("model", ["Raspberry Pi Compute Module 5 Rev 1.0", "Raspberry Pi 3 Model B Plus Rev 1.3", ""])
def test_only_a_raspberry_pi_5_is_touched(tmp_path, model):
    """Not a Compute Module: on a Compute Blade a re-probe ended in two hours of restarts (#213)."""
    kernel = Kernel(tmp_path, UP)
    assert kernel.recover(model) == [] and kernel.binds == []


# -- in the check --------------------------------------------------------------------------------------------

SAID = "the kernel had dropped the bridge"
CARD = {"bdf": "0001:01:00.0", "vendor": 0x10EE, "device": 0x7021, "subsystem_vendor": 0x1E24,
        "subsystem_device": 0x021F}  # fmt: skip


@pytest.fixture
def check(tmp_path, monkeypatch):
    """A run whose card is on PCI only once recover() was called, as on the Pi."""
    calls = []
    pci = {"there": True}
    monkeypatch.setattr(bridge, "recover", lambda model: calls.append(model) or [SAID])
    monkeypatch.setattr(runner, "pci_devices", lambda: [dict(CARD)] if calls and pci["there"] else [])
    monkeypatch.setattr(runner, "usb_devices", list)
    monkeypatch.setattr(type(ACORN), "check", lambda *a: {"board": "acorn", "variant": "cle-215+", "result": "pass"})
    monkeypatch.setattr(runner, "plan", lambda *a: None)
    monkeypatch.setattr(type(ACORN), "lock", str(tmp_path / "lock"))
    events = []
    options = {"state": tmp_path / "state.json", "event": lambda stage, d: events.append((stage, d))}

    def go(boards=None, mode="auto"):
        return runner.verify(options, {"acorn": ACORN} if boards is None else boards, mode=(mode, "test"))

    go.calls, go.pci, go.events = calls, pci, events
    return go


@pytest.mark.parametrize("mode", ["auto", "acorn"])
def test_the_card_is_looked_for_after_the_bridge_is_back_and_the_report_says_so(check, mode):
    report = check(mode=mode)
    assert report["result"] == "pass" and report["recovery"] == [SAID]
    assert report["boards"][0]["warnings"] == [SAID]
    details = runner.details(report)
    assert details["board0_warnings"] == SAID and "recovery0" not in details
    assert runner.summary(report).count(SAID) == 1


def test_a_card_that_stays_away_is_missing_and_the_reason_says_what_was_tried(check):
    check.pci["there"] = False
    report = check()
    assert report["result"] == "missing" and report["reason"].endswith("; " + SAID)
    assert ("fpga-no-board", {"reason": report["reason"]}) in check.events


def test_a_host_set_up_for_another_board_is_left_alone(check):
    class Other(type(ACORN)):
        name = slug = "other"
        recover = type(ACORN).__mro__[1].recover

    report = check({"acorn": ACORN, "other": Other()}, mode="other")
    assert check.calls == [] and "recovery" not in report


class Fake(type(ACORN)):
    """Another kind of board, found whatever is on PCI, with nothing of its own to recover."""

    name = slug = "fake"
    title = "Fake"

    def recover(self):
        return []

    def spot(self, host, usb, pci):
        return [{"usb": "1-1", "variant": "v"}]

    def check(self, host, found, options):
        return {"board": "fake", "variant": "v", "result": "pass"}


def test_with_another_board_found_and_no_acorn_the_fleet_is_still_told(check):
    check.pci["there"] = False
    report = check({"acorn": ACORN, "fake": Fake()})
    assert report["result"] == "pass" and [b["board"] for b in report["boards"]] == ["fake"]
    assert runner.details(report)["recovery0"] == SAID
    assert runner.summary(report).count(SAID) == 1


def test_a_crash_while_recovering_is_said_and_stops_no_board(check, monkeypatch):
    def broken(model):
        raise RuntimeError("a bug")

    monkeypatch.setattr(bridge, "recover", broken)
    report = check({"acorn": ACORN, "fake": Fake()})
    assert report["result"] == "pass"
    assert "crashed: RuntimeError: a bug" in runner.details(report)["recovery0"]


def test_the_acorn_asks_for_the_pi_it_runs_on(monkeypatch):
    asked = []
    monkeypatch.setattr("fpgas_online_verify.boards.acorn.pi_model", lambda: PI5)
    monkeypatch.setattr(bridge, "recover", lambda model: asked.append(model) or [])
    assert ACORN.recover() == [] and asked == [PI5]


def test_a_search_that_errors_still_tells_the_fleet_what_was_done(check, monkeypatch):
    def find(*args):
        raise core.Problem("error", "lspci is broken")

    monkeypatch.setattr(runner, "find", find)
    report = check()
    assert report["result"] == "error" and runner.details(report)["recovery0"] == SAID
    assert runner.summary(report).count(SAID) == 1


def test_a_check_that_crashes_after_the_bind_still_says_it(check, monkeypatch, tmp_path):
    def find(*args):
        raise RuntimeError("a bug")

    monkeypatch.setattr(runner, "find", find)
    (tmp_path / "mode").mkdir()
    (tmp_path / "mode" / "auto.ini").write_text("[verify]\nfpga-board = auto\n")
    out = tmp_path / "verify.json"
    options = {"mode_dir": tmp_path / "mode", "admin_dir": tmp_path / "admin", "state": tmp_path / "state.json",
               "no_publish": True, "report": str(out)}  # fmt: skip
    assert runner.run(options) == 1
    assert json.loads(out.read_text())["recovery"] == [SAID]


@pytest.mark.parametrize(
    ("log", "after"),
    [
        (UP, ""),
        (OTHER, ""),
        (Problem("fail", "dmesg did not finish within 10 s: " + "x" * 500), ""),
        ("x" * 5000, ""),
        (UP, UP.replace("(!SSC)", "x" * 500)),
        (UP, Problem("fail", "dmesg did not finish within 10 s: " + "x" * 500)),
    ],
)
def test_each_sentence_fits_an_event_value(tmp_path, log, after):
    """The site keeps 300 characters of a value (checks.py)."""
    kernel = Kernel(tmp_path, log, rc=1 if log == "x" * 5000 else 0, answers=False, after=after)
    said = kernel.recover()
    assert said and all(len(s) <= 300 for s in said)
