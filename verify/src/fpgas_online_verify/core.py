"""What every board's check shares: results, the host's facts, sysfs scans, commands, the lock, fleet-events.

Stdlib only: the Pi hosts boot a tmpfs root with no LiteX.
"""

import contextlib
import errno
import fcntl
import math
import os
import pathlib
import re
import signal
import struct
import subprocess
import sys
import time

# Worst last: a run's result is the worst of its boards', a board's the worst of its checks'. Only "pass" means
# the board is ready for users; every other result is a fail of the check, named for what failed.
#   pass         everything checked out
#   changed      a different board, or a different flash, from the one recorded: see `fpgas-verify --update`
#   fail         a test, a load or a flash comparison failed, or the board runs a design that is not ours
#                (an Acorn on SQRL's factory image: "unconverted" in the reason)
#   missing      the configured board (or, with `auto`, any board) is not there
#   error        the check itself could not run (a missing tool, a damaged package, no configuration)
SEVERITY = ("pass", "changed", "fail", "missing", "error")

RUN = pathlib.Path("/run/fpgas-online")
SYSFS_USB = pathlib.Path("/sys/bus/usb/devices")
SYSFS_PCI = pathlib.Path("/sys/bus/pci/devices")
DT_MODEL = pathlib.Path("/proc/device-tree/model")
DT_SOC_RANGES = pathlib.Path("/proc/device-tree/soc/ranges")
OUTPUT_TAIL = 20  # lines of a step's output kept in a report


class Problem(Exception):
    """Something that stops a check, with the result it gives and anything seen before it stopped."""

    def __init__(self, result, reason, **seen):
        super().__init__(reason)
        self.result, self.reason, self.seen = result, reason, seen


STOPPED = "the check was stopped (SIGTERM) before it finished"


class Terminated(SystemExit):
    """SIGTERM arrived (sigterm_exits). Not an Exception, so nothing that reports a crash takes it for one."""


# -- being stopped (SIGTERM) ----------------------------------------------------------------------------------
#
# The signal only leaves a note. The check acts on it where that is safe (stop_if_asked): while it waits for a
# program, which it ends first, and before it starts a test. An exception raised by the signal itself could land
# between any two lines: after a program was started and before anyone knew of it, or just before a pin was put back.

# asked: a SIGTERM came. stopped: Terminated has been raised for it. held: uninterrupted() blocks entered. during: the
# test that runs (test_starts). faults: what could not be put back since, which nobody is left to report but the one who
# reports the stop (stop_report).
_stop = {"scope": False, "asked": False, "stopped": False, "held": 0, "during": None, "faults": []}
STOP_POLL = 0.2  # how soon a note is seen while a program is waited for
END_REAP = 5  # how long a killed program may take to be gone (one stuck in the kernel never is)


def _asked(signum, frame):
    _stop["asked"] = True


def stop_if_asked(again=False):
    """Raise Terminated if SIGTERM came, to leave through every finally, so pins, locks, services and the PCI COMMAND
    register are put back. Once only: the putting back may run programs. `again`: also when it was raised before,
    for a place that only a check that goes on can reach (an error in the putting back took Terminated's place)."""
    if _stop["held"] or not _stop["asked"] or (_stop["stopped"] and not again):
        return
    _stop["stopped"] = True
    raise Terminated(128 + signal.SIGTERM)


def keep_if_stopped(faults):
    """Keep the faults of a putting back for the report of the stopped check; returns them as they are."""
    if _stop["asked"]:
        _stop["faults"] += [f for f in faults if f not in _stop["faults"]]
    return faults


def stop_if_hidden():
    """Raise Terminated again if it was raised before: this place is reached only when something took its place."""
    if _stop["stopped"]:
        stop_if_asked(again=True)


def test_starts(board, test):
    """Before each test: a check that is being stopped starts none, and the report of one stopped in it names it."""
    stop_if_asked(again=True)
    _stop["during"] = f"in the {board}'s {test} test"


def test_ends(board, test):
    if _stop["during"] == f"in the {board}'s {test} test":
        _stop["during"] = None


def stop_asked():
    return _stop["asked"]


def stop_report(error):
    """For who reports the stop: what the check was doing, what could not be put back, and `error`, the exception that
    ended it, unless that is the stop itself."""
    crash = error.__cause__ if isinstance(error, Terminated) else error
    said = [", ".join(filter(None, [STOPPED, _stop["during"]])), *(f for f in _stop["faults"] if f not in str(crash))]
    if crash is not None:
        said.append(f"{type(crash).__name__}: {crash}")
    return "; ".join(said)


@contextlib.contextmanager
def uninterrupted():
    """For putting something back, or sending the result: the programs run in it are waited for, stop or not."""
    _stop["held"] += 1
    try:
        yield
    finally:
        _stop["held"] -= 1


def again_if_stopped(call):
    """call() -> a return code first; once more when SIGTERM killed the program: systemd signals every process of
    the unit, so also one that was just putting something back."""
    result = call()
    return call() if result[0] == -signal.SIGTERM else result


@contextlib.contextmanager
def sigterm_exits():
    """A SIGTERM for the duration ends in Terminated (exit status 143), raised by stop_if_asked or, at the latest, on
    leaving; the previous handler is put back after. Within another such scope it is that one."""
    if _stop["scope"]:
        yield
        return
    _stop.update(asked=False, stopped=False, held=0, during=None, faults=[])
    try:
        previous = signal.signal(signal.SIGTERM, _asked)
    except ValueError:  # not the main thread: signals are not ours to handle
        yield
        return
    _stop["scope"], crash = True, None
    try:
        yield
    except Exception as e:
        crash = e
    finally:
        signal.signal(signal.SIGTERM, previous)
        asked = _stop["asked"]
        _stop.update(scope=False, asked=False, stopped=False)
    if asked:
        raise Terminated(128 + signal.SIGTERM) from crash
    if crash:
        raise crash


def worst(results, default="pass"):
    return max(results, key=SEVERITY.index, default=default)


def exit_code(result):
    return 0 if result == "pass" else 1


def tail(text, n=OUTPUT_TAIL):
    return [line for line in (text or "").splitlines() if line.strip()][-n:]


# How long a program may take to end after SIGTERM, when the check itself is stopped, before it is killed. A host test
# script puts back what it changed: the longest is tt_pmod_wiring.py's teardown and its fallback. The unit's
# TimeoutStopSec leaves room for this and for what the check puts back after it.
SCRIPT_GRACE = 215
TOOL_GRACE = 5  # openocd, openFPGALoader, pinctrl, systemctl: nothing of their own to put back


def stop_grace(argv):
    if argv[0] == "timeout":  # it ends its own program after --kill-after=30, and must not be killed before that
        return 35
    return SCRIPT_GRACE if argv[0] == sys.executable else TOOL_GRACE


NOT_PUT_BACK = "Not put back:"  # how a host script starts the line that says what it could not put back


def end(child, argv):
    """End a child that still runs, because the check is being stopped, and wait until it has: SIGTERM, its grace,
    then SIGKILL. It must not drive anything once the check starts to put things back. Raises nothing: what the child
    did wrong must not take the stop's place. What a host script says it could not put back ("Not put back: ..."), or
    that it was killed before it had, is kept for the report."""
    script, grace = argv[0] == sys.executable, stop_grace(argv)
    try:
        with contextlib.suppress(Exception):
            child.terminate()  # nothing when it has ended
            said = child.communicate(timeout=grace)[0]  # read on, or a full pipe would hold the child up
            said = said.decode(errors="replace") if isinstance(said, bytes) else said or ""
            if script:
                keep_if_stopped([f"not put back: {line.removeprefix(NOT_PUT_BACK).strip()}"
                                 for line in said.splitlines() if line.startswith(NOT_PUT_BACK)])  # fmt: skip
    finally:  # also when a second Ctrl-C ends the wait
        with contextlib.suppress(Exception):
            if child.poll() is None:
                child.kill()
                if script:
                    keep_if_stopped([f"{pathlib.Path(argv[1]).name} had not ended after {grace} s and was killed: "
                                     "what it changed may not be put back"])  # fmt: skip
                child.wait(END_REAP)


def finish(child, argv, timeout=None):
    """child.communicate(), but the check can be stopped meanwhile (stop_if_asked): the child is ended first."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        try:
            stop_if_asked()
            left = STOP_POLL if deadline is None else min(STOP_POLL, deadline - time.monotonic())
            said = child.communicate(timeout=max(0, left))
            stop_if_asked()  # the same stop may have killed it: what it returned then says nothing
            return said
        except subprocess.TimeoutExpired as e:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(argv, timeout, output=e.output) from None
        except BaseException:  # the stop, or Ctrl-C
            end(child, argv)
            raise


def run(argv, timeout, **kw):
    """Run argv, returning (returncode, combined output). A missing program or a timeout is a Problem."""
    argv = [str(a) for a in argv]
    kw = {"text": True, "errors": "replace", **kw}
    stop_if_asked()
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except FileNotFoundError:
        raise Problem("error", f"{argv[0]} is not installed") from None
    try:
        out, err = finish(p, argv, timeout)
    except subprocess.TimeoutExpired as e:
        p.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(END_REAP)
        out = e.stdout or b""
        out = out.decode(errors="replace") if isinstance(out, bytes) else out
        why = f"{pathlib.Path(argv[0]).name} did not finish within {timeout} s: {out[-500:]}"
        raise Problem("fail", why) from None
    finally:  # not `with p`, which would wait without limit
        p.stdout.close()
        p.stderr.close()
    return p.returncode, out + err


# -- the host ---------------------------------------------------------------------------------------------


def pi_model(path=DT_MODEL):
    try:
        return path.read_bytes().rstrip(b"\0").decode(errors="replace")
    except OSError:
        return ""


def is_pi(model):
    return model.startswith("Raspberry Pi")


def is_pi5(model):
    return model.startswith(("Raspberry Pi 5", "Raspberry Pi Compute Module 5"))


def peripheral_base(ranges=DT_SOC_RANGES):
    """The SoC's peripheral base (for openocd's bcm2835gpio): the CPU address of the first `soc` range.

    The ranges cells are big-endian u32s, <child> <parent> <size>: 0x3f000000 on a Pi 3. On a Pi 4 the parent
    address has two cells (0x0 0xfe000000), which shows as a zero second cell.
    """
    try:
        data = ranges.read_bytes()
    except OSError as e:
        raise Problem("error", f"cannot read {ranges}: {e}") from None
    cells = struct.unpack(f">{len(data) // 4}I", data[: len(data) // 4 * 4])
    if len(cells) >= 4 and len(cells) % 4 == 0 and cells[1] == 0:
        return cells[2]
    if len(cells) >= 3:
        return cells[1]
    raise Problem("error", f"cannot read the peripheral base from {ranges}")


def host_facts(port=None):
    """What the checks need to know about this host. Board modules add their own (the peripheral base)."""
    return {"model": pi_model(), "port": port}


SERIAL0 = pathlib.Path("/dev/serial0")


def header_uart(usual):
    """The UART on GPIO14/15 of the Pi's header: `usual`, unless that is the Bluetooth chip's. On a Pi 3 or 4 with
    Bluetooth on, the header has the mini UART, and Raspberry Pi OS points /dev/serial0 to it. Only that is looked for:
    on a Pi 5 /dev/serial0 may be the debug connector's."""
    return "/dev/ttyS0" if SERIAL0.resolve().name == "ttyS0" else usual


def _read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def usb_devices(root=SYSFS_USB):
    """Every USB device: {"vendor", "product", "serial", "path", "devnum"}, IDs as lower-case hex strings. devnum is
    the device's number on its bus, which the kernel gives anew at every enumeration: the same path with another
    devnum is the device having left USB and come back."""
    found = []
    root = pathlib.Path(root)
    if not root.is_dir():
        return found
    for dev in sorted(root.iterdir()):
        vendor, product = _read(dev / "idVendor"), _read(dev / "idProduct")
        if vendor and product:  # interfaces have no IDs
            found.append({"vendor": vendor.lower(), "product": product.lower(), "serial": _read(dev / "serial"),
                          "path": dev.name, "devnum": _read(dev / "devnum")})  # fmt: skip
    return found


def usb_matching(devices, wanted):
    """The devices matching any (vendor, product) in `wanted`; product None matches any product."""
    return [d for d in devices for v, p in wanted if d["vendor"] == v and (p is None or d["product"] == p)]


def pci_devices(root=SYSFS_PCI):
    """Every PCI function: {"bdf", "vendor", "device", "subsystem_vendor", "subsystem_device"} as ints."""
    found = []
    root = pathlib.Path(root)
    if not root.is_dir():
        return found
    names = ("vendor", "device", "subsystem_vendor", "subsystem_device")
    for dev in sorted(root.iterdir()):
        try:
            ids = [int(_read(dev / n), 16) for n in names]
        except (TypeError, ValueError):
            continue
        found.append({"bdf": dev.name, **dict(zip(names, ids))})
    return found


# -- the Pi's pins -------------------------------------------------------------------------------------------

# pinctrl get: "14: a4    pn | hi // GPIO14 = TXD0", "8: op dl pd | lo // GPIO8 = output": the function, an
# output's drive, the pull, the level. What the SoC cannot read back, pinctrl prints as "--": the pull on a
# Pi 3 and every one before the BCM2711 ("4: ip    -- | hi"), and an output's drive on all but a Pi 5
# ("8: op -- pd | lo"; "27: op -- -- | lo" on a Pi 3).
PIN_NOT_BACK = "could not put GPIO"  # how restore_pins says a pin of the Pi stayed as the check left it
PIN_RE = re.compile(r"^\s*(\d+):\s+(\w+)(?:\s+(?:d[hl]|--))?\s+(p[udn]|--)\s*\|\s*(\w+|--)", re.MULTILINE)
UNREAD_PULL = "--"


def pin_states(run, gpios):
    """{gpio: (function, pull, level)} from pinctrl. The pull is UNREAD_PULL where the SoC cannot read it."""
    rc, out = run(["pinctrl", "get", ",".join(str(g) for g in gpios)], 10)
    found = {int(m[0]): (m[1], m[2], m[3]) for m in PIN_RE.findall(out)}
    if rc != 0 or set(found) != set(gpios):
        raise Problem("error", f"pinctrl get {','.join(map(str, gpios))} gave {out.strip()[:200]!r}")
    return found


def restore_pins(run, saved, exact=True):
    """Put each pin back as it was found. `exact`: an output goes back to an output at the level it had;
    otherwise to an input. A pull that could not be read is not set: it is left as it is, and nothing that
    uses this (a JTAG scan, load or read, a pin walk) sets a pull. Returns the faults."""
    faults = []
    with uninterrupted():
        for gpio, (func, pull, level) in sorted(saved.items()):
            pulls = [] if pull == UNREAD_PULL else [pull]
            args = [func, *pulls]
            if func == "op":
                args = [func, *pulls, "dh" if level == "hi" else "dl"] if exact else ["ip", *pulls]
            argv = ["pinctrl", "set", str(gpio), *args]
            try:
                rc, out = again_if_stopped(lambda argv=argv: run(argv, 10))
            except Problem as p:
                rc, out = 1, p.reason
            if rc != 0:
                faults.append(f"{PIN_NOT_BACK}{gpio} back to {' '.join(args)}: {out.strip()[:200]}")
        return keep_if_stopped(faults)


# -- one user of a board at a time ----------------------------------------------------------------------------


BUSY = "board busy"  # why a bounded wait for a board's lock gave up


class Busy(Problem):
    """Someone else held the board's lock for longer than the caller would wait."""

    def __init__(self, what, timeout):
        super().__init__("error", BUSY)
        self.what, self.timeout = what, timeout


def _owner(path):
    """Who owns `path`, as a user name if there is one."""
    import pwd  # stdlib, Unix only

    try:
        uid = os.stat(path).st_uid
    except OSError:
        return "unknown"
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return f"uid {uid}"


LOCK_OPEN_TRIES = 3  # a lock file that vanishes and reappears more often than this is an error, not a spin


def open_lock(path):
    """A read-only file descriptor of the lock file `path`, for flock. A lock file that is there is opened
    without O_CREAT: in a sticky, world-writable directory (/run/lock) the kernel's fs.protected_regular refuses
    even root an O_CREAT open of a file another user owns, which would stop the check until a reboot. Only a
    missing one is created (0644). The package's tmpfiles.d entry creates them root-owned at boot. A lock
    that cannot be opened is a Problem naming the file and its owner.

    A symlink is never followed (O_NOFOLLOW), and is a Problem naming it: a dangling one would make the open
    fail with ENOENT and the create with EEXIST for ever. The open is tried LOCK_OPEN_TRIES times at most."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    nofollow = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    for _ in range(LOCK_OPEN_TRIES):
        try:
            if path.is_symlink():  # lstat: a link, dangling or not, is refused before anything opens it
                raise OSError(errno.ELOOP, "is a symlink")
            try:
                return os.open(path, nofollow)
            except FileNotFoundError:
                pass
            try:
                return os.open(path, nofollow | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError:
                continue  # someone created it in between: open theirs
        except PermissionError as e:
            raise Problem("error", f"cannot open the lock file {path} (owned by {_owner(path)}): {e.strerror}; "
                                   "it should be root's: remove it, or reboot") from None  # fmt: skip
        except OSError as e:
            if e.errno != errno.ELOOP:
                raise
            raise Problem("error", f"the lock file {path} is a symlink, which is never followed: remove it, "
                                   "or reboot") from None  # fmt: skip
    raise Problem("error", f"cannot open the lock file {path}: it was gone, then there, {LOCK_OPEN_TRIES} times "
                           "over") from None  # fmt: skip


@contextlib.contextmanager
def hold_lock(path, what, timeout=None, poll=0.2, clock=time.monotonic, sleep=time.sleep):
    """Hold `path` locked, waiting (and saying so) while someone else has it. With `timeout` (seconds), give up
    after that long and raise Busy; without it (the boot check, fpgas-<board>-debug), wait as long as it takes."""
    with os.fdopen(open_lock(path), "r") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            limit = "" if timeout is None else f" (at most {timeout:g} s)"
            print(f"waiting for another user of the {what} to finish{limit}...", file=sys.stderr)
            _wait_for_lock(f, what, math.inf if timeout is None else timeout, poll, clock, sleep)
        yield


def _wait_for_lock(f, what, timeout, poll, clock, sleep):
    deadline = clock() + timeout
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            left = deadline - clock()
            if left <= 0:
                raise Busy(what, timeout) from None
            stop_if_asked()
            sleep(min(poll, left))


# -- fleet-events -------------------------------------------------------------------------------------------


def flatten(prefix, value, out):
    """fleet-event details are single strings: {"a": {"b": 1}} -> a_b=1, lists by index."""
    if isinstance(value, dict):
        for k, v in value.items():
            flatten(f"{prefix}_{k}" if prefix else str(k), v, out)
    elif isinstance(value, list):
        if all(not isinstance(v, (dict, list)) for v in value):
            out[prefix] = " ".join(str(v) for v in value) or "-"
        else:
            for i, v in enumerate(value):
                flatten(f"{prefix}{i}", v, out)
    else:
        out[prefix] = "-" if value is None else str(value)
    return out


def fleet_event_argv(stage, details):
    argv = ["fleet-event", stage]
    for k, v in details.items():
        one_line = re.sub(r"[\r\n]+", " ", v)
        argv += ["--detail", f"{k}={one_line}"]
    return argv


def publish(stage, details, kept_in=None, prog="fpgas-verify", timeout=60):
    """Send a fleet-event. A failure is reported loudly but does not change the result: the hardware is what
    it is whether or not the broker heard about it, and `kept_in` (when given) still holds the report."""
    try:
        argv = fleet_event_argv(stage, details)

        def send():
            p = subprocess.run(argv, check=False, timeout=timeout)
            return p.returncode, p

        again_if_stopped(send)[1].check_returncode()
    except (OSError, subprocess.SubprocessError) as e:
        where = f"; the report is in {kept_in}" if kept_in else ""
        print(f"{prog}: could not publish {stage} ({e}){where}", file=sys.stderr)
        return False
    return True
