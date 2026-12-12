"""What a check that is stopped (SIGTERM: `systemctl stop`, a shutdown, the unit's time limit) does with the programs
it runs, the pins and the services. With real child processes: systemd signals the check and its children at once."""

import argparse
import contextlib
import json
import math
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time

import pytest
from fpgas_online_verify import core, debug, pi_identity, runner, testbench
from fpgas_online_verify.boards import fomu, netv2
from fpgas_online_verify.boards.acorn import bist

# A host test script that puts back what it changed when it is stopped, as tt_pmod_wiring.py does.
PUTS_BACK = """
import pathlib, signal, sys, time
def stop(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(0.4)
    pathlib.Path(sys.argv[1], "restored").touch()
    sys.exit(2)
signal.signal(signal.SIGTERM, stop)
pathlib.Path(sys.argv[1], "up").touch()
time.sleep(30)
"""
DEAF = """
import pathlib, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
pathlib.Path(sys.argv[1], "pid").write_text(str(__import__("os").getpid()))
pathlib.Path(sys.argv[1], "up").touch()
time.sleep(30)
"""


@contextlib.contextmanager
def _stops():
    """What is in it is stopped, and by nothing else: an error in a stopped check ends in Terminated too."""
    with pytest.raises(core.Terminated) as stopped, core.sigterm_exits():
        yield
    assert stopped.value.__cause__ is None


def _stop_when_up(tmp_path):
    def wait():
        while not (tmp_path / "up").exists():
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=wait, daemon=True).start()


def test_a_stopped_check_lets_its_host_script_put_back_what_it_changed(tmp_path):
    _stop_when_up(tmp_path)
    with _stops():
        core.run([sys.executable, "-c", PUTS_BACK, tmp_path], 20)
    assert (tmp_path / "restored").exists()


@pytest.mark.parametrize("call", [core.run, pi_identity.run_apart])
def test_a_program_that_ignores_the_stop_is_killed_and_has_ended_before_the_putting_back(tmp_path, monkeypatch, call):
    """OpenOCD ignores SIGTERM during a load: it must not drive the pins again after they are put back."""
    monkeypatch.setattr(core, "SCRIPT_GRACE", 0.2)
    _stop_when_up(tmp_path)
    with _stops():
        call([sys.executable, "-c", DEAF, str(tmp_path)], 20)
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)


def test_a_host_script_is_given_longer_to_stop_than_a_tool():
    assert core.stop_grace([sys.executable, "tt_pmod_wiring.py"]) == core.SCRIPT_GRACE
    assert core.stop_grace(["openocd", "-c", "init"]) == core.TOOL_GRACE < core.SCRIPT_GRACE


def test_the_fomus_loader_under_timeout_has_ended_before_a_stopped_check_goes_on(tmp_path):
    """A `timeout` that is killed leaves its program running: it needs its own --kill-after first."""
    load = fomu.BOARD.program_argv("x.bin", {}, fomu.HEADER_LOAD)
    kill_after = int(next(a for a in load if a.startswith("--kill-after=")).split("=")[1])
    assert core.stop_grace(load) > kill_after
    _stop_when_up(tmp_path)
    with _stops():
        core.run(["timeout", "--foreground", "--kill-after=0.3", "20", sys.executable, "-c", DEAF, tmp_path], 20)
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)


def test_a_debug_command_that_only_looks_puts_back_what_it_changed_too(monkeypatch):
    """detect scans the NeTV2 over JTAG."""
    put_back = []

    def detect(board, host, args):
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        finally:
            put_back.append(True)

    monkeypatch.setattr(debug, "commands", lambda board: {"detect": (detect,)})
    with pytest.raises(core.Terminated):
        debug.run(netv2.BOARD, argparse.Namespace(command="detect"))
    assert put_back == [True]


def test_the_longest_teardown_of_a_script_and_the_units_stop_limit_fit():
    root = pathlib.Path(__file__).parents[1]
    wiring = (root / "designs/_host/tt_pmod_wiring.py").read_text()
    teardown = sum(math.prod(map(int, part.split("*"))) for part in re.search(
        r"^TEARDOWN_SECONDS = ([\d +*]+)$", wiring, re.M)[1].split("+"))  # fmt: skip
    fallback = int(re.search(r"^FALLBACK_SECONDS = (\d+)$", wiring, re.M)[1])
    unit = (root / "packaging/debs/fpgas-verify.service").read_text()
    assert teardown + fallback < core.SCRIPT_GRACE
    assert int(re.search(r"^TimeoutStopSec=(\d+)$", unit, re.M)[1]) > core.SCRIPT_GRACE + 120


def test_a_first_stop_during_the_putting_back_waits_until_it_is_done():
    """The pins are already being put back, after a check that ended by itself, when the stop arrives."""
    put_back = []

    def run(argv, timeout):
        put_back.append(argv[2])
        if len(put_back) == 1:
            os.kill(os.getpid(), signal.SIGTERM)
        return 0, ""

    with pytest.raises(core.Terminated) as stopped, core.sigterm_exits():
        core.restore_pins(run, {4: ("ip", "--", "lo"), 17: ("ip", "--", "lo"), 27: ("ip", "--", "lo")})
    assert put_back == ["4", "17", "27"] and stopped.value.code == 143


def test_a_pinctrl_that_the_stop_killed_is_run_again():
    """systemd signals every process of the unit, so also the pinctrl that was just putting a pin back."""
    codes = [-signal.SIGTERM, 0]
    assert core.restore_pins(lambda argv, timeout: (codes.pop(0), ""), {4: ("ip", "--", "lo")}) == [] and not codes


class _Bridged(testbench.TestBoard):
    services = ("fpgas-tt",)


@pytest.mark.parametrize("later", [None, []])
def test_a_service_that_was_being_stopped_when_the_stop_came_is_started_again(later):
    calls = []

    def run(argv, timeout):
        calls.append(argv[1])
        if argv[1] == "stop":
            os.kill(os.getpid(), signal.SIGTERM)
        return 0, ""

    with _stops(), _Bridged().services_stopped(run, later):
        raise AssertionError("the check went on")
    assert later == ["fpgas-tt"] if later is not None else calls == ["is-active", "stop", "start"]


def test_the_report_of_a_stopped_check_names_the_test_it_was_running(tmp_path, monkeypatch):
    def verify(options, *_a, **_k):
        options["event"]("fpga-test-started", {"board": "netv2", "test": "ddr"})
        os.kill(os.getpid(), signal.SIGTERM)
        core.stop_if_asked()

    monkeypatch.setattr(runner, "verify", verify)
    out = tmp_path / "r.json"
    assert runner.run({"no_publish": True, "report": str(out)}) == 143
    assert "the check was stopped (SIGTERM) before it finished, in the netv2's ddr test" in out.read_text()


def test_a_stop_while_the_result_is_sent_does_not_lose_it(tmp_path, monkeypatch):
    """Without the result the site would show the board as being verified until the next boot."""
    sent, out = [], tmp_path / "r.json"

    def publish(stage, details, *_a, **_k):
        if stage == "fpga-verified":
            os.kill(os.getpid(), signal.SIGTERM)
        sent.append(stage)
        return True

    monkeypatch.setattr(runner, "publish", publish)
    monkeypatch.setattr(runner.config, "publish", lambda *_a: (True, "fleet.ini"))
    monkeypatch.setattr(runner, "verify", lambda options: {"result": "pass", "checked_at": "now", "boards": []})
    assert runner.run({"report": str(out)}) == 143
    assert sent == ["fpga-verifying", "fpga-verified"] and out.exists()


def test_a_fleet_event_whose_sender_the_stop_killed_is_sent_again(monkeypatch):
    codes = [-signal.SIGTERM, 0]
    monkeypatch.setattr(core.subprocess, "run", lambda argv, **_k: subprocess.CompletedProcess(argv, codes.pop(0)))
    assert core.publish("fpga-verified", {}) is True and not codes


def _stopped_in(monkeypatch, tmp_path, body):
    """The report's reason when a check that runs body() is stopped."""
    monkeypatch.setattr(runner, "verify", lambda options: body())
    assert runner.run({"no_publish": True, "report": str(tmp_path / "r.json")}) == 143
    return json.loads((tmp_path / "r.json").read_text())["reason"]


def test_a_pin_that_could_not_be_put_back_is_in_the_report_of_a_stopped_check(monkeypatch, tmp_path):
    def run(argv, timeout):
        if argv[0] == "openocd":
            os.kill(os.getpid(), signal.SIGTERM)
        if argv[:3] == ["pinctrl", "set", "27"]:
            return 1, "no such pin"
        return 0, "".join(f"{pin}: ip    -- | lo // GPIO{pin} = input\n" for pin in netv2.JTAG_GPIOS)

    said = _stopped_in(monkeypatch, tmp_path, lambda: netv2.BOARD.over_jtag(run, ["openocd"], 60, load=True))
    assert said == f"{runner.STOPPED}; could not put GPIO27 back to ip: no such pin"


def _header(driven):
    """pinctrl get, with one of the Fomu's header lines an output."""
    return lambda argv, timeout: (0, "".join(
        f"{g}: {'op dh pn' if g == driven else 'ip    --'} | hi // GPIO{g} = x\n"
        for g in map(int, argv[2].split(","))))  # fmt: skip


def test_a_stopped_load_over_the_fomus_header_says_which_line_it_left_driven(monkeypatch, tmp_path):
    def load(self, test, variant, host, images, manifest, runner=None):
        os.kill(os.getpid(), signal.SIGTERM)
        core.stop_if_asked()

    monkeypatch.setattr(testbench.TestBoard, "run_test", load)
    said = _stopped_in(
        monkeypatch, tmp_path, lambda: fomu.BOARD.run_test(fomu.HEADER_LOAD, "evt", {}, None, None, _header(11))
    )
    assert said.startswith(runner.STOPPED) and "GPIO11 was left op" in said


def test_a_stopped_reading_of_the_fomus_header_says_which_line_it_left_driven(monkeypatch, tmp_path):
    def run(argv, timeout):
        if argv[0] == sys.executable:
            os.kill(os.getpid(), signal.SIGTERM)
            core.stop_if_asked()
        return _header(27)(argv, timeout)

    said = _stopped_in(monkeypatch, tmp_path, lambda: fomu.read_header({"model": "Raspberry Pi 3 Model B Plus"}, run))
    assert "GPIO27 was left op" in said


NOT_TEXT = """
import os, pathlib, signal, sys, time
def stop(*_):
    os.write(1, bytes([0xff, 0xfe]))
    sys.exit(2)
signal.signal(signal.SIGTERM, stop)
os.write(1, bytes([0xff, 0xfe]))
pathlib.Path(sys.argv[1], "up").touch()
time.sleep(30)
"""


@pytest.mark.parametrize("call", [core.run, pi_identity.run_apart])
def test_a_program_that_prints_what_is_not_text_does_not_lose_the_stop(tmp_path, call):
    _stop_when_up(tmp_path)
    with _stops():
        try:
            call([sys.executable, "-c", NOT_TEXT, str(tmp_path)], 20)
        except Exception as e:  # what the check does with a crash in one test
            raise AssertionError("the stop became a crash") from e


def test_a_stop_hidden_by_a_failing_clean_up_still_stops_the_check(monkeypatch, tmp_path):
    """One test's clean-up fails after the stop; that is reported as a crash of that test, and the next one starts."""
    ran = []

    def verify(options):
        for test in ("ddr", "flash"):
            options["event"]("fpga-test-started", {"board": "netv2", "test": test})
            ran.append(test)
            try:
                try:
                    os.kill(os.getpid(), signal.SIGTERM)
                    core.stop_if_asked()
                finally:
                    raise OSError("the clean-up failed")
            except Exception:
                pass
        return {"result": "pass", "checked_at": "now", "boards": []}

    monkeypatch.setattr(runner, "verify", verify)
    assert runner.run({"no_publish": True, "report": str(tmp_path / "r.json")}) == 143
    report = json.loads((tmp_path / "r.json").read_text())
    assert ran == ["ddr"] and report["result"] == "error" and runner.STOPPED in report["reason"]


def test_a_second_stop_in_a_nested_scope_does_not_cut_the_outer_putting_back_short():
    """fpgas-acorn-debug identify: the debug command's scope, and identify's inside it."""
    put_back = []
    with _stops():
        try:
            with core.sigterm_exits():
                os.kill(os.getpid(), signal.SIGTERM)
                core.stop_if_asked()
        finally:
            os.kill(os.getpid(), signal.SIGTERM)
            core.run(["true"], 5)
            put_back.append(True)
    assert put_back == [True]


def test_a_stop_is_over_when_its_scope_is(tmp_path):
    with _stops():
        os.kill(os.getpid(), signal.SIGTERM)
        core.stop_if_asked()
    core.stop_if_asked(again=True)
    assert core.run(["true"], 5) == (0, "") and not core.stop_asked()


def test_a_check_that_waits_for_another_user_of_the_board_can_be_stopped(tmp_path):
    lock = tmp_path / "lock"
    with core.hold_lock(lock, "board"):
        threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)).start()
        with _stops(), core.hold_lock(lock, "board"):
            raise AssertionError("two users at once")


def test_a_load_by_hand_is_ended_and_its_output_kept(tmp_path, capsys):
    _stop_when_up(tmp_path)
    said = []
    script = "print('loading', flush=True)\n" + PUTS_BACK
    with _stops():
        debug._live_load([sys.executable, "-c", script, str(tmp_path)], said)
    assert (tmp_path / "restored").exists() and "".join(said) == "loading\n" == capsys.readouterr().out


def test_wherever_the_stop_lands_no_program_is_left_and_the_pin_is_put_back(monkeypatch):
    """At many moments around a program's start and end: the gaps between two lines of Python included."""
    monkeypatch.setattr(core, "TOOL_GRACE", 0.5)
    for i in range(150):
        started, driven = [], []
        popen = subprocess.Popen

        class Kept(popen):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                started.append(self)  # noqa: B023

        monkeypatch.setattr(core.subprocess, "Popen", Kept)
        stop = threading.Timer(i * 0.00005, os.kill, (os.getpid(), signal.SIGTERM))
        try:
            with core.sigterm_exits():
                stop.start()
                driven.append(4)
                try:
                    core.run(["sleep", "0.004"], 5)
                finally:
                    with core.uninterrupted():
                        driven.clear()
                        stop.join()
        except core.Terminated:
            pass
        else:
            raise AssertionError(f"the stop was lost at {i}")
        assert not driven and all(p.poll() is not None for p in started), i
        monkeypatch.setattr(core.subprocess, "Popen", popen)


@pytest.mark.parametrize("wait", ["console", "dram"])
def test_a_wait_for_the_acorns_design_can_be_stopped(wait):
    """No program runs then: the Pi polls registers over PCIe, for up to a minute."""
    polled = []

    class Regs(dict):
        def __missing__(self, name):  # the console stays empty, the memory test never finishes
            return name == "uart_xover_rxempty"

    def sleep(_seconds):
        polled.append(True)
        os.kill(os.getpid(), signal.SIGTERM)
        assert len(polled) < 3, "it went on waiting"

    with _stops():
        if wait == "console":
            bist.console(Regs(), sleep=sleep)
        else:
            bist._run(Regs(), "dram_generator", 0, 4, 0, 30, sleep, time.monotonic)
    assert len(polled) == 1


@pytest.mark.parametrize("call", [core.run, pi_identity.run_apart])
def test_a_program_killed_by_the_same_stop_is_not_taken_for_one_that_failed(call):
    """systemd signals every process of the unit: a `systemctl stop fpgas-tt` killed so is not "would not stop", after
    which the service would be left down."""
    with _stops():
        call(["sh", "-c", "kill -TERM $PPID; kill -TERM $$"], 5)
        raise AssertionError("the check went on")


def test_a_caller_may_say_itself_what_becomes_of_bytes_that_are_not_text():
    assert core.run(["printf", r"\377"], 5) == (0, "\ufffd")
    assert core.run(["printf", r"\377"], 5, errors="replace") == (0, "\ufffd")
    assert core.run(["printf", r"\377"], 5, errors="backslashreplace") == (0, r"\xff")
