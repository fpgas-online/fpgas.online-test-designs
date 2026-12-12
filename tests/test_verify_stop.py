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
import types

import pytest
from fpgas_online_verify import core, debug, pi_identity, runner, testbench
from fpgas_online_verify.boards import fomu, netv2
from fpgas_online_verify.boards.acorn import BOARD as ACORN
from fpgas_online_verify.boards.acorn import bist, check, spi_flash, suite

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


def _host_script(tmp_path, monkeypatch, path, changes, *args):
    """The argv of a real host script, run as the check runs it but for `changes` made before its last lines start it
    (what a Pi has and this machine does not), and a pinctrl that notes what it is told: GPIO15 is the UART's receive
    pin."""
    pinctrl = tmp_path / "pinctrl"
    pinctrl.write_text(f"""#!{sys.executable}
import pathlib, sys
with open(pathlib.Path(__file__).with_name("told"), "a") as f:
    print(*sys.argv[1:], file=f)
if sys.argv[1] == "get":
    print("15: a0    pu | hi // GPIO15 = RXD0")
elif pathlib.Path(__file__).with_name("broken").exists():
    sys.exit("no such pin")
""")
    pinctrl.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    driver = tmp_path / "script.py"
    driver.write_text(f"""
import pathlib, sys, time, types
sys.modules["gpiod"] = types.ModuleType("gpiod")  # only a Pi has it
__file__ = {str(pathlib.Path(__file__).parents[1] / path)!r}
body, start = pathlib.Path(__file__).read_text().split('if __name__ == "__main__":')
exec(compile(body, __file__, "exec"))
script = sys.modules["__main__"]
here = pathlib.Path({str(tmp_path)!r})
def wait():
    (here / "up").touch()
    time.sleep(30)
{changes}
exec('if __name__ == "__main__":' + start)
""")
    return [sys.executable, str(driver), *args]


PIN_ID = """
script.detect_gpio_chip = lambda: "/dev/gpiochip0"
script.scan_gpios = lambda *a: wait()
"""


def test_a_stopped_wiring_scan_gives_the_uart_its_pin_back(tmp_path, monkeypatch):
    argv = _host_script(tmp_path, monkeypatch, "designs/pmod-pin-id/host/identify_pmod_pins.py", PIN_ID,
                        "--gpios", "15", "--no-unload")  # fmt: skip
    _stop_when_up(tmp_path)
    with _stops():
        core.run(argv, 20)
    assert (tmp_path / "told").read_text().splitlines() == ["get 15", "set 15 a0"]


def test_a_stopped_wiring_scan_that_cannot_give_the_pin_back_is_in_the_report(tmp_path, monkeypatch):
    (tmp_path / "broken").touch()
    argv = _host_script(tmp_path, monkeypatch, "designs/pmod-pin-id/host/identify_pmod_pins.py", PIN_ID,
                        "--gpios", "15", "--no-unload")  # fmt: skip
    _stop_when_up(tmp_path)
    said = _stopped_in(monkeypatch, tmp_path, lambda: core.run(argv, 20))
    assert said == f"{core.STOPPED}; not put back: GPIO15 could not be set to a0: no such pin"


LOOPBACK = """
def note(*what):
    with open(here / "lines", "a") as f:
        print(*what, file=f)
script.PmodHatGpio = lambda drive, read: types.SimpleNamespace(
    open=lambda: None, write=lambda value: wait(), close=lambda: note("closed"))
"""


def test_a_stopped_loopback_test_lets_go_of_the_pins_it_drives(tmp_path, monkeypatch):
    argv = _host_script(tmp_path, monkeypatch, "designs/pmod-loopback/host/test_pmod_loopback.py", LOOPBACK)
    _stop_when_up(tmp_path)
    with _stops():
        core.run(argv, 20)
    assert (tmp_path / "lines").read_text() == "closed\n"


@pytest.mark.parametrize(("path", "changes", "args"), [
    ("designs/pmod-pin-id/host/identify_pmod_pins.py", PIN_ID, ["--gpios", "15", "--no-unload"]),
    ("designs/pmod-loopback/host/test_pmod_loopback.py", LOOPBACK, []),
])  # fmt: skip
def test_a_script_that_was_stopped_itself_does_not_pass(tmp_path, monkeypatch, path, changes, args):
    """The check judges the exit status, and was not stopped here."""
    child = subprocess.Popen(_host_script(tmp_path, monkeypatch, path, changes, *args), stdout=subprocess.DEVNULL)
    while not (tmp_path / "up").exists():
        time.sleep(0.01)
    child.terminate()
    assert child.wait(10) in (1, 2)


def test_a_second_stop_does_not_cut_the_putting_back_short(tmp_path, monkeypatch):
    """systemd signals the script, and so does the check it runs in."""
    slow = LOOPBACK.replace('close=lambda: note("closed")', 'close=lambda: (note("closing"), time.sleep(0.5), '
                                                            'note("closed"))')  # fmt: skip
    argv = _host_script(tmp_path, monkeypatch, "designs/pmod-loopback/host/test_pmod_loopback.py", slow)
    child = subprocess.Popen(argv, stdout=subprocess.DEVNULL)
    for seen in ("up", "lines"):
        while not (tmp_path / seen).exists():
            time.sleep(0.01)
        child.terminate()
    assert child.wait(10) == 1 and (tmp_path / "lines").read_text() == "closing\nclosed\n"


def test_a_first_stop_during_the_putting_back_does_not_cut_it_short(monkeypatch):
    """The test had ended by itself, and its pins are just being put back."""
    monkeypatch.syspath_prepend(str(pathlib.Path(__file__).parents[1] / "designs" / "_host"))
    from put_back import then_put_back

    put_back = []

    def pins():
        for pin in (4, 17, 27):
            put_back.append(pin)
            os.kill(os.getpid(), signal.SIGTERM)

    before = signal.getsignal(signal.SIGTERM)
    assert then_put_back(lambda: "tested", pins) == "tested"
    assert put_back == [4, 17, 27] and signal.getsignal(signal.SIGTERM) == before


def test_a_loopback_test_whose_pins_stay_driven_says_so(tmp_path, monkeypatch):
    stuck = LOOPBACK.replace('lambda: note("closed")', "lambda: (_ for _ in ()).throw(OSError('line busy'))")
    argv = _host_script(tmp_path, monkeypatch, "designs/pmod-loopback/host/test_pmod_loopback.py", stuck)
    _stop_when_up(tmp_path)
    said = _stopped_in(monkeypatch, tmp_path, lambda: core.run(argv, 20))
    assert said == f"{core.STOPPED}; not put back: the pins the test drives: line busy"


# libgpiod 1.6, as far as the script uses it. The stop comes while the flash is being read.
FOMU_HEADER = """
driven = {}
def note(*what):
    with open(here / "lines", "a") as f:
        print(*what, file=f)
class Line:
    def __init__(self, gpio):
        self.gpio = gpio
    def request(self, **kw):
        pass
    def release(self):
        note("released", self.gpio, *sorted(driven))
    def set_direction_output(self, level):
        driven[self.gpio] = level
    def set_direction_input(self):
        driven.pop(self.gpio, None)
        note("input", self.gpio)
    def set_value(self, level):
        if self.gpio == script.CLK:
            wait()
    def get_value(self):
        return 0 if driven.get(script.CRESET) == 0 else 1
script.gpiod = types.SimpleNamespace(LINE_REQ_DIR_IN=0, Chip=lambda path: types.SimpleNamespace(
    get_line=Line, close=lambda: None))
script.header_chip = lambda: "/dev/gpiochip0"
"""


def test_a_stopped_reading_of_the_fomus_header_lets_go_of_every_line_the_reset_last(tmp_path, monkeypatch):
    argv = _host_script(tmp_path, monkeypatch, "designs/_host/fomu_header_id.py", FOMU_HEADER)
    _stop_when_up(tmp_path)
    with _stops():
        core.run(argv, 20)
    said = [line.split() for line in (tmp_path / "lines").read_text().splitlines()]
    inputs = [int(gpio) for what, gpio, *_ in said if what == "input"]
    assert set(inputs) == {8, 10, 11, 24, 25, 27} and inputs[-1] == 27
    assert [rest for what, _, *rest in said if what == "released"] == [[]] * 8  # nothing driven any more


SAYS_WHAT_IT_LEFT = PUTS_BACK.replace(
    "    sys.exit(2)",
    """    print("Not put back: GPIO11 could not be set to ip")
    sys.exit(2)""",
)


def test_what_a_stopped_script_could_not_put_back_is_in_the_report(tmp_path, monkeypatch):
    _stop_when_up(tmp_path)
    said = _stopped_in(monkeypatch, tmp_path, lambda: core.run([sys.executable, "-c", SAYS_WHAT_IT_LEFT, tmp_path], 20))
    assert said == f"{core.STOPPED}; not put back: GPIO11 could not be set to ip"


def test_a_script_that_had_to_be_killed_is_in_the_report_of_a_stopped_check(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "SCRIPT_GRACE", 0.2)
    script = tmp_path / "deaf.py"
    script.write_text(DEAF)
    _stop_when_up(tmp_path)
    said = _stopped_in(monkeypatch, tmp_path, lambda: core.run([sys.executable, script, tmp_path], 20))
    assert said == (f"{core.STOPPED}; deaf.py had not ended after 0.2 s and was killed: "
                    "what it changed may not be put back")  # fmt: skip


def test_a_program_that_cannot_be_killed_does_not_hold_the_check(monkeypatch):
    """One stuck in the kernel stays after SIGKILL: here one whose kill does nothing."""
    monkeypatch.setattr(core, "END_REAP", 0.2)
    started = []

    class Stuck(subprocess.Popen):
        def kill(self):
            started.append(self)

    monkeypatch.setattr(core.subprocess, "Popen", Stuck)
    before = time.monotonic()
    with pytest.raises(core.Problem, match="did not finish within"):
        core.run(["sleep", "3"], 0.2)
    assert time.monotonic() - before < 2
    started[0].terminate()
    started[0].wait()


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
        os.kill(os.getpid(), signal.SIGTERM)
        core.stop_if_asked()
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
            core.stop_if_asked()  # as core.run does after the program it ran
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
            core.stop_if_asked()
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
    assert said == f"{core.STOPPED}; Problem: after openocd: could not put GPIO27 back to ip: no such pin"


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
    assert said.startswith(core.STOPPED) and "GPIO11 was left op" in said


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
    assert ran == ["ddr"] and report["result"] == "error" and core.STOPPED in report["reason"]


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


def test_an_error_in_a_stopped_scope_shows_as_the_cause():
    """What _stops() relies on."""
    with pytest.raises(core.Terminated) as stopped, core.sigterm_exits():
        os.kill(os.getpid(), signal.SIGTERM)
        raise OSError("another thing")
    assert isinstance(stopped.value.__cause__, OSError)


def test_every_service_is_started_again_when_the_stop_comes_during_the_first_start():
    started = []

    def run(argv, timeout):
        started.append(argv[-1])
        os.kill(os.getpid(), signal.SIGTERM)
        core.stop_if_asked()
        return 0, ""

    with _stops():
        testbench.start_services(["fpgas-tt", "another"], run)
    assert started == ["fpgas-tt", "another"]


class _NeverDone:
    """BAR0 of a card whose SPI master never says it is done."""

    def __init__(self):
        self.reads = 0

    def write(self, addr, value):
        pass

    def read(self, addr):
        self.reads += 1
        return 0


class _DoneAtTheSecondLook(_NeverDone):
    looks = 0

    def read(self, addr):
        if addr == spi_flash.SPI_STATUS:
            self.looks += 1
            return int(self.looks > 1)
        return 0


def test_a_flash_read_that_never_ends_can_be_stopped():
    bus = _NeverDone()
    threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGTERM)).start()
    with _stops():
        spi_flash.Flash(bus).transaction(b"\x9f", 3)


def test_a_flash_read_that_never_ends_is_an_error(monkeypatch):
    monkeypatch.setattr(spi_flash, "SHIFT_TIMEOUT", 0.05)
    with pytest.raises(spi_flash.FlashError, match="SPI master"):
        spi_flash.Flash(_NeverDone()).transaction(b"\x9f", 3)


def test_a_transfer_that_finished_while_the_process_was_held_up_is_not_an_error(monkeypatch):
    """Ctrl-Z and fg between a look at the status and one at the clock: the flash is done, and a write goes on."""
    clock = iter([0.0, 100.0])
    monkeypatch.setattr(spi_flash, "time", types.SimpleNamespace(monotonic=lambda: next(clock)))
    flash = spi_flash.Flash(_DoneAtTheSecondLook())
    assert flash._shift(b"\x9f") == b"\x00"


@pytest.mark.parametrize("error", [BrokenPipeError, KeyboardInterrupt])
def test_a_load_by_hand_whose_output_cannot_be_shown_is_ended(monkeypatch, error):
    """`fpgas-netv2-debug program ddr | head -1`: the loader must not drive the pins while they are put back."""
    children, popen = [], subprocess.Popen

    class Kept(popen):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            children.append(self)

    def show(*_a, **_k):
        raise error

    monkeypatch.setattr(debug.subprocess, "Popen", Kept)
    monkeypatch.setattr("builtins.print", show)
    with pytest.raises(error):
        debug._live_load(["sh", "-c", "echo loading; exec sleep 20"], [])
    monkeypatch.undo()
    assert children[0].poll() is not None


def test_a_load_by_hand_is_judged_by_the_same_lines_as_the_boot_checks():
    said = []
    debug._live_load(["printf", r"Load SRAM: 100%%\rir: 1 isc_done 1 isc_ena 0 init 1 done 1\r\n"], said)
    assert testbench.DONE_RE.search("".join(said))


def test_a_test_by_hand_is_ended_too(tmp_path):
    _stop_when_up(tmp_path)
    with _stops():
        debug._live([sys.executable, "-c", PUTS_BACK, tmp_path])
    assert (tmp_path / "restored").exists()


def test_a_second_interrupt_does_not_leave_the_program_running(tmp_path):
    """Ctrl-C twice: OpenOCD takes no notice of the first for up to 5 s."""
    child = subprocess.Popen([sys.executable, "-c", DEAF, tmp_path], stdout=subprocess.PIPE, text=True)
    while not (tmp_path / "up").exists():
        time.sleep(0.01)
    threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGINT)).start()
    with pytest.raises(KeyboardInterrupt):
        core.end(child, ["openocd"])
    assert child.poll() is not None


def test_foboots_wait_can_be_stopped(monkeypatch):
    monkeypatch.setattr(fomu, "foboots", lambda: set())
    waits = []

    def sleep(_seconds):
        waits.append(True)
        os.kill(os.getpid(), signal.SIGTERM)
        assert len(waits) < 3, "it went on waiting"

    monkeypatch.setattr(fomu, "_sleep", sleep)
    with _stops():
        fomu.new_foboot(set())
    assert len(waits) == 1


def test_a_stopped_debug_command_says_what_it_could_not_put_back(monkeypatch, capsys):
    def program(board, host, args):
        os.kill(os.getpid(), signal.SIGTERM)
        core.keep_if_stopped(["could not put GPIO27 back to ip: no such pin"])
        raise core.Problem("error", "the board's lock is gone")

    monkeypatch.setattr(debug, "commands", lambda board: {"detect": (program,)})
    with pytest.raises(core.Terminated):
        debug.run(netv2.BOARD, argparse.Namespace(command="detect"))
    said = capsys.readouterr().err  # stdout may be closed: `... | head -1`
    assert "GPIO27" in said and "the board's lock is gone" in said


def test_a_result_that_was_complete_when_the_stop_came_is_kept(monkeypatch, tmp_path):
    def verify(options):
        os.kill(os.getpid(), signal.SIGTERM)  # after the last test
        return {"result": "pass", "checked_at": "now", "boards": []}

    monkeypatch.setattr(runner, "verify", verify)
    assert runner.run({"no_publish": True, "report": str(tmp_path / "r.json")}) == 143
    assert json.loads((tmp_path / "r.json").read_text())["result"] == "pass"


def test_a_stop_hidden_in_the_last_test_is_still_reported(monkeypatch, tmp_path):
    def verify(options):
        os.kill(os.getpid(), signal.SIGTERM)
        with contextlib.suppress(core.Terminated):  # something takes its place
            core.stop_if_asked()
        return {"result": "pass", "checked_at": "now", "boards": []}

    assert _stopped_in(monkeypatch, tmp_path, lambda: verify({})) == core.STOPPED


def test_a_crash_before_the_stop_was_acted_on_is_in_the_report(monkeypatch, tmp_path):
    def crash():
        os.kill(os.getpid(), signal.SIGTERM)
        raise RuntimeError("the real bug")

    said = _stopped_in(monkeypatch, tmp_path, crash)
    assert said.startswith(core.STOPPED) and "RuntimeError: the real bug" in said


def test_a_crash_that_names_what_was_not_put_back_is_in_the_report_whole_and_says_it_once(monkeypatch, tmp_path):
    def crash():
        os.kill(os.getpid(), signal.SIGTERM)
        core.keep_if_stopped(["GPIO27 is left driven"])
        raise RuntimeError("openocd failed: no FPGA; GPIO27 is left driven")

    said = _stopped_in(monkeypatch, tmp_path, crash)
    assert "openocd failed: no FPGA" in said and said.count("GPIO27") == 1


def test_a_driver_that_a_stopped_check_could_not_bind_again_is_in_its_report(monkeypatch, tmp_path):
    driver = tmp_path / "drivers/litepcie"
    driver.mkdir(parents=True)
    (tmp_path / "0001:01:00.0").mkdir()
    (tmp_path / "0001:01:00.0/driver").symlink_to(driver)

    def body():
        with check.driver_released({"bdf": "0001:01:00.0", "driver": "litepcie"}, {}, tmp_path):
            (driver / "bind").mkdir()  # so writing to it fails
            os.kill(os.getpid(), signal.SIGTERM)
            core.stop_if_asked()

    assert "could not be bound again" in _stopped_in(monkeypatch, tmp_path, body)


def _suite_with_a_driver_unbound(options):
    """The Acorn's checks while litepcie.ko is unbound: their events wait until it is bound again."""
    checks = suite._Suite({"kind": "litex", "variant": "cle-215+"}, {**options, "board_key": "acorn"})
    checks.driver, checks.wanted = {"driver": "litepcie", "unbound": True}, ["ddr", "p2-gpio"]
    return checks


def test_a_stop_in_the_acorns_tests_is_named_and_final_with_a_driver_unbound(monkeypatch, tmp_path):
    ran = []

    def verify(options):
        checks = _suite_with_a_driver_unbound(options)

        def ddr():
            ran.append("ddr")
            try:
                os.kill(os.getpid(), signal.SIGTERM)
                core.stop_if_asked()
            finally:
                if hidden:
                    raise OSError("the clean-up failed")

        checks.test("ddr", None, ddr)
        checks.test("p2-gpio", None, lambda: ran.append("p2-gpio"))

    monkeypatch.setattr(runner, "verify", verify)
    for hidden in (False, True):
        assert runner.run({"no_publish": True, "report": str(tmp_path / "r.json")}) == 143
        said = json.loads((tmp_path / "r.json").read_text())["reason"]
        assert said.startswith(core.STOPPED) and ("in the acorn's ddr test" in said) != hidden
    assert ran == ["ddr", "ddr"] and ACORN.name == "acorn"


def test_a_stop_after_the_acorns_last_test_keeps_the_result_also_with_a_driver_unbound(monkeypatch, tmp_path):
    """Its events are sent when the driver is bound again: that starts no test, so it is no place to stop."""

    def verify(options):
        checks = _suite_with_a_driver_unbound(options)
        checks.test("ddr", None, lambda: {"result": "pass"})
        os.kill(os.getpid(), signal.SIGTERM)
        checks._flush()
        return {"result": "pass", "checked_at": "now", "boards": []}

    monkeypatch.setattr(runner, "verify", verify)
    assert runner.run({"no_publish": True, "report": str(tmp_path / "r.json")}) == 143
    assert json.loads((tmp_path / "r.json").read_text())["result"] == "pass"
