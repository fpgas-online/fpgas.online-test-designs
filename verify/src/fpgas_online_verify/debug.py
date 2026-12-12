"""fpgas-<board>-debug: look closer at a board when its verify fails, one step at a time.

Uses the same detection, bitstreams and programming as the verify, but shows everything as it happens, and
has the tests the boot check leaves out because they need extra wiring: the PMOD loopback and pin
identification (a PMOD HAT) and Ethernet (a USB Ethernet adapter).

    sudo fpgas-arty-debug detect                  # is the board there, and how would it be loaded
    fpgas-arty-debug list                         # the tests and the installed bitstream for each
    sudo fpgas-arty-debug check                   # the installed bitstreams against their manifest
    sudo fpgas-arty-debug program uart            # load a test's design and leave it running
    sudo fpgas-arty-debug test ddr                # load it and run its test, output as it comes
    sudo fpgas-arty-debug test wiring -- --hat-port JA    # after --: arguments for the test script
    sudo fpgas-acorn-debug identify               # who the Acorn is: fpgas-acorn-verify --identify
"""

import codecs
import contextlib
import io
import json
import os
import select
import subprocess
import sys

from . import bitstreams, identify, runner
from .core import (
    STOP_POLL,
    Problem,
    Terminated,
    end,
    finish,
    hold_lock,
    pci_devices,
    sigterm_exits,
    stop_if_asked,
    stop_report,
    usb_devices,
)
from .core import run as run_command
from .testbench import TestBoard


def _live(argv):
    argv = [str(a) for a in argv]
    print("$ " + " ".join(argv), flush=True)
    try:
        p = subprocess.Popen(argv)
    except FileNotFoundError:
        print(f"{argv[0]} is not installed", flush=True)
        return 127
    finish(p, argv)
    return p.returncode


def _load(board, argv):
    """A load, its output shown as it comes, judged as the boot check judges it: a load that exits 0 but did not
    configure (board.load_failure) is exit 1, with the reason. So is one after which the Pi's own JTAG pins (the
    NeTV2's) could not be put back."""
    argv = [str(a) for a in argv]
    print("$ " + " ".join(argv), flush=True)
    said, faults = [], []
    with board.jtag_driven(run_command, faults):
        rc = _live_load(argv, said)
    why = board.load_failure(argv, "".join(said)) if rc == 0 else None
    if why:
        print(f"loading it failed: {why}", flush=True)
    for fault in faults:
        print(fault, flush=True)
    return rc or (1 if why or faults else 0)


def _live_load(argv, said):
    """Run the load, its output shown as it comes and kept in `said`. Its exit status, 127 if not installed."""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        print(f"{argv[0]} is not installed", flush=True)
        return 127
    # Line ends as in the boot check's text, which the same patterns judge.
    text = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8")("replace"), translate=True)
    while True:
        try:
            stop_if_asked()
            if not select.select([p.stdout], [], [], STOP_POLL)[0]:
                continue
            part = os.read(p.stdout.fileno(), 65536)
            said.append(text.decode(part, final=not part))
            print(said[-1], end="", flush=True)
        except BaseException:  # the program does not run on while the pins are put back and the services started
            end(p, argv)
            raise
        if not part:
            finish(p, argv)
            return p.returncode


def _find(board, host):
    """board.find, under the board's lock when finding it drives its pins (the NeTV2's JTAG scan), waiting for it
    as the boot check does (runner.probing). Not for use while the lock is already held (program, test)."""
    with runner.probing(board) if board.probes else contextlib.nullcontext():
        return board.find(host, usb_devices(), pci_devices())


def detect(board, host, args):
    found = _find(board, host)
    print(json.dumps({"board": board.name, "host": host, "found": found}, indent=2, default=str))
    return 0 if found else 1


def _variant(board, host, args):
    if args.variant:
        return args.variant
    if getattr(board, "variant_from_board", False):
        # Only the boot check asks such a board what it is (it holds the board's port then): by hand, say so.
        said = ", ".join(board.variants)
        raise Problem("error", f"which {board.title} this is, is the board's own word, which only the boot check "
                               f"reads: pass --variant ({said}) to load a design by hand")  # fmt: skip
    if len(board.variants) == 1:
        return next(iter(board.variants))
    found = board.find(host, usb_devices(), pci_devices())  # only from program and test: the lock is held
    if not found:
        raise Problem("missing", f"no {board.title} found, so no variant to choose: pass --variant")
    return found[0]["variant"]


def listing(board, host, args):
    images = bitstreams.images_dir(board.slug, args.images)
    try:
        manifest = bitstreams.load_manifest(images, board.bitstreams_package)
    except Problem as p:
        print(p.reason)
        manifest = {}
    have = {f["path"] for f in manifest.get("files", [])}
    print(f"{board.title}: {board.bitstreams_package} {manifest.get('version', '-')} in {images}")
    for name, t in board.tests.items():
        where = "boot check" if t.get("verify") else "debug only"
        for variant in board.variants:
            path = board.artifact(name, variant)
            print(f"  {name:<10} {variant:<8} {where:<11} {path}{'' if path in have else '  (not installed)'}")
    for variant, spec in board.left_running.items():
        path, missing = spec["artifact"], "" if spec["artifact"] in have else "  (not installed)"
        print(f"  {spec['design']:<10} {variant:<8} {'left running':<11} {path}{missing}")
    return 0


def check_files(board, host, args):
    images = bitstreams.images_dir(board.slug, args.images)
    manifest = bitstreams.load_manifest(images, board.bitstreams_package)
    bad = 0
    for entry in manifest.get("files", []):
        try:
            bitstreams.checked(images, entry)
            print(f"ok   {entry['path']}")
        except Problem as p:
            bad += 1
            print(f"BAD  {p.reason}")
    print(f"{len(manifest.get('files', [])) - bad} ok, {bad} bad ({manifest.get('version')}, {manifest.get('commit')})")
    return 1 if bad else 0


def program(board, host, args, then_test=False):
    if args.test not in board.tests:
        raise Problem("error", f"{board.name} has no test {args.test!r}: {', '.join(board.tests)}")
    variant = _variant(board, host, args)
    images = bitstreams.images_dir(board.slug, args.images)
    manifest = bitstreams.load_manifest(images, board.bitstreams_package)
    bitstream = board.bitstream(images, manifest, args.test, variant)
    with board.services_stopped(lambda argv, timeout: (_live(argv), "")):
        return _program(board, host, args, bitstream, then_test)


def _program(board, host, args, bitstream, then_test):
    for step in board.pre_steps(args.test, host):
        _live(step)
    board.free_pins(args.test, lambda argv, timeout: (_live(argv), ""))
    if board.tests[args.test].get("runner") == "tt-bridge":  # loads the design and bridges the UART in one go
        if not then_test:
            return _load(board, board.program_argv(bitstream, host, args.test))
        return _live([*board.test_argv(args.test, host, bitstream), *args.extra])
    rc = _load(board, board.program_argv(bitstream, host, args.test))
    left = board.left_by_load(args.test)
    if left:  # the boot check calls this an error too (Fomu.run_test): no test on top of it
        print("; ".join(left), flush=True)
    args.loaded = rc == 0  # what the board now runs, whatever its test then says (the Fomu's note, #135)
    if rc != 0 or left or not then_test:
        return rc or int(bool(left))
    return _live([*board.test_argv(args.test, host, bitstream), *args.extra])


def acorn_identify(board, host, args):
    """The same document as fpgas-acorn-verify --identify."""
    options = {"board": board.name, **({"images": args.images} if args.images else {})}
    return identify.run(options, f"fpgas-{board.slug}-debug", {board.name: board})


def commands(board):
    """{name: (function, help, takes a test)} for this board."""
    out = {"detect": (detect, "find the board; exit 1 if it is not there", False)}
    if isinstance(board, TestBoard):
        out.update({
            "list": (listing, "list the tests and their bitstreams", False),
            "check": (check_files, "check the bitstreams' sha256s", False),
            "program": (program, "load TEST's design and leave it running", True),
            "test": (lambda b, h, a: program(b, h, a, then_test=True), "load TEST's design and run its test", True),
        })  # fmt: skip
    if board.name == "acorn":
        out["identify"] = (acorn_identify, "print who the board is (as fpgas-acorn-verify --identify)", False)
    if board.name == "fomu":
        out["reset"] = (fomu_reset, "reset the Fomu so foboot is back on USB (#135)", False)
    return out


def fomu_reset(board, host, args):
    """What the boot check ends with: the iCE40 reset through the header, then foboot waited for on USB."""
    entry = board.reset_to_foboot(host)
    for line in entry["output"]:
        print(line, flush=True)
    if entry["result"] != "pass":
        print(f"fpgas-{board.slug}-debug reset: {entry['result']}: {entry['reason']}", flush=True)
        return 1
    return 0


def run(board, args):
    host = board.facts(getattr(args, "port", None))
    func = commands(board)[args.command][0]
    try:
        with sigterm_exits():  # stopped: what it changed is put back
            if args.command not in ("program", "test", "reset"):
                return func(board, host, args)
            with hold_lock(board.lock, board.title):
                rc = func(board, host, args)
        if getattr(args, "loaded", False) and getattr(board, "by_name_note", ""):
            print(f"fpgas-{board.slug}-debug: {board.by_name_note}", flush=True)
        return rc
    except Terminated as stopped:
        print(f"fpgas-{board.slug}-debug: {stop_report(stopped)}", file=sys.stderr, flush=True)
        raise
    except Problem as p:
        print(f"fpgas-{board.slug}-debug: {p.result}: {p.reason}", flush=True)
        return 1
