"""Tests for the board modules (fpgas_online_verify.boards) and fpgas-<board>-debug, with no hardware.

Detection reads a fake sysfs, and every command a check would run (openFPGALoader, openocd, the host test
scripts) goes through a fake runner that records it and answers as the hardware would.
"""

import hashlib
import importlib.util
import json
import os
import pathlib
import signal
import struct
import subprocess
import sys
from unittest import mock

import pytest
from fpgas_online_verify import (
    checks,
    cli,
    conclusion,
    core,
    debug,
    host_tests,
    idcode,
    identify,
    identity,
    runner,
    testbench,
)
from fpgas_online_verify.boards import arty, fomu, netv2, tt_fpga
from fpgas_online_verify.boards.acorn import BOARD as ACORN
from fpgas_online_verify.checks import NO_TEST_YET

PI3 = "Raspberry Pi 3 Model B Plus Rev 1.3"
PI5 = "Raspberry Pi 5 Model B Rev 1.0"
ARTY, NETV2, FOMU, TT = arty.BOARD, netv2.BOARD, fomu.BOARD, tt_fpga.BOARD


@pytest.fixture(autouse=True)
def no_rpi_hwid(monkeypatch):
    """rpi-hwid is not installed unless a test says it is, whatever this machine has on PATH."""
    monkeypatch.setattr(tt_fpga, "which", lambda name: None)


def _host(board, model=PI3, base=0x3F000000):
    return {"model": model, "port": board.port, "base": base}


def _install(tmp_path, board, corrupt=None):
    """Installed bitstreams for every test and variant, as fpgas-online-<board>-bitstreams has them."""
    images = tmp_path / "images"
    files = []
    for test, variant, path in board.artifacts():
        data = path.encode()
        (images / path).parent.mkdir(parents=True, exist_ok=True)
        (images / path).write_bytes(b"tampered" if path == corrupt else data)
        files.append({"path": path, "test": test, "variant": variant, "size": len(data),
                      "sha256": hashlib.sha256(data).hexdigest()})  # fmt: skip
    (images / "manifest.json").write_text(json.dumps({"board": board.name, "version": "0.0.post9", "files": files}))
    return images


# What openFPGALoader --flash-info-json writes for the flash of an Arty or a NeTV2 (its doc/guide/advanced.rst):
# a part it knows, with a factory unique ID it read.
FLASH_INFO = {
    "format": "openFPGALoader-flash-info", "version": 2,
    "flashes": [{"jedec_id": "0x20ba18", "manufacturer_id": "0x20", "memory_type": "0xba", "capacity": "0x18",
                 "manufacturer": "Micron", "part": "N25Q128", "extended_id": "0x104400", "size_bytes": 16777216,
                 "size_source": "database",
                 "unique_id": {"state": "read", "value": "0123456789ABCDEF0123456789abcdef", "bits": 128,
                               "opcode": "0x4b", "note": None},
                 "sfdp": {"revision": "1.6", "tables": []}}],
}  # fmt: skip
# The identity fields that document gives.
FLASH_INFO_FIELDS = {
    "flash_jedec": "0x20ba18", "flash_extended_id": "0x104400",  # no part or size: both are openFPGALoader's database
    "flash_uid": "0123456789abcdef0123456789abcdef", "flash_uid_bits": 128, "flash_uid_state": "read",
    "flash_uid_opcode": "0x4b", "flash_sfdp": "1.6", "flash_source": "jtag",
}  # fmt: skip


# openFPGALoader's TT FPGA load, and what it says last when the stream, the clock and the pin release succeeded.
TT_LOAD = ["openFPGALoader", "-b", "tt_fpga"]
TT_LOADED = "SRAM programming complete\n"


class Runner:
    """Stands in for core.run: records argv, answers from `answers` (the first needle found wins). A dump
    request writes `flash` to the output file, and a --flash-info-json request writes `flash_info` (JSON, or
    text or bytes as they are; None writes nothing) to its file, before the answer."""

    def __init__(self, answers=(), flash=None, flash_info=FLASH_INFO):
        self.calls, self.answers, self.flash, self.flash_info = [], list(answers), flash, flash_info

    def __call__(self, argv, timeout, **kw):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        line = " ".join(argv)
        if "--dump-flash" in argv and self.flash is not None:
            with open(argv[-1], "wb") as f:
                f.write(self.flash)
        if "--flash-info-json" in argv and self.flash_info is not None:
            written = self.flash_info if isinstance(self.flash_info, (str, bytes)) else json.dumps(self.flash_info)
            with open(argv[argv.index("--flash-info-json") + 1], "wb") as f:
                f.write(written.encode() if isinstance(written, str) else written)
        for needle, answer in self.answers:
            if needle in line:
                if isinstance(answer, list):  # one answer for each call, in turn; the last for any after
                    answer = answer.pop(0) if len(answer) > 1 else answer[0]
                if isinstance(answer, Exception):
                    raise answer
                return answer
        if "--detect" in argv:  # the Arty's JTAG scan
            return 0, ARTY_SCAN
        if "--read-dna" in argv:
            return 0, DNA_LINE
        if argv[:2] == ["pinctrl", "get"]:  # every pin an input, pulled down
            return 0, "".join(f"{g}: ip    pd | lo // GPIO{g} = input\n" for g in argv[2].split(","))
        if argv[0] == "openFPGALoader" and argv[-1].endswith(".bit"):  # a 7-series JTAG load that configured
            return 0, LOADED
        if argv[:3] == TT_LOAD:  # a TT FPGA load that finished
            return 0, TT_LOADED
        return 0, "ok"


def _scan(*codes):
    """openFPGALoader --detect --verbose-level 2's raw scan of a chain of `codes`."""
    lines = [f"- {i} -> {c:#010x}" for i, c in enumerate([*codes, 0xFFFFFFFF])]
    return "Raw IDCODE:\n" + "\n".join(lines) + "\nFetched TDI, end-of-chain\n"


ARTY_SCAN = _scan(0x0362D093) + "index 0:\n\tidcode 0x362d093\n\tmanufacturer xilinx\n\tfamily artix a7 35t\n"
DNA = "0x0054b48664b04854"
DNA_LINE = '{"dna": "0x0054b48664b04854"}\n'  # openFPGALoader --read-dna's output
# The last lines of openFPGALoader loading a 7-series FPGA over JTAG (src/xilinx.cpp, Xilinx::program_mem):
# `done 1` when it configured. It exits 0 either way (#300).
LOADED = "Load SRAM: [====] 100.00%\nShift IR 35\nir: 1 isc_done 1 isc_ena 0 init 1 done 1\n"
NOT_LOADED = "Load SRAM: [====] 100.00%\nShift IR 11\nir: 1 isc_done 0 isc_ena 0 init 1 done 0\n" \
             "register STAT: 0x401079fc\n"  # fmt: skip


# -- what the boards are ---------------------------------------------------------------------------------


def test_every_test_names_a_known_host_script_that_exists():
    for board in (ARTY, NETV2, FOMU, TT):
        assert board.verify_tests, board.name
        for test in board.tests.values():
            assert host_tests.path(test["script"]).is_file(), test["script"]


def test_artifact_paths_match_the_collect_bitstreams_bundle():
    """As seen in the all-bitstreams artifact of main at cb8191e, and the DDR/SPI-flash artifacts beside it."""
    assert ARTY.artifact("uart", "a7-35") == "uart-test-arty/digilent_arty.bit"
    assert ARTY.artifact("ethernet", "a7-35") == "ethernet-test-arty-a7-35t/digilent_arty.bit"
    assert NETV2.artifact("ddr", "a7-100") == "ddr-test-netv2-a7-100t/kosagi_netv2.bit"
    assert FOMU.artifact("pmod-pin-id", "evt") == "pmod-pin-id-fomu-evt/kosagi_fomu_evt.bin"
    assert TT.artifact("wiring", "tt-fpga") == "pmod-pin-id-tt-fpga/tt_fpga_platform.bin"


def test_the_fomu_boot_check_loads_over_the_header_then_over_dfu_with_a_reset_to_foboot_between():
    """A load replaces foboot until the iCE40 is reset (#342): flash, after uart, needs the header to reset it. The
    load over the header (#367) needs no foboot, so it comes first and needs the header alone."""
    assert FOMU.verify_tests == ["header-load", "uart", "flash"]
    assert FOMU.tests["header-load"]["needs"] == ("header",)
    assert FOMU.artifact("header-load", "evt") == FOMU.artifact("uart", "evt")  # a design that answers
    assert FOMU.tests["flash"]["needs"] == ("header", "foboot") and FOMU.tests["uart"]["needs"] == ("foboot",)


# -- detection -------------------------------------------------------------------------------------------


def _usb(tmp_path, **devices):
    for name, (v, p, serial) in devices.items():
        d = tmp_path / name
        d.mkdir()
        (d / "idVendor").write_text(v + "\n")
        (d / "idProduct").write_text(p + "\n")
        if serial:
            (d / "serial").write_text(serial + "\n")
    (tmp_path / "1-1:1.0").mkdir()  # an interface: no IDs
    return core.usb_devices(tmp_path)


def test_usb_boards_are_found_with_their_serial(tmp_path):
    usb = _usb(tmp_path, **{"1-1": ("0403", "6010", "210319B0C2F1"), "1-2": ("2E8A", "0005", "E66164084")})
    assert ARTY.spot(_host(ARTY), usb, []) == [{"variant": "a7-35", "usb": "1-1", "serial": "210319B0C2F1"}]
    # hex case normalised: 2E8A matches. No variant: an RP2 on USB does not say which Tiny Tapeout board it is.
    (tt,) = TT.spot(_host(TT), usb, [])
    assert tt == {"variant": None, "usb": "1-2", "serial": "E66164084", "usb_id": "2e8a:0005"}
    assert FOMU.spot(_host(FOMU), usb, []) == []


def test_the_acorn_claims_every_xilinx_endpoint_and_fails_a_design_it_did_not_build():
    """pi-sw2-p37 runs a LiteX PCIe design with the Xilinx default subsystem (10ee:0007): an FPGA is there,
    so it is a board that fails, never "missing"."""
    pci = [
        {"bdf": "0001:01:00.0", "vendor": 0x10EE, "device": 0x7021,
         "subsystem_vendor": 0x1E24, "subsystem_device": 0x021F},
        {"bdf": "0002:01:00.0", "vendor": 0x10EE, "device": 0x7021,
         "subsystem_vendor": 0x10EE, "subsystem_device": 0x0007},
        {"bdf": "0003:01:00.0", "vendor": 0x14E4, "device": 0x1234, "subsystem_vendor": 0, "subsystem_device": 0},
    ]  # fmt: skip
    ours, other = ACORN.spot({}, [], pci)
    assert ours["bdf"] == "0001:01:00.0" and ours["kind"] == "fpgas-online" and ours["variant"] == "cle-215+"
    assert other["bdf"] == "0002:01:00.0" and other["kind"] == "litex-other"
    report = ACORN.check({}, other, {"images": "/nonexistent"})
    assert report["result"] == "fail" and "not a design we built" in report["reason"]
    assert report["tests"] == []  # nothing is sent to a design we did not build


def test_a_pi_with_no_pci_or_usb_bus_has_no_devices_and_finds_no_acorn(tmp_path):
    """A Pi 3, or an Orange Pi, has no /sys/bus/pci at all (#43): no devices, not a crash."""
    assert core.pci_devices(tmp_path / "no-such-bus") == [] and core.usb_devices(tmp_path / "nor-this") == []
    assert ACORN.spot({}, [], core.pci_devices(tmp_path / "no-such-bus")) == []


def test_idcodes_are_read_whole_from_openocd_and_openfpgaloader():
    openocd = "Info : JTAG tap: xc7.tap tap/device found: 0x0362d093 (mfg: 0x049 (Xilinx), part: 0x362d, ver: 0x0)"
    ofl = _scan(0x13631093) + "index 0:\n\tidcode 0x3631093\n\tmanufacturer xilinx\n\tfamily artix a7 100t"
    assert netv2.part_of(idcode.parse(openocd)) == ("a7-35", 0x0362D093)
    assert netv2.part_of(idcode.parse(ofl)) == ("a7-100", 0x13631093)  # any version of the part
    assert netv2.part_of(idcode.parse("Error: JTAG scan chain interrogation failed: all zeroes")) == (None, None)


def test_the_netv2_is_scanned_with_openocd_on_a_pi3_and_rp1pio_on_a_pi5():
    run = Runner([("--detect", (0, _scan(0x1362D093)))])
    scan = {"tool": "openFPGALoader", "exit": 0, "output": ["- 0 -> 0x1362d093", "- 1 -> 0xffffffff"]}
    assert NETV2.probe(_host(NETV2, PI5, None), runner=run) == [
        {"variant": "a7-35", "idcode": "0x1362d093", "idcodes": ["0x1362d093"], "idcode_scan": scan}
    ]
    assert run.calls[1] == ["openFPGALoader", "-c", "rp1pio", "--pins", "27:22:4:17", "--detect",
                             "--verbose-level", "2"]  # fmt: skip
    run = Runner([("init; exit", (1, "tap/device found: 0x03631093"))])
    assert NETV2.probe(_host(NETV2), runner=run)[0]["variant"] == "a7-100"
    argv = run.calls[1]  # between reading the pins and putting them back
    assert argv[0] == "openocd" and "bcm2835gpio peripheral_base 0x3f000000" in argv[2]
    assert "bcm2835gpio jtag_nums 4 17 27 22" in argv[2]  # TCK TMS TDI TDO


def test_the_netv2_is_not_scanned_off_a_pi_and_an_empty_chain_is_no_board():
    run = Runner()
    assert NETV2.probe(_host(NETV2, model=""), runner=run) == [] and run.calls == []
    assert NETV2.probe(_host(NETV2), runner=Runner([("init", (1, "all zeroes"))])) == []


NETV2_PINS = "4: op dh pn | hi // GPIO4 = output\n17: ip pu | hi // GPIO17 = input\n" \
             "27: a3 pn | lo // GPIO27 = SPI\n22: ip pd | lo // GPIO22 = input\n"  # fmt: skip


def test_the_netv2_scan_puts_its_jtag_pins_back_as_they_were():
    run = Runner([("pinctrl get", (0, NETV2_PINS)), ("init; exit", (0, "tap/device found: 0x03631093"))])
    assert NETV2.probe(_host(NETV2), runner=run)[0]["variant"] == "a7-100"
    assert run.calls[0] == ["pinctrl", "get", "4,17,27,22"]
    assert run.calls[1][0] == "openocd"
    # an output goes back as an input (openocd leaves its outputs driven); the rest exactly as they were
    assert run.calls[2:] == [["pinctrl", "set", "4", "ip", "pn"], ["pinctrl", "set", "17", "ip", "pu"],
                             ["pinctrl", "set", "22", "ip", "pd"], ["pinctrl", "set", "27", "a3", "pn"]]  # fmt: skip


# A Pi 3's SoC cannot read a pin's pull back, so pinctrl prints "--" for it (pi-sw1-p10, 2026-10-04).
PI3_PINS = "4: ip    -- | hi // GPIO4 = input\n17: ip    -- | hi // GPIO17 = input\n" \
           "22: ip    -- | hi // GPIO22 = input\n27: op -- -- | lo // GPIO27 = output\n"  # fmt: skip


def test_the_netv2_is_scanned_on_a_pi_whose_pulls_cannot_be_read():
    """The pull pinctrl could not read is not set when the pin goes back: nothing here changes a pull."""
    run = Runner([("pinctrl get", (0, PI3_PINS)), ("init; exit", (0, "tap/device found: 0x0362d093"))])
    assert NETV2.probe(_host(NETV2), runner=run)[0]["variant"] == "a7-35"
    assert core.pin_states(Runner([("pinctrl get", (0, PI3_PINS))]), [4, 17, 22, 27]) == {
        4: ("ip", "--", "hi"), 17: ("ip", "--", "hi"), 22: ("ip", "--", "hi"), 27: ("op", "--", "lo")}  # fmt: skip
    assert run.calls[2:] == [["pinctrl", "set", "4", "ip"], ["pinctrl", "set", "17", "ip"],
                             ["pinctrl", "set", "22", "ip"], ["pinctrl", "set", "27", "ip"]]  # fmt: skip


def test_an_output_is_read_where_its_drive_cannot_be():
    """Only a Pi 5 (RP1) reads an output's drive back; a Pi 3 and a Pi 4 print "--" for it (pinctrl.c prints
    the drive, then the pull). The level column says what the pin is at."""
    pi4 = "8: op -- pd | lo // GPIO8 = output\n7: op -- pu | hi // GPIO7 = output\n"
    assert core.pin_states(Runner([("pinctrl get", (0, pi4))]), [8, 7]) == {
        8: ("op", "pd", "lo"), 7: ("op", "pu", "hi")}  # fmt: skip
    pi5 = "8: op dl pd | lo // GPIO8 = output\n"
    assert core.pin_states(Runner([("pinctrl get", (0, pi5))]), [8]) == {8: ("op", "pd", "lo")}


def test_an_output_whose_pull_cannot_be_read_goes_back_at_its_level():
    run = Runner()
    assert core.restore_pins(run, {27: ("op", "--", "lo"), 4: ("a0", "--", "hi")}) == []
    assert run.calls == [["pinctrl", "set", "4", "a0"], ["pinctrl", "set", "27", "op", "dl"]]


def test_the_netv2_pins_go_back_even_when_the_scan_fails():
    run = Runner([("pinctrl get", (0, NETV2_PINS)), ("init; exit", core.Problem("fail", "openocd hung"))])
    with pytest.raises(core.Problem, match="openocd hung"):
        NETV2.probe(_host(NETV2), runner=run)
    assert [c[:3] for c in run.calls[2:]] == [["pinctrl", "set", g] for g in ("4", "17", "22", "27")]


def test_the_netv2_is_not_scanned_when_its_pins_cannot_be_put_back():
    run = Runner([("pinctrl get", core.Problem("error", "pinctrl is not installed"))])
    with pytest.raises(core.Problem, match=r"not scanned.*pinctrl is not installed"):
        NETV2.probe(_host(NETV2), runner=run)
    assert run.calls == [["pinctrl", "get", "4,17,27,22"]]  # no openocd, nothing driven
    run = Runner([("pinctrl set", (1, "no such pin")), ("init; exit", (0, "tap/device found: 0x03631093"))])
    with pytest.raises(core.Problem, match="could not put GPIO4 back"):
        NETV2.probe(_host(NETV2), runner=run)


class JtagPins(Runner):
    """A Pi whose openocd and openFPGALoader leave the NeTV2's JTAG outputs driven, as four welland hosts read on
    12 December 2026 after their boot check (GPIO4, 17 and 27 outputs). `driven` is which are outputs now;
    `driven_at` what was driven as each other command ran."""

    OUTPUTS = frozenset({"4", "17", "27"})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.driven, self.driven_at = set(), []

    def __call__(self, argv, timeout, **kw):
        argv = [str(a) for a in argv]
        if argv[:2] == ["pinctrl", "get"]:
            self.calls.append(argv)
            return 0, "".join(f"{g}: {'op' if g in self.driven else 'ip'}    -- | hi // GPIO{g} = x\n"
                              for g in argv[2].split(","))  # fmt: skip
        answer = super().__call__(argv, timeout, **kw)
        if argv[:2] == ["pinctrl", "set"]:
            if answer[0] == 0 and argv[3] == "ip":
                self.driven.discard(argv[2])
        elif argv[0] in ("openocd", "openFPGALoader"):
            self.driven |= self.OUTPUTS
        else:
            self.driven_at.append((argv, set(self.driven)))
        return answer


@pytest.mark.parametrize("model", [PI3, PI5])
def test_a_netv2_check_leaves_no_jtag_line_driven_after_a_load_or_the_flash_readback(tmp_path, model):
    run = JtagPins(flash=b"\0" * NETV2.flash_region["a7-35"])
    base = None if model == PI5 else 0x3F000000
    report = NETV2.check(_host(NETV2, model, base), _netv2_found("0x0362d093"),
                         {"images": _install(tmp_path, NETV2)}, runner=run)  # fmt: skip
    _passed_what_it_has(report)
    scripts = [(argv, driven) for argv, driven in run.driven_at if any(a.endswith(".py") for a in argv)]
    assert scripts and all(not driven for _argv, driven in scripts)  # each test ran with the load's pins put back
    assert any("--dump-flash" in c for c in run.calls) and not run.driven


def test_a_jtag_line_that_cannot_be_put_back_after_a_load_is_an_error_and_its_test_is_not_run(tmp_path):
    run = JtagPins([("pinctrl set 17", (1, "no such pin"))], flash=b"\0" * NETV2.flash_region["a7-35"])
    report = _check(NETV2, tmp_path, _netv2_found("0x0362d093"), run)
    uart = next(t for t in report["tests"] if t["test"] == "uart")
    assert uart["result"] == "error" and "could not put GPIO17 back to ip" in uart["reason"]
    assert not [c for c in run.calls if any(a.endswith("test_uart.py") for a in c)]
    assert "could not put GPIO17 back to ip" in report["flash_error"]


@pytest.mark.parametrize(("load", "said"), [
    ((1, "Error: no device found\n"), "openocd failed (exit 1): Error: no device found"),
    (core.Problem("fail", "openocd did not finish within 300 s"), "openocd did not finish within 300 s"),
])  # fmt: skip
def test_a_load_that_failed_and_left_a_line_driven_says_both(tmp_path, load, said):
    run = JtagPins([("pinctrl set 17", (1, "no such pin")), ("pld load", load)])
    report = _check(NETV2, tmp_path, _netv2_found("0x0362d093"), run)
    uart = next(t for t in report["tests"] if t["test"] == "uart")
    assert uart["result"] == "error"
    assert uart["reason"] == f"{said}; after it: could not put GPIO17 back to ip: no such pin"


def test_a_load_that_did_not_configure_and_left_a_line_driven_says_both(tmp_path):
    run = JtagPins([("pinctrl set 17", (1, "no such pin")), (".bit", (0, NOT_LOADED))])
    report = NETV2.check(_host(NETV2, PI5, None), _netv2_found("0x0362d093"),
                         {"images": _install(tmp_path, NETV2)}, runner=run)  # fmt: skip
    uart = next(t for t in report["tests"] if t["test"] == "uart")
    assert "done 0" in uart["reason"] and "could not put GPIO17 back" in uart["reason"]


def test_a_failed_flash_readback_that_left_a_line_driven_says_both(tmp_path):
    run = JtagPins([("pinctrl set 17", (1, "no such pin")), ("--dump-flash", (1, "unable to open spiOverJtag\n"))])
    said = _check(NETV2, tmp_path, _netv2_found("0x0362d093"), run)["flash_error"]
    assert "openFPGALoader failed (exit 1): unable to open spiOverJtag" in said and "could not put GPIO17" in said


def test_a_load_by_hand_puts_the_jtag_lines_back_too(monkeypatch, capsys):
    run = JtagPins()
    monkeypatch.setattr(debug, "run_command", run)
    seen = []

    class Load(subprocess.Popen):
        def __init__(self, argv, **kw):
            run(argv, None)
            seen.append(set(run.driven))
            super().__init__(["echo", "ok"], **kw)

    monkeypatch.setattr(debug.subprocess, "Popen", Load)
    assert debug._load(NETV2, ["openocd", "-c", "x"]) == 0
    assert seen == [JtagPins.OUTPUTS] and not run.driven
    run.answers.append(("pinctrl set 27", (1, "no such pin")))
    assert debug._load(NETV2, ["openocd", "-c", "x"]) == 1
    assert "could not put GPIO27 back to ip" in capsys.readouterr().out


def test_a_load_by_hand_with_no_loader_still_says_a_line_was_not_put_back(monkeypatch, capsys):
    monkeypatch.setattr(debug, "run_command", JtagPins([("pinctrl set 27", (1, "no such pin"))]))
    assert debug._load(NETV2, ["no-such-loader-here"]) == 127
    out = capsys.readouterr().out
    assert "no-such-loader-here is not installed" in out and "could not put GPIO27 back to ip" in out


def test_an_unknown_part_on_the_chain_is_an_error():
    with pytest.raises(core.Problem, match="0x13636093"):
        NETV2.probe(_host(NETV2), runner=Runner([("init", (0, "tap/device found: 0x13636093"))]))


NETV2_PCIE = {"bdf": "0001:01:00.0", "vendor": 0x10EE, "device": 0x7011, "subsystem_vendor": 0, "subsystem_device": 0}
NVME = {**NETV2_PCIE, "vendor": 0x144D, "device": 0xA808}


def _on_pcie(monkeypatch, *devices):
    monkeypatch.setattr(netv2, "pci_devices", lambda: list(devices))


def _reconfigures(argv):
    """openFPGALoader replaces the design also to reach the flash; its scan and its DNA read do not."""
    if argv[0] == "openocd":
        return "pld load" in argv[-1]
    return argv[0] == "openFPGALoader" and not {"--detect", "--read-dna"} & set(argv)


def test_a_netv2_on_the_pis_pcie_is_not_reloaded_under_it(tmp_path, monkeypatch):
    """#299: the endpoint would vanish from the bus, which the PCIe root of a Pi 5 does not survive."""
    _on_pcie(monkeypatch, NETV2_PCIE)
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-100"])
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    assert report["result"] == "error" and "0001:01:00.0 (10ee:7011)" in report["reason"]
    assert run.calls and not [c for c in run.calls if _reconfigures(c)]
    assert [t["result"] for t in report["tests"] if t["test"] == "jtag"] == ["pass"]
    assert [c for c in run.calls if "--read-dna" in c]  # what reconfigures nothing is still read


def test_another_card_on_the_pis_pcie_does_not_matter_to_a_netv2(tmp_path, monkeypatch):
    _on_pcie(monkeypatch, NVME)
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-100"])
    assert _passed_what_it_has(_check(NETV2, tmp_path, _netv2_found("0x13631093"), run))
    assert [c for c in run.calls if _reconfigures(c)]


def test_a_load_by_hand_does_not_reload_a_netv2_on_pcie_either(monkeypatch):
    _on_pcie(monkeypatch, NETV2_PCIE)
    monkeypatch.setattr(debug, "_live_load", lambda argv, said: pytest.fail("it was loaded"))
    monkeypatch.setattr(debug, "run_command", Runner())
    with pytest.raises(core.Problem, match="PCIe bus"):
        debug._load(NETV2, ["openFPGALoader", "x.bit"])


@pytest.mark.parametrize(("serial0", "port"), [
    ("ttyS0", "/dev/ttyS0"),  # a Pi 3 or 4 whose Bluetooth has the other UART, /dev/ttyAMA0
    ("ttyAMA0", "/dev/ttyAMA0"),  # the same, with Bluetooth off
    ("ttyAMA10", "/dev/ttyAMA0"),  # a Pi 5: serial0 is its debug connector
    (None, "/dev/ttyAMA0"),
])  # fmt: skip
def test_the_netv2s_uart_is_the_one_on_the_pis_header(tmp_path, monkeypatch, serial0, port):
    if serial0:
        (tmp_path / serial0).touch()
        (tmp_path / "serial0").symlink_to(serial0)
    monkeypatch.setattr(core, "SERIAL0", tmp_path / "serial0", raising=False)
    assert NETV2.facts()["port"] == port
    assert NETV2.facts("/dev/ttyUSB0")["port"] == "/dev/ttyUSB0"  # what --port says goes


def test_the_peripheral_base_is_read_from_the_device_tree(tmp_path):
    pi3, pi4 = tmp_path / "pi3", tmp_path / "pi4"
    pi3.write_bytes(struct.pack(">6I", 0x7E000000, 0x3F000000, 0x01000000, 0x40000000, 0x40000000, 0x1000))
    pi4.write_bytes(struct.pack(">8I", 0x7E000000, 0, 0xFE000000, 0x01800000, 0x7C000000, 0, 0xFC000000, 0x2000000))
    assert core.peripheral_base(pi3) == 0x3F000000
    assert core.peripheral_base(pi4) == 0xFE000000


# -- checks ------------------------------------------------------------------------------------------------


def _check(board, tmp_path, found, run, **options):
    return board.check(_host(board), found, {"images": _install(tmp_path, board, options.pop("corrupt", None)),
                                             **options}, runner=run)  # fmt: skip


def _passed_what_it_has(report):
    """The board passed every test its check runs. With checks.UNTESTED_FAILS (Tim, coord-64, 16 Oct 2026: "Fail
    until tested") a board with a planned test that has no boot-check test yet fails for that alone, saying so."""
    untested = {t: why for t, why in report.get("not_run", {}).items() if why.startswith(NO_TEST_YET.split("{")[0])}
    if not untested:
        return report["result"] == "pass"
    return report["result"] == "fail" and report["reason"] == "; ".join(
        f"{t} not run: {why}" for t, why in untested.items()
    )


ARTY_FOUND = {"variant": "a7-35", "usb": "1-1", "serial": "210319B"}


def _netv2_found(code):
    """The NeTV2 as finding it on a Pi 3 reports it: its OpenOCD scan answered `code`."""
    (found,) = NETV2.probe(_host(NETV2), runner=Runner([("init; exit", (0, f"tap/device found: {code}"))]))
    return found


def test_an_arty_that_passes_loads_each_test_runs_it_and_records_its_flash(tmp_path):
    flash = b"\x5a" * ARTY.flash_region["a7-35"]
    run = Runner([("test_spiflash.py", (0, "JEDEC ID: 0x20 0xBA 0x18\nRESULT: PASS"))], flash=flash)
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "pass", report
    assert [t["test"] for t in report["tests"]] == ["jtag", "uart", "ddr", "flash", "ethernet", "wiring"]
    images = tmp_path / "images"
    assert run.calls[0] == ["openFPGALoader", "-b", "arty", "--detect", "--verbose-level", "2"]
    assert run.calls[1] == ["openFPGALoader", "-b", "arty", "--read-dna"]  # same cable, before anything loads
    # the flash's identity, through the bridge, before any design is loaded
    assert run.calls[2][:4] == ["openFPGALoader", "-b", "arty", "--flash-info-json"] and len(run.calls[2]) == 5
    assert run.calls[4] == ["openFPGALoader", "-b", "arty", str(images / "uart-test-arty/digilent_arty.bit")]
    assert run.calls[-1][:5] == ["openFPGALoader", "-b", "arty", "--dump-flash", "--file-size"]
    assert {k: v for k, v in report["jtag"].items() if k != "output"} == {
        "result": "pass", "idcode": "0x0362d093", "idcode_version": 0, "idcode_part_number": "0x362d",
        "idcode_manufacturer_id": "0x049", "idcode_manufacturer": "Xilinx", "idcode_device": "XC7A35T",
        "dna": DNA}  # fmt: skip
    sha = hashlib.sha256(flash).hexdigest()
    assert report["state"] == {"variant": "a7-35", "serial": "210319B", "idcode": "0x0362d093", "dna": DNA,
                               "flash_jedec": "0x20ba18",
                               "flash": {"region_bytes": 0x220000, "sha256": sha}}  # fmt: skip


def test_an_arty_whose_jtag_answers_with_another_part_fails_and_says_which(tmp_path):
    run = Runner([("--detect", (0, _scan(0x13631093)))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "fail" and report["jtag"]["result"] == "fail"
    assert report["reason"].startswith(
        "jtag fail: the JTAG IDCODE 0x13631093 is an XC7A100T, not the a7-35's XC7A35T (IDCODE 0x0362d093, any version)"
    )
    assert report["state"]["idcode"] == "0x13631093"


def test_an_arty_whose_jtag_chain_is_empty_fails_and_an_arty_of_another_version_passes(tmp_path):
    scan = (1, "Raw IDCODE:\n- 0 -> 0xffffffff\nJTAG init failed: no device found\n")
    run = Runner([("--detect", scan)], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "fail"
    assert report["jtag"]["reason"] == "no device on the JTAG chain; openFPGALoader exited 1 reading the IDCODE"
    run = Runner([("--detect", (0, _scan(0x2362D093)))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "pass" and (report["jtag"]["idcode"], report["jtag"]["idcode_version"]) == (
        "0x2362d093",
        2,
    )


def test_an_arty_scan_without_the_raw_idcodes_says_so_not_that_the_chain_is_empty(tmp_path):
    part_table = "found 1 devices\nindex 0:\n\tidcode 0x362d093\n\tmanufacturer xilinx\n\tfamily artix a7 35t\n"
    run = Runner([("--detect", (0, part_table))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "fail"
    assert report["jtag"]["reason"] == "openFPGALoader printed no raw IDCODE scan (needs --verbose-level 2 output)"
    run = Runner([("--detect", (0, "found 0 devices\n"))], flash=b"\0" * ARTY.flash_region["a7-35"])
    assert _check(ARTY, tmp_path, ARTY_FOUND, run)["jtag"]["reason"] == "no device on the JTAG chain"


def test_an_arty_scan_that_fails_before_scanning_says_the_tool_failed_and_why(tmp_path):
    text = "write to ftdi failed\nunable to open ftdi device: -3 (device not found)\n\n"
    run = Runner([("--detect", (1, text))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "fail" and report["jtag"]["reason"] == (
        "openFPGALoader failed (exit 1) before scanning the JTAG chain: "
        "unable to open ftdi device: -3 (device not found)"
    )
    assert report["jtag"]["output"] == ["write to ftdi failed", "unable to open ftdi device: -3 (device not found)"]
    run = Runner([("--detect", (1, ""))], flash=b"\0" * ARTY.flash_region["a7-35"])
    reason = _check(ARTY, tmp_path, ARTY_FOUND, run)["jtag"]["reason"]
    assert reason == "openFPGALoader failed (exit 1) before scanning the JTAG chain: no output"


def test_an_arty_scan_that_exits_non_zero_fails_even_with_the_right_idcode(tmp_path):
    run = Runner([("--detect", (2, ARTY_SCAN))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "fail" and report["jtag"]["result"] == "fail"
    assert report["jtag"]["reason"] == "openFPGALoader exited 2 reading the IDCODE"
    assert report["jtag"]["idcode_device"] == "XC7A35T"  # still decoded, for the report


def test_an_arty_of_the_wrong_part_whose_scan_exits_non_zero_gives_both_faults(tmp_path):
    run = Runner([("--detect", (1, _scan(0x13631093)))], flash=b"\0" * ARTY.flash_region["a7-35"])
    reason = _check(ARTY, tmp_path, ARTY_FOUND, run)["jtag"]["reason"]
    assert reason.startswith("the JTAG IDCODE 0x13631093 is an XC7A100T") and reason.endswith(
        "; openFPGALoader exited 1 reading the IDCODE"
    )


@pytest.mark.parametrize(
    ("model", "needle", "text", "tool"),
    [
        (PI3, "init; exit", "Info : JTAG tap: xc7.tap tap/device found: 0x03631093 (mfg: 0x049 (Xilinx))", "openocd"),
        (PI5, "--detect", _scan(0x03631093), "openFPGALoader"),
    ],
    ids=["openocd-pi3", "rp1pio-pi5"],
)
def test_a_netv2_whose_finding_scan_exits_non_zero_fails_even_with_the_right_idcode(tmp_path, model, needle, text,
                                                                                    tool):  # fmt: skip
    host = _host(NETV2, model, None if model == PI5 else 0x3F000000)
    for rc in (0, 2):
        (found,) = NETV2.probe(host, runner=Runner([(needle, (rc, text))]))
        run = Runner(flash=b"\0" * NETV2.flash_region["a7-100"])
        report = NETV2.check(host, found, {"images": _install(tmp_path, NETV2)}, runner=run)
        assert not any(needle in " ".join(c) for c in run.calls)  # the check does not scan again
        assert report["jtag"]["idcode_device"] == "XC7A100T"
        if rc == 0:
            assert _passed_what_it_has(report) and report["jtag"]["result"] == "pass", report
        else:
            assert report["result"] == "fail" and report["jtag"]["result"] == "fail"
            assert report["jtag"]["reason"] == f"{tool} exited 2 reading the IDCODE"


def _openocd_chain(*codes):
    return "\n".join(f"Info : JTAG tap: xc7.tap{i} tap/device found: {c:#010x}" for i, c in enumerate(codes))


@pytest.mark.parametrize(
    ("model", "needle", "chain", "tool"),
    [(PI3, "init; exit", _openocd_chain, "openocd"), (PI5, "--detect", _scan, "openFPGALoader")],
    ids=["openocd-pi3", "rp1pio-pi5"],
)
def test_a_netv2_on_a_jtag_chain_of_two_devices_fails_as_the_other_boards_do(tmp_path, model, needle, chain, tool):
    """Finding the board takes the NeTV2 part from the chain; the JTAG check still counts every device on it."""
    host = _host(NETV2, model, None if model == PI5 else 0x3F000000)
    for codes, want in [((0x13631093, 0x0362D093), "a7-100"), ((0x0362D093, 0x13631093), "a7-35")]:
        (found,) = NETV2.probe(host, runner=Runner([(needle, (0, chain(*codes)))]))
        assert found["variant"] == want and found["idcodes"] == [f"{c:#010x}" for c in codes]
        run = Runner(flash=b"\0" * NETV2.flash_region[want])
        report = NETV2.check(host, found, {"images": _install(tmp_path, NETV2)}, runner=run)
        listed = ", ".join(f"{c:#010x}" for c in codes)
        assert report["result"] == "fail" and report["jtag"]["result"] == "fail", report
        assert report["jtag"]["reason"] == f"the JTAG chain has 2 devices ({listed}), not one"
        assert report["jtag"]["idcode"] == listed
    (found,) = NETV2.probe(host, runner=Runner([(needle, (0, chain(0x13631093)))]))
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-100"])
    report = NETV2.check(host, found, {"images": _install(tmp_path, NETV2)}, runner=run)
    assert _passed_what_it_has(report) and report["jtag"]["result"] == "pass", report
    assert (report["jtag"]["idcode"], found["idcode_scan"]["tool"]) == ("0x13631093", tool)


def test_a_netv2_configured_as_the_other_variant_fails_on_its_idcode(tmp_path):
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-100"])
    report = _check(NETV2, tmp_path, {**_netv2_found("0x13631093"), "variant": "a7-35"}, run, variant="a7-100")
    assert report["jtag"]["result"] == "pass" and report["jtag"]["idcode_device"] == "XC7A100T"
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run, variant="a7-35")
    assert report["jtag"]["result"] == "fail" and "is an XC7A100T, not the a7-35's XC7A35T" in report["reason"]


def test_a_failing_test_fails_the_check_and_keeps_its_output(tmp_path):
    run = Runner([("test_ddr.py", (1, "Memtest KO\nRESULT: FAIL"))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "fail" and "ddr fail" in report["reason"]
    ddr = report["tests"][2]  # after jtag and uart
    assert ddr["output"][-1] == "RESULT: FAIL" and report["tests"][3]["result"] == "pass"


def test_a_load_that_exits_0_but_ends_done_0_did_not_load(tmp_path):
    """openFPGALoader exits 0 when the FPGA did not configure; its `done 0` line says so (#300)."""
    run = Runner([("uart-test-arty", (0, NOT_LOADED))], flash=b"\0" * ARTY.flash_region["a7-35"])
    uart = _check(ARTY, tmp_path, ARTY_FOUND, run)["tests"][1]  # after jtag
    assert uart["result"] == "fail" and "did not configure" in uart["reason"] and "done 0" in uart["reason"]
    assert not any(c[1].endswith("test_uart.py") for c in run.calls if len(c) > 1)  # its test is not run


def test_a_load_with_no_done_line_is_not_taken_as_loaded(tmp_path):
    run = Runner([("uart-test-arty", (0, "Load SRAM: [====] 100.00%\n"))], flash=b"\0" * ARTY.flash_region["a7-35"])
    uart = _check(ARTY, tmp_path, ARTY_FOUND, run)["tests"][1]  # after jtag
    assert uart["result"] == "fail" and "no 'done' line" in uart["reason"]


def test_only_a_jtag_load_by_openfpgaloader_is_judged_by_its_done_line():
    assert ARTY.load_failure(["openFPGALoader", "-b", "arty", "x.bit"], LOADED) is None
    assert "done 0" in ARTY.load_failure(["openFPGALoader", "-b", "arty", "x.bit"], NOT_LOADED)
    # the NeTV2 on a Pi 3/4 loads with OpenOCD, which prints no such line; the Fomu and TT boards load no 7-series
    assert NETV2.load_failure(["openocd", "-c", "init; pld load 0 x.bit; exit"], "ok") is None
    assert NETV2.load_failure(["openFPGALoader", "-c", "rp1pio", "x.bit"], NOT_LOADED) is not None
    assert FOMU.load_failure(["openFPGALoader", "x.bin"], "ok") is None


def test_a_tt_fpga_load_counts_only_when_openfpgaloader_said_it_finished():
    load = [*TT_LOAD, "-d", "/dev/ttyACM0", "x.bin"]
    assert TT.load_failure(load, "Writing: 100.00%\n" + TT_LOADED) is None
    assert TT.load_failure(load, "Writing: 100.00%\n") == (
        "openFPGALoader exited 0 but did not say 'SRAM programming complete'"
    )


def test_a_tt_fpga_check_fails_a_load_that_exits_0_without_saying_it_finished(tmp_path, monkeypatch):
    _installed(monkeypatch)
    pin_id = "pmod-pin-id-tt-fpga/tt_fpga_platform.bin"
    run = Runner([(pin_id, (0, "Writing: 100.00%\n")), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    wiring = next(t for t in report["tests"] if t["test"] == "wiring")
    assert wiring["result"] == "fail" and wiring["reason"] == (
        "loading it failed: openFPGALoader exited 0 but did not say 'SRAM programming complete'"
    )
    assert not any("identify_pmod_pins.py" in " ".join(c) for c in run.calls)  # nothing reads a design not loaded


@pytest.mark.parametrize("says, rc, verdict", [
    ("Writing: 100.00%\nSRAM programming complete\n", 0, None),
    ("Writing: 100.00%\n", 0, "loading it failed: openFPGALoader exited 0 but did not say"),
])  # fmt: skip
def test_the_debug_tools_judge_a_load_as_the_check_does(tmp_path, monkeypatch, capsys, says, rc, verdict):
    (tmp_path / "said.txt").write_text(says)
    fake = tmp_path / "openFPGALoader"
    fake.write_text(f"#!/bin/sh\ncat {tmp_path / 'said.txt'}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert debug._load(TT, ["openFPGALoader", "-b", "tt_fpga", "-d", "/dev/ttyACM0", "x.bin"]) == (1 if verdict else rc)
    shown = capsys.readouterr().out
    assert "Writing: 100.00%" in shown and ((verdict in shown) if verdict else "loading it failed" not in shown)


def test_the_debug_tools_say_a_missing_loader_is_not_installed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert debug._load(TT, ["openFPGALoader", "x.bin"]) == 127
    assert "openFPGALoader is not installed" in capsys.readouterr().out


def test_only_the_tests_asked_for_run(tmp_path):
    run = Runner(flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run, tests=["ddr"])
    assert [t["test"] for t in report["tests"]] == ["jtag", "ddr"]  # the IDCODE and DNA are read on every check


def test_a_test_the_board_does_not_have_is_an_error_not_a_crash(tmp_path):
    run = Runner(flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run, tests=["uart", "nope"])
    assert report["result"] == "error" and "has no test nope" in report["reason"]
    assert run.calls == []  # nothing loaded


def test_a_load_that_fails_skips_that_test(tmp_path):
    run = Runner([("uart-test-arty", (1, "JTAG init failed"))], flash=b"\0" * ARTY.flash_region["a7-35"])
    uart = _check(ARTY, tmp_path, ARTY_FOUND, run)["tests"][1]  # after jtag
    assert uart["result"] == "fail" and "loading it failed" in uart["reason"]
    assert not any(c[1].endswith("test_uart.py") for c in run.calls if len(c) > 1)


def test_a_damaged_bitstream_is_never_loaded(tmp_path):
    run = Runner(flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run, corrupt="ddr-test-arty/digilent_arty.bit")
    assert report["tests"][2]["result"] == "error" and "does not match its manifest" in report["tests"][2]["reason"]
    assert not any("ddr-test-arty" in " ".join(c) for c in run.calls)


def test_a_flash_that_cannot_be_read_back_is_an_error(tmp_path):
    run = Runner([("--dump-flash", (1, "unable to open spiOverJtag"))])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "error" and "reading back the flash failed" in report["reason"]
    assert "flash" not in report["state"]  # so nothing is compared with a flash that was not read


def test_a_netv2_on_a_pi3_loads_with_openocd_and_frees_its_uart(tmp_path):
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-100"])
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    assert _passed_what_it_has(report), report
    loads = [c for c in run.calls if c[0] == "openocd"]
    assert f"pld load 0 {tmp_path}/images/uart-test-netv2-a7-100t/kosagi_netv2.bit" in loads[0][-1]
    assert ["systemctl", "stop", "serial-getty@ttyAMA0.service"] in run.calls
    (dump,) = [c for c in run.calls if "--dump-flash" in c]
    assert dump[:3] == ["openFPGALoader", "--cable", "libgpiod"] and "xc7a100tfgg484" in dump
    assert report["state"]["idcode"] == "0x13631093"


@pytest.mark.parametrize(("test", "script", "prefix"), [("uart", "test_uart.py", "UART"), ("ddr", "test_ddr.py", "DDR"),
                                                        ("flash", "test_spiflash.py", "SPIFLASH")])  # fmt: skip
@pytest.mark.parametrize(("board", "found"), [(NETV2, _netv2_found("0x0362d093")), (ARTY, ARTY_FOUND)])
def test_a_failed_test_gives_its_script_s_own_reason(tmp_path, board, found, test, script, prefix):
    said = f"FAIL: two\nRESULT: FAIL\n{prefix}: one; two\nRESULT_JSON {{}}"
    report = _check(board, tmp_path, found, Runner([(script, (1, said))]))
    entry = next(t for t in report["tests"] if t["test"] == test)
    assert entry["result"] == "fail" and entry["reason"] == "one; two"


# What a board's test may say. `listen` is not one any more (#86).
TEST_KEYS = {"artifact", "script", "args", "pre", "inputs", "needs", "verify", "says", "runner"}


def test_no_design_is_tested_by_what_it_prints_once_as_it_starts():
    """A test script is given its port only once the design is loaded, so it has to ask the design (#86): the Pi's own
    UART (the NeTV2's and the Fomu's) keeps nothing while it is closed."""
    for board in (ARTY, NETV2, FOMU, TT):
        assert {key for t in board.tests.values() for key in t} <= TEST_KEYS, board.name


def test_a_netv2_on_a_pi5_loads_with_rp1pio_and_muxes_its_uart(tmp_path):
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-35"])
    report = NETV2.check(_host(NETV2, PI5, None), {"variant": "a7-35"},
                         {"images": _install(tmp_path, NETV2)}, runner=run)  # fmt: skip
    assert _passed_what_it_has(report)
    assert run.calls[0][-3:] == ["--detect", "--verbose-level", "2"] and report["jtag"]["idcode_device"] == "XC7A35T"
    assert run.calls[2] == ["openFPGALoader", "-c", "rp1pio", "--pins", "27:22:4:17", "--read-dna"]
    assert report["jtag"]["dna"] == DNA
    assert ["pinctrl", "set", "14", "a4"] in run.calls
    assert any(c[:3] == ["openFPGALoader", "-c", "rp1pio"] and c[-1].endswith("kosagi_netv2.bit") for c in run.calls)


def test_the_tt_board_loads_and_tests_through_the_rp2350_bridge_and_does_not_read_flash(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([E6_SAYS_FPGA])
    report = _check(TT, tmp_path, TT_E6, run)
    assert _passed_what_it_has(report)
    # the TT site's bridge holds /dev/ttyACM0 (pi-sw2-p33, 2026-09-27): stopped for the tests, started after
    assert run.calls[:2] == [
        ["systemctl", "is-active", "--quiet", "fpgas-tt.service"],
        ["systemctl", "stop", "fpgas-tt.service"],
    ]
    assert run.calls[-1] == ["systemctl", "start", "--no-block", "fpgas-tt.service"]
    assert report["services_stopped"] == ["fpgas-tt.service"]
    # the pin-ID scan loads its design itself and runs first; the bridge loads the UART design, then the SPRAM
    # design, so the last test designs on the board have a single TX pin, not one driving every Pmod line
    # first of all the board's own word is judged (sdk), which loads nothing
    assert [t["test"] for t in report["tests"]] == ["sdk", "dip-switches", "wiring", "uart", "spram"]
    assert report["result"] == "pass" and "not_run" not in report and "bitstream" not in report["tests"][0]
    _dip, load, _display = [c for c in run.calls if c[:3] == TT_LOAD]
    assert load == [*TT_LOAD, "-d", "/dev/ttyACM0", load[5]]
    assert load[5].endswith("pmod-pin-id-tt-fpga/tt_fpga_platform.bin")
    bridged = [c for c in run.calls if "tt_test_wrapper.py" in " ".join(c)]
    assert [c[3].rsplit("/", 2)[-2] for c in bridged] == ["uart-test-tt-fpga", "spram-test-tt-fpga"]
    assert bridged[0][2] == "/dev/ttyACM0" and bridged[0][5].endswith("test_uart.py")
    # the SPRAM test (#343) runs through the bridge too, on the PTY the wrapper puts in place of the port
    assert bridged[1][2] == "/dev/ttyACM0" and bridged[1][5].endswith("test_spram.py")
    assert bridged[1][6:] == ["--port", "/dev/ttyACM0"]
    assert run.calls.index(load) < run.calls.index(bridged[0])
    assert report["state"] == {"variant": "tt-fpga", "serial": "E6"}
    assert report["flash_note"].startswith("none: nothing on the demo board is read back")


def test_a_stopped_bridge_is_left_stopped_and_a_failed_test_still_restarts_a_running_one(tmp_path, monkeypatch):
    _installed(monkeypatch)
    idle = Runner([("is-active", (3, "inactive")), E6_SAYS_FPGA])
    report = _check(TT, tmp_path, TT_E6, idle)
    assert not any(c[:2] == ["systemctl", "stop"] or c[:2] == ["systemctl", "start"] for c in idle.calls)
    assert "services_stopped" not in report
    failing = Runner([("tt_test_wrapper.py", (1, "could not enter raw repl")), E6_SAYS_FPGA])
    report = _check(TT, tmp_path, TT_E6, failing)
    assert report["result"] == "fail" and failing.calls[-1] == ["systemctl", "start", "--no-block", "fpgas-tt.service"]


def test_a_check_told_to_leave_the_start_to_its_caller_only_says_what_it_stopped(tmp_path, monkeypatch):
    _installed(monkeypatch)
    later = []
    run = Runner([E6_SAYS_FPGA])
    report = _check(TT, tmp_path, TT_E6, run, restart_later=later)
    assert later == ["fpgas-tt.service"] and report["services_stopped"] == ["fpgas-tt.service"]
    assert ["systemctl", "stop", "fpgas-tt.service"] in run.calls
    assert not any(c[:2] == ["systemctl", "start"] for c in run.calls)  # runner.run starts it, after the report


def test_a_bridge_that_will_not_stop_or_restart_makes_the_check_an_error(tmp_path, monkeypatch):
    _installed(monkeypatch)
    stuck = Runner([("systemctl stop", (1, "Failed to stop fpgas-tt.service: Access denied"))])
    report = _check(TT, tmp_path, TT_E6, stuck)
    assert report["result"] == "error" and "fpgas-tt.service would not stop" in report["reason"]
    assert not any(c[:2] == ["systemctl", "start"] for c in stuck.calls)  # it was never stopped
    gone = Runner([("systemctl start", (5, "Unit fpgas-tt.service not found.")), E6_SAYS_FPGA])
    report = _check(TT, tmp_path, TT_E6, gone)
    assert report["result"] == "error" and "fpgas-tt.service was not started again" in report["reason"]
    assert report["services_failed"] == ["fpgas-tt.service was not started again: Unit fpgas-tt.service not found."]


# -- the TT FPGA's identity, from rpi-hwid ---------------------------------------------------------------------

# As finding it gives it: no variant. The board says which Tiny Tapeout board it is (#124).
TT_FOUND = {"variant": None, "usb": "1-2", "serial": "E661", "usb_id": "2e8a:0005"}
TT_E6 = {**TT_FOUND, "serial": "E6"}
RPI_HWID_TT = ["/usr/bin/rpi-hwid", "tinytapeout", "--json", "--no-stop-service"]
SDK_START = "tt_sdk_start.py"
MAIN_PY = "tt_main_py.py"
# A board as rpi-hwid's tinytapeout_verdict() describes it (src/rpi_hwid/tinytapeout.py, origin/main 310cd23):
# the TT FPGA demo board, SDK 3.1.0, whose ROM says "FPGA", so chip fpga and no shuttle.
TT_BOARD = {
    "kind": "tinytapeout", "usb": "1-2", "usb_serial": "E661", "tty": "/dev/ttyACM0", "shuttle": None,
    "chip": "fpga", "repo": None, "commit": None, "demoboard": "TTDBv3 [3.2]", "demoboard_version": None,
    "sdk": "v3.1.0", "machine": "Raspberry Pi Pico2 with RP2350", "mcu": "RP2350", "chip_url": None,
    "how": "Tiny Tapeout SDK v3.1.0 on Raspberry Pi Pico2 with RP2350 (USB 1-2); chip ROM shuttle=FPGA",
}  # fmt: skip
TT_FIELDS = {"mcu": "RP2350", "shuttle": None, "chip": "fpga", "repo": None, "commit": None,
             "demoboard": "TTDBv3 [3.2]", "demoboard_version": None, "sdk": "v3.1.0"}  # fmt: skip


def _rpi_hwid(*boards, rc=0, stderr=""):
    """`rpi-hwid tinytapeout --json`'s answer: its document (indent 1), then whatever it said on stderr."""
    doc = {"usb": [], "repl": {}, "boards": list(boards), "summary": []}
    return "tinytapeout", (rc, json.dumps(doc, indent=1) + "\n" + stderr)


def _installed(monkeypatch):
    monkeypatch.setattr(tt_fpga, "which", lambda name: "/usr/bin/" + name)


E6_SAYS_FPGA = _rpi_hwid({**TT_BOARD, "usb_serial": "E6"})  # what the board with serial E6 answers rpi-hwid


def _nothing_loaded(report, run):
    """No test that loads a design ran and no design went to the board: neither loader was called."""
    return not any("bitstream" in t for t in report["tests"]) and not any(
        c[:3] == TT_LOAD or "tt_test_wrapper.py" in " ".join(c) for c in run.calls)  # fmt: skip


def _restarted_last(run):
    stop = run.calls.index(["systemctl", "stop", "fpgas-tt.service"])
    return stop < len(run.calls) - 1 and run.calls[-1] == ["systemctl", "start", "--no-block", "fpgas-tt.service"]


def test_rpi_hwid_reads_the_tt_board_while_the_check_holds_its_port_and_before_any_test(tmp_path, monkeypatch):
    _installed(monkeypatch)
    events = []
    run = Runner([_rpi_hwid({**TT_BOARD, "usb_serial": "OTHER", "mcu": "RP2040"}, TT_BOARD,
                            stderr="warning: something\n")])  # fmt: skip
    report = _check(TT, tmp_path, TT_FOUND, run, event=lambda stage, d: events.append((stage, d)))
    assert _passed_what_it_has(report)
    # after fpgas-tt.service is stopped, the board's main.py is checked, its SDK is started, and then rpi-hwid
    # asks it who it is, all before the first design is loaded; the service is started again at the end
    assert run.calls[2][1].endswith(MAIN_PY) and run.calls[2][2] == "/dev/ttyACM0"
    assert run.calls[3][1].endswith(SDK_START) and run.calls[3][2] == "/dev/ttyACM0"
    assert run.calls[4] == RPI_HWID_TT and _restarted_last(run)
    assert sum(SDK_START in " ".join(c) for c in run.calls) == 1
    assert sum(MAIN_PY in " ".join(c) for c in run.calls) == 1
    assert all("rpi-hwid" not in " ".join(c) for c in run.calls[5:])  # once
    assert report["identity"] == {"board": "tt", "kind": "tt", "variant": "tt-fpga", "serial": "E661", "usb": "1-2",
                                  "usb_serial": "E661", **TT_FIELDS}  # fmt: skip
    stage, details = events[0]
    assert stage == "fpga-board-identified" and details == identity.details(report["identity"])
    shown = (details["mcu"], details["chip"], details["shuttle"], details["usb_serial"])
    assert shown == ("RP2350", "fpga", "-", "E661")  # None: read, and there is none
    assert report["state"] == {"variant": "tt-fpga", "serial": "E661"}  # what `changed` compares is unchanged


def test_a_board_whose_sdk_does_not_start_is_an_error_and_is_not_asked_who_it_is(tmp_path, monkeypatch):
    """The board's main.py was replaced (issue #117): no `tt`, so rpi-hwid would have nothing to read."""
    _installed(monkeypatch)
    said = (
        "  board: TT FPGA board ready\nSDK_START: FAIL: main.py ran to the prompt without starting the "
        "Tiny Tapeout SDK: it is not the SDK's (see \"The SDK's main.py\" in docs/hardware/tt-fpga.md)\n"
    )
    run = Runner([(SDK_START, (1, said)), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "error" and _restarted_last(run)
    assert not any("rpi-hwid" in " ".join(c) for c in run.calls)
    why = report["identity"]["tinytapeout_error"]
    assert why.startswith("the Tiny Tapeout SDK did not start on the demo board: SDK_START: FAIL: main.py ran")
    assert "docs/hardware/tt-fpga.md" in why and why in report["reason"]
    # a board that did not say what it is is not tested: no FPGA design goes to it
    assert _nothing_loaded(report, run) and report["variant"] is None and tt_fpga.NOT_SAID in report["reason"]


def test_a_board_whose_main_py_a_visitor_changed_is_an_error_with_that_reason(tmp_path, monkeypatch):
    """Visitors have the board's Python prompt (Tim, 2026-10-05: it stays), so the check reads main.py's hash."""
    _installed(monkeypatch)
    said = (
        "MAIN_PY: FAIL: the board's main.py is not SDK 3.1.0's own (its SHA-256 is 00ff): "
        'see "The SDK\'s main.py" in docs/hardware/tt-fpga.md\n'
    )
    run = Runner([(MAIN_PY, (1, said)), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "error" and _restarted_last(run)
    assert not any(SDK_START in " ".join(c) or "rpi-hwid" in " ".join(c) for c in run.calls)
    why = report["identity"]["tinytapeout_error"]
    assert why.startswith("the demo board's main.py is not known to be the SDK's own: MAIN_PY: FAIL: the board's")
    assert why in report["reason"]
    assert _nothing_loaded(report, run) and report["variant"] is None and tt_fpga.NOT_SAID in report["reason"]


def test_without_rpi_hwid_main_py_is_still_checked_but_the_sdk_is_not_started(tmp_path):
    run = Runner()
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert sum(MAIN_PY in " ".join(c) for c in run.calls) == 1
    assert not any(SDK_START in " ".join(c) for c in run.calls)
    assert report["result"] == "error" and "tinytapeout_note" in report["identity"]


def test_without_rpi_hwid_a_changed_main_py_is_still_an_error(tmp_path):
    run = Runner([(MAIN_PY, (1, "MAIN_PY: FAIL: the board's main.py is not SDK 3.1.0's own (its SHA-256 is 00ff)\n"))])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "error" and "is not SDK 3.1.0's own" in report["identity"]["tinytapeout_error"]
    assert "tinytapeout_note" not in report["identity"]


def test_a_main_py_check_that_could_not_run_is_an_error_and_nothing_is_loaded(tmp_path, monkeypatch):
    _installed(monkeypatch)
    calls = []

    def run(argv, timeout):
        calls.append([str(a) for a in argv])
        if MAIN_PY in " ".join(map(str, argv)):
            raise core.Problem("error", "tt_main_py.py did not finish within 90 s")
        return 0, ""

    report = _check(TT, tmp_path, TT_FOUND, run)
    why = report["identity"]["tinytapeout_error"]
    assert report["result"] == "error" and why.endswith(
        "it could not be checked: tt_main_py.py did not finish within 90 s"
    )
    assert report["tests"] == [] and not any(c[:3] == TT_LOAD for c in calls)


def test_a_field_rpi_hwid_left_out_stays_out_and_leaves_the_tt_identity_not_whole(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid({k: v for k, v in TT_BOARD.items() if k != "sdk"})])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert "sdk" not in report["identity"]  # not read: never null, which would be "read, and there is none"
    assert all(report["identity"][k] == v for k, v in TT_FIELDS.items() if k != "sdk")
    assert identify.missing(TT, report["identity"]) == [("sdk", "not read")]


def test_without_rpi_hwid_the_board_cannot_say_what_it_is_so_it_is_an_error_and_nothing_is_loaded(tmp_path):
    """Until #124 such a board passed as a tt-fpga it had never said it was."""
    run = Runner()
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "error" and report["variant"] is None and _nothing_loaded(report, run)
    assert report["reason"] == f"{tt_fpga.NOT_SAID}: {tt_fpga.NOT_INSTALLED}"
    assert not any("rpi-hwid" in " ".join(c) for c in run.calls) and _restarted_last(run)
    assert report["identity"] == {"board": "tt", "kind": "tt", "serial": "E661", "usb": "1-2",
                                  "usb_serial": "E661", "tinytapeout_note": tt_fpga.NOT_INSTALLED}  # fmt: skip
    assert tt_fpga.NOT_INSTALLED.startswith("not read: rpi-hwid is not installed")


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ((1, "Traceback (most recent call last):\nOSError: boom\n"), "exited 1: Traceback (most recent call"),
        (core.Problem("fail", "rpi-hwid did not finish within 60 s: "), "did not finish within 60 s"),
        ((0, "usage: rpi-hwid\n"), "no JSON document in its output"),
        ((0, "{not json\n"), "rpi-hwid tinytapeout --json --no-stop-service: "),
        ((0, '{"boards": "none"}\n'), "its document has no list of boards"),
        (_rpi_hwid()[1], "did not see the board with USB serial E661"),
        (_rpi_hwid({**TT_BOARD, "usb_serial": "OTHER"})[1], "did not see the board with USB serial E661"),
        (_rpi_hwid({"kind": "rp2-micropython", "usb_serial": "E661", "how": "MicroPython RP2; REPL: no answer"})[1],
         "not a Tiny Tapeout board: MicroPython RP2; REPL: no answer"),
        (_rpi_hwid({**TT_BOARD, "sdk": 3})[1], "not text: sdk=3"),
        # null in a field every TT FPGA board has is a read that failed, never "there is none"
        (_rpi_hwid({**TT_BOARD, "mcu": None})[1], ": rpi-hwid could not read mcu"),
        (_rpi_hwid({**TT_BOARD, "chip": None, "how": "chip ROM not cached on the board"})[1],
         ": rpi-hwid could not read chip"),
        (_rpi_hwid({**TT_BOARD, "demoboard": None})[1], ": rpi-hwid could not read demoboard"),
        (_rpi_hwid({**TT_BOARD, "sdk": None})[1], ": rpi-hwid could not read sdk"),
        (_rpi_hwid({**TT_BOARD, "mcu": None, "sdk": None})[1], ": rpi-hwid could not read mcu, sdk"),
        # an identity field is never present and empty, nullable or not
        (_rpi_hwid({**TT_BOARD, "sdk": ""})[1], ": empty: sdk"),
        (_rpi_hwid({**TT_BOARD, "repo": "", "commit": ""})[1], ": empty: repo, commit"),
    ],
)  # fmt: skip
def test_rpi_hwid_that_cannot_say_who_the_tt_board_is_makes_the_check_an_error(tmp_path, monkeypatch, answer, why):
    _installed(monkeypatch)
    run = Runner([("tinytapeout", answer)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    error = report["identity"]["tinytapeout_error"]
    assert why in error and error.startswith("rpi-hwid tinytapeout --json --no-stop-service")
    assert not set(TT_FIELDS) & set(report["identity"]) and report["identity"]["usb_serial"] == "E661"
    assert report["result"] == "error" and f"tinytapeout_error: {error}" in report["reason"]
    assert _nothing_loaded(report, run) and report["variant"] is None and "variant" not in report["identity"]
    assert _restarted_last(run)


def test_rpi_hwid_runs_even_when_the_bridge_would_not_stop_and_a_failing_read_still_restarts_it(tmp_path,
                                                                                              monkeypatch):  # fmt: skip
    _installed(monkeypatch)
    held = "REPL: fpgas-tt.service holds /dev/ttyACM0 and --no-stop-service was given"
    stuck = Runner([("systemctl stop", (1, "Access denied")),
                    _rpi_hwid({"kind": "rp2-micropython", "usb_serial": "E661", "how": held})])  # fmt: skip
    report = _check(TT, tmp_path, TT_FOUND, stuck)
    assert report["result"] == "error" and "would not stop" in report["reason"]
    assert "--no-stop-service was given" in report["identity"]["tinytapeout_error"]
    assert not any(c[:2] == ["systemctl", "start"] for c in stuck.calls)  # never stopped, so never started
    crashing = Runner([("tinytapeout", core.Problem("error", "rpi-hwid is not installed"))])
    report = _check(TT, tmp_path, TT_FOUND, crashing)
    assert report["result"] == "error" and _restarted_last(crashing)


def test_the_tt_board_has_usb_serial_whenever_it_has_a_usb_serial():
    assert identity.base("tt", "tt", TT_FOUND)["usb_serial"] == "E661"
    assert "usb_serial" not in identity.base("tt", "tt", {"variant": "tt-fpga", "usb": "1-2"})
    assert "usb_serial" not in identity.base("arty", "arty", ARTY_FOUND)  # only a Tiny Tapeout board's
    assert TT.port_facts(_host(TT), {"variant": "tt-fpga"}, Runner()) == {}  # nothing to match rpi-hwid's by


def test_only_an_acorn_claim_on_a_design_it_cannot_name_is_weak():
    assert all(ACORN.weak({"kind": k}) for k in ("litex-other", "vendor-xdma", "pcileech", "xilinx-xdma", "unknown"))
    assert not ACORN.weak({"kind": "fpgas-online"}) and not ACORN.weak({"kind": "sqrl-factory"})


# -- the Fomu EVT, through the Pi's header (#200) ---------------------------------------------------------------

FOMU_UID = "e4613c4813475c2a"
FOMU_READING = {"cdone_before": 1, "creset_before": 1, "cdone_in_reset": 0, "cdone_after": 1, "boot_seconds": 0.2,
                "flash": {"jedec": "ef7018", "uid": FOMU_UID, "status": ["00", "02", "00"], "busy_at_reset": False,
                          "busy_after_wait": False}}  # fmt: skip
FOBOOT_USB = {"vendor": "1209", "product": "5bf0", "serial": None, "path": "1-1.2"}


def _says(reading):
    """What fomu_header_id.py prints for `reading`."""
    return 0, "fomu-header: " + json.dumps(reading) + "\n"


@pytest.fixture
def fomu_usb(monkeypatch):
    """The Fomu module's view of USB: a list the test fills (foboot appears on it), and a clock the waits move. Each
    look gives the entries a new device number (devnum), as a device that enumerated again would have, unless the
    test gave an entry its own: so a foboot put in the list counts as back after each reset (#347)."""
    usb, now, looks = [], [0.0], [0]

    def devices():
        # each look is a new enumeration (a new device number), unless the test gave the entry its own devnum
        looks[0] += 1
        return [{**d, "devnum": d.get("devnum", str(looks[0]))} for d in usb]

    monkeypatch.setattr(fomu, "usb_devices", devices)
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    return usb


@pytest.mark.parametrize("reading, answer", [
    ({**FOMU_READING, "cdone_in_reset": 1, "flash": None}, None),  # CDONE stuck high: not a Fomu's (a NeTV2's TMS)
    (None, (2, "fomu-header-error: python3-libgpiod (the gpiod module) is not installed\n")),  # the header unread
])  # fmt: skip
def test_a_board_whose_header_did_not_pass_is_not_reset_again(tmp_path, fomu_usb, reading, answer):
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", answer or _says(reading))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    assert sum(1 for c in run.calls if c[-1].endswith("fomu_header_id.py")) == 1
    assert "foboot-after" not in [t["test"] for t in report["tests"]]


def test_a_closing_reset_that_cannot_be_done_is_an_error_not_a_crash(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", [_says(FOMU_READING), (2, "fomu-header-error: GPIO27 is busy\n")])])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    after = report["tests"][-1]
    assert after["test"] == "foboot-after" and after["result"] == "error" and report["result"] != "pass"
    assert "the closing reset could not be done" in after["reason"] and "GPIO27 is busy" in after["reason"]


def test_without_foboot_the_header_load_still_runs_and_the_board_is_reset_after_it(tmp_path, fomu_usb):
    """#367: the header load needs no USB, so it tells an FPGA that works from a USB path that does not. It leaves
    its design running, so the closing reset puts the iCE40 back on its flash's design, and says foboot is missing."""
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, ""))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    assert [(t["test"], t["result"]) for t in report["tests"] if t["test"] != "wiring"] == [
        ("header", "pass"), ("foboot", "fail"), ("header-load", "pass"), ("foboot-after", "fail")]  # fmt: skip
    assert report["not_run"]["uart"] == "it needs foboot to pass first" and report["result"] == "fail"
    (load,) = [i for i, c in enumerate(run.calls) if "openFPGALoader" in c]
    resets = [i for i, c in enumerate(run.calls) if c[-1].endswith("fomu_header_id.py")]
    assert len(resets) == 2 and resets[0] < load < resets[1]


def test_the_header_load_is_the_uart_design_over_the_header_proved_by_its_echo(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    entry = next(t for t in report["tests"] if t["test"] == "header-load")
    assert entry["result"] == "pass" and entry["bitstream"] == "uart-test-fomu/kosagi_fomu_evt.bin"
    load = next(i for i, c in enumerate(run.calls) if "fomu_evt_header" in c)
    assert run.calls[load][-1] == str(tmp_path / "images" / entry["bitstream"])
    # then the design is asked to answer, and the lines the loader drove are checked to be inputs again
    assert run.calls[load + 1][1].endswith("test_uart.py") and "fomu" in run.calls[load + 1]
    assert run.calls[load + 2] == ["pinctrl", "get", "8,9,10,11,17,24,25,27"]


def test_a_header_load_that_fails_is_its_own_result_and_the_dfu_tests_still_run(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    said = "iCE40 SPI load: CDONE stayed low after the image"
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("fomu_evt_header", (1, said))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    results = {t["test"]: t["result"] for t in report["tests"]}
    assert results["header-load"] == "fail" and results["uart"] == results["flash"] == "pass"
    entry = next(t for t in report["tests"] if t["test"] == "header-load")
    assert entry["reason"] == "loading it failed (exit 1)" and said in entry["output"]
    assert report["result"] == "fail"


@pytest.mark.parametrize("load, also", [((0, "ok"), None), ((1, "stopped"), "loading it failed (exit 1)")])
def test_a_header_line_left_driven_by_the_header_load_is_an_error(tmp_path, fomu_usb, load, also):
    """A line left driven would fight the iCE40 when it boots from its flash, so it is said, whatever the load did."""
    fomu_usb.append(FOBOOT_USB)
    inputs = "".join(f"{g}: ip    pd | lo // GPIO{g} = input\n" for g in (8, 9, 10, 11, 17, 24, 25, 27))
    driven = inputs.replace("9: ip ", "9: op ", 1)
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("fomu_evt_header", load),
                  ("pinctrl get 8,", [(0, inputs), (0, driven), (0, inputs)])])  # fmt: skip
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    entry = next(t for t in report["tests"] if t["test"] == "header-load")
    assert entry["result"] == "error" and "GPIO9 was left op, not an input" in entry["reason"]
    assert also is None or also in entry["reason"]
    assert report["result"] != "pass"


def test_the_header_load_by_name_needs_no_foboot_even_after_another_test(tmp_path, fomu_usb):
    """By name nothing resets the iCE40, and a load over the header needs no reset into foboot: openFPGALoader holds
    the iCE40 in reset itself, and stops if CDONE does not fall."""
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run, tests=["uart", "header-load"])
    assert [(t["test"], t["result"]) for t in report["tests"]] == [("uart", "pass"), ("header-load", "pass")]


def test_tests_asked_for_by_name_are_not_followed_by_a_closing_reset(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run, tests=["uart"])
    assert [t["test"] for t in report["tests"]] == ["uart"]  # the header is not known to be a Fomu's: no reset


def test_a_fomu_is_identified_by_its_flash_over_the_header_and_foboot_is_waited_for(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt", "cdone": "hi"}, run)
    assert report["result"] == "pass" and "not_run" not in report, report
    assert [t["test"] for t in report["tests"]] == ["header", "foboot", "header-load", "uart", "flash", "foboot-after"]
    assert report["identity"] == {
        "board": "fomu", "kind": "fomu", "variant": "evt", "usb": "1-1.2", "flash": "W25Q128JV",
        "flash_jedec": "0xef7018", "flash_size_bytes": 16777216, "flash_status": "0x00", "flash_uid": FOMU_UID,
        "flash_uid_bits": 64, "flash_uid_state": "read", "flash_uid_opcode": "0x4b", "flash_source": "header",
    }  # fmt: skip
    assert report["state"] == {"variant": "evt", "flash_jedec": "0xef7018", "flash_uid": FOMU_UID}
    assert report["found"]["header"] == FOMU_READING and report["found"]["foboot_seconds"] == 0.0
    # the header is read before anything is loaded, and its lines are then checked to be inputs
    header = next(i for i, c in enumerate(run.calls) if c[-1].endswith("fomu_header_id.py"))
    assert run.calls[header + 1] == ["pinctrl", "get", "8,9,10,11,17,24,25,27"]
    loads = [i for i, c in enumerate(run.calls) if "openFPGALoader" in c]
    assert len(loads) == 3 and header < loads[0]
    # #367: the first load goes over the header, the others over foboot's DFU
    assert run.calls[loads[0]][-4:-1] == ["openFPGALoader", "-b", "fomu_evt_header"]
    assert run.calls[loads[1]][:3] == ["openFPGALoader", "-b", "fomu"]
    # #342: a test design has no USB, so the iCE40 is reset back into foboot through the header before each DFU
    # load; and (#135) the check ends with that reset again, so foboot is on USB for the next user
    resets = [i for i, c in enumerate(run.calls) if c[-1].endswith("fomu_header_id.py")]
    assert len(resets) == 4 and loads[0] < resets[1] < loads[1] < resets[2] < loads[2] < resets[3]
    flash = run.calls[loads[2] + 1]
    assert flash[1].endswith("test_spiflash.py") and flash[flash.index("--board") + 1] == "fomu"
    after = report["tests"][-1]
    assert after["result"] == "pass" and "foboot (1209:5bf0) back on USB" in after["output"][0]


def test_a_reset_before_flash_that_does_not_bring_foboot_back_is_flashs_result_and_loads_nothing(tmp_path, monkeypatch):
    """#342: after the uart design (no USB) the reset back into foboot must work, or flash's DFU load has no device:
    flash then fails with the reset's reason, nothing is loaded for it, and the check still ends with its own reset."""
    # before the first reset, and its wait; before the reset after header-load, and its wait; then nothing came back
    looks = [[{**FOBOOT_USB, "devnum": "1"}], [{**FOBOOT_USB, "devnum": "2"}], [], [{**FOBOOT_USB, "devnum": "3"}]]
    monkeypatch.setattr(fomu, "usb_devices", lambda: looks.pop(0) if looks else [])
    now = [0.0]
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, ""))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    flash = next(t for t in report["tests"] if t["test"] == "flash")
    assert flash["result"] == "fail" and flash["bitstream"] == "spiflash-test-fomu/kosagi_fomu_evt.bin"
    assert flash["reason"].startswith("the reset back into foboot before it: foboot (1209:5bf0) did not come back")
    assert sum(1 for c in run.calls if "openFPGALoader" in c) == 2  # header-load's and uart's only
    assert report["result"] == "fail" and report["tests"][-1]["test"] == "foboot-after"


def test_a_second_test_asked_for_by_name_is_not_loaded_without_the_header_and_foboot(tmp_path, fomu_usb):
    """By name the fact tests do not run, so the header is not known to be a Fomu's and nothing resets it: the
    second design cannot be loaded over DFU, and that is said, not tried."""
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run, tests=["uart", "flash"])
    assert [(t["test"], t["result"]) for t in report["tests"]] == [("uart", "pass"), ("flash", "error")]
    assert "the reset back into foboot is done only once header and foboot have passed" in report["tests"][1]["reason"]
    # the header is read once, to find the Fomu, and never again to reset it
    assert sum(1 for c in run.calls if c[-1].endswith("fomu_header_id.py")) == 1
    assert sum(1 for c in run.calls if "openFPGALoader" in c) == 1


def test_the_fomu_flash_test_expects_the_evts_w25q128jv():
    """#342: the EVT's flash is a W25Q128JV (ef7018), as its header test reads; not an AT25SF161."""
    spec = importlib.util.spec_from_file_location("test_spiflash", host_tests.path("test_spiflash.py"))
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert "".join(f"{b:02x}" for b in script.BOARDS["fomu"]["jedec"]) == fomu.FLASH_JEDEC == "ef7018"


def test_foboot_not_back_after_the_closing_reset_fails_the_board_loud(tmp_path, monkeypatch):
    """#135: a Fomu left without foboot cannot be loaded by the next user; the check says so, not passes."""
    # before each reset and its wait (a new enumeration): at the start, before uart, before flash; nothing after the
    # closing reset
    looks = [[{**FOBOOT_USB, "devnum": "1"}], [{**FOBOOT_USB, "devnum": "2"}], [], [{**FOBOOT_USB, "devnum": "3"}],
             [], [{**FOBOOT_USB, "devnum": "4"}]]  # fmt: skip
    monkeypatch.setattr(fomu, "usb_devices", lambda: looks.pop(0) if looks else [])
    now = [0.0]
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, ""))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    after = report["tests"][-1]
    assert after["test"] == "foboot-after" and after["result"] == "fail"
    assert "did not come back on USB" in after["reason"] and report["result"] == "fail"
    assert all(t["result"] == "pass" for t in report["tests"][:-1])


def test_the_fomu_label_is_its_flash_unique_id_which_only_the_boot_check_reads():
    assert FOMU.label_fields == ("flash_uid",) and "flash" in FOMU.report_fields
    # --identify does not reset it: identify() reads nothing over the header
    run = Runner()
    FOMU.identify(_host(FOMU), {"variant": "evt", "cdone": "hi"}, {}, runner=run)
    assert run.calls == []


# `pinctrl get 17,25` as a Fomu EVT's host and a NeTV2's print it. GPIO17 is the NeTV2's TMS, pulled high by its FPGA;
# GPIO25 is not on its header, so there it is the Pi's own pull-down.
FOMU_LINES = "17: ip    -- | hi // GPIO17 = input\n25: ip    -- | hi // GPIO25 = input\n"
NETV2_LINES = "17: ip    -- | hi // GPIO17 = input\n25: ip    -- | lo // GPIO25 = input\n"


def test_finding_a_fomu_reads_two_lines_and_drives_nothing():
    run = Runner([("pinctrl get 17,25", (0, FOMU_LINES))])
    assert FOMU.probe(_host(FOMU), runner=run) == [{"variant": "evt", "cdone": "hi"}]
    assert run.calls == [["pinctrl", "get", "17,25"]]
    assert FOMU.probe(_host(FOMU, model="Generic x86"), runner=Runner()) == []


@pytest.mark.parametrize("lines", [
    FOMU_LINES.replace("hi // GPIO17", "lo // GPIO17"),
    FOMU_LINES.replace("17: ip", "17: op"),
    FOMU_LINES.replace("25: ip", "25: op"),
    FOMU_LINES.replace("hi", "lo"),
])  # fmt: skip
def test_a_header_with_either_line_low_or_driven_is_no_fomu(lines):
    assert FOMU.probe(_host(FOMU), runner=Runner([("pinctrl get 17,25", (0, lines))])) == []


def test_a_netv2_that_does_not_answer_on_jtag_is_not_taken_for_a_fomu_and_the_report_says_why():
    """#313: GPIO17 is the NeTV2's TMS, which idles high; GPIO25, the Fomu flash's /HOLD, is not on its header."""
    host = _host(FOMU)
    assert FOMU.probe(host, runner=Runner([("pinctrl get 17,25", (0, NETV2_LINES))])) == []
    assert host["not_taken"] == "GPIO17 is high as a Fomu's CDONE is, but GPIO25, its flash's /HOLD, is low"


@pytest.mark.parametrize(("line", "said"), [
    ("25: ip    pu | hi // GPIO25 = input\n", "is pulled high by the Pi itself, so it says nothing"),
    ("25: ip    pu | lo // GPIO25 = input\n", "is low"),
    ("25: op    -- | hi // GPIO25 = output\n", "is driven by the Pi"),
    ("25: ip    -- | -- // GPIO25 = input\n", "has no level pinctrl could read"),
])  # fmt: skip
def test_a_hold_line_that_is_not_the_boards_own_high_is_no_sign_of_a_fomu(line, said):
    """A NeTV2's header has no GPIO25: with the Pi's pull-up on, it reads high there too."""
    host = _host(FOMU, PI5, None)
    lines = "17: ip    pd | hi // GPIO17 = input\n" + line
    assert FOMU.probe(host, runner=Runner([("pinctrl get 17,25", (0, lines))])) == []
    assert host["not_taken"].endswith(f"GPIO25, its flash's /HOLD, {said}")


def test_a_fomu_is_found_against_the_pis_own_pull_downs():
    lines = FOMU_LINES.replace("--", "pd")
    assert FOMU.probe(_host(FOMU, PI5, None), runner=Runner([("pinctrl get 17,25", (0, lines))]))


@pytest.mark.parametrize("change, reason", [
    ({"cdone_in_reset": 1, "flash": None}, "CDONE stayed high with CRESET held low"),
    ({"cdone_before": 0, "cdone_in_reset": None, "cdone_after": None, "boot_seconds": None, "flash": None},
     "CDONE was low before the reset"),
    ({"flash": {**FOMU_READING["flash"], "jedec": "ffffff"}}, "the flash did not answer over the header"),
    ({"flash": {**FOMU_READING["flash"], "jedec": "c22018"}}, "the flash's JEDEC ID is c22018, not the EVT's"),
    ({"flash": {**FOMU_READING["flash"], "uid": "ff" * 8}}, "which is no ID"),
    ({"flash": {**FOMU_READING["flash"], "busy_after_wait": True}}, "still busy"),
    ({"boot_seconds": None, "cdone_after": 0}, "did not load a design from its flash after the reset"),
])  # fmt: skip
def test_a_header_reading_that_is_not_an_evt_fails_the_header_test(tmp_path, fomu_usb, change, reason):
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", _says({**FOMU_READING, **change}))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    header = report["tests"][0]
    assert header["test"] == "header" and header["result"] == "fail" and reason in header["reason"], header
    assert report["result"] == "fail"
    # flash's load would need the reset through a header that is not known to be a Fomu's: it is not run (#342)
    assert report["not_run"]["flash"] == "it needs header to pass first"


def test_foboot_not_coming_back_after_the_reset_fails_foboot_not_the_identity(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("openFPGALoader", (1, "no device found"))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    results = {t["test"]: t for t in report["tests"]}
    assert results["header"]["result"] == "pass" and report["identity"]["flash_uid"] == FOMU_UID
    assert results["foboot"]["result"] == "fail" and "did not appear on USB within 10 s" in results["foboot"]["reason"]
    # the DFU tests need foboot: they are not run, rather than failing a second time on a load that cannot work
    assert "uart" not in results and report["not_run"]["uart"] == "it needs foboot to pass first"
    assert not any(c[:3] == ["openFPGALoader", "-b", "fomu"] for c in run.calls)  # over the header only
    assert "usb" not in report["identity"] and report["result"] == "fail"


KERNEL_USB = (  # journalctl -k -o short-monotonic, as it prints them
    "[   12.345678] pi kernel: usbcore: registered new interface driver usbhid\n"
    "[   61.234567] pi kernel: usb 1-1.2: USB disconnect, device number 5\n"
    "[   62.012345] pi kernel: usb 1-1.2: device descriptor read/64, error -71\n"
)


def test_a_foboot_that_was_on_usb_before_the_reset_and_not_after_says_so(tmp_path, monkeypatch):
    """What tells the root 3 cases apart (sw1 p17): foboot there before the header's reset and gone after it is
    the reset's doing; the kernel's USB lines say how it went."""
    seen = [[{**FOBOOT_USB, "devnum": "5"}]]  # the first look, before the reset; every later one sees nothing
    monkeypatch.setattr(fomu, "usb_devices", lambda: seen.pop(0) if seen else [])
    now = [0.0]
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, KERNEL_USB))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    foboot = next(t for t in report["tests"] if t["test"] == "foboot")
    assert foboot["result"] == "fail" and "it was on USB before the reset" in foboot["reason"]
    assert "usb 1-1.2: device descriptor read/64, error -71" in " ".join(foboot["output"])
    assert not any("usbcore" in line for line in foboot["output"])  # a driver's registration says nothing
    assert foboot["output"][-1] == "CDONE before 1, in reset 0, after 1"  # last: the console shows the last 8


def test_a_journal_that_cannot_be_read_leaves_the_foboot_failure_standing(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (1, "No journal files were found."))])
    foboot = next(t for t in _check(FOMU, tmp_path, {"variant": "evt"}, run)["tests"] if t["test"] == "foboot")
    assert foboot["result"] == "fail" and foboot["output"] == ["CDONE before 1, in reset 0, after 1"]


def test_only_the_last_six_device_lines_are_kept_and_cdone_stays_last(tmp_path, fomu_usb):
    lines = "".join(f"[  {60 + i}.000000] pi kernel: usb 1-1.2: line {i}\n" for i in range(10))
    port = "[   70.000000] pi kernel: usb 1-1-port2: disabled by hub (EMI?), re-enabling...\n"
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, lines + port))])
    foboot = next(t for t in _check(FOMU, tmp_path, {"variant": "evt"}, run)["tests"] if t["test"] == "foboot")
    assert len(foboot["output"]) == 7 and foboot["output"][-1].startswith("CDONE before")
    assert "line 5" in foboot["output"][0] and "port2: disabled by hub" in foboot["output"][-2]


@pytest.mark.parametrize("line, kept", [
    ("[   70.1] pi kernel: usb usb1-port2: disabled by hub (EMI?), re-enabling...", True),  # a root hub's port
    ("[   70.2] pi kernel: usb usb1-port2: attempt power cycle", True),
    ("[   70.3] pi kernel: usb 1-1-port3: unable to enumerate USB device", True),
    ("[   70.4] pi kernel: usb 1-1.2: New USB device found, idVendor=1209, idProduct=5bf0", True),
    ("[ 1209.123456] pi kernel: brcmfmac: power management disabled", False),  # a timestamp is not an ID
    ("[   12.3] pi kernel: usbcore: registered new interface driver usbhid", False),  # says nothing of a device
    ("[   12.4] fomu1209 kernel: mmc0: new high speed SDHC card", False),  # nor a hostname
    ("[    1.5] pi kernel: dwc_otg 3f980000.usb: DWC OTG Controller", False),  # a controller, not a device
])  # fmt: skip
def test_the_kernel_lines_kept_are_a_usb_devices_or_ports(tmp_path, fomu_usb, line, kept):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, line + "\n"))])
    foboot = next(t for t in _check(FOMU, tmp_path, {"variant": "evt"}, run)["tests"] if t["test"] == "foboot")
    assert (line in foboot["output"]) == kept


def test_a_journal_that_cannot_be_run_leaves_the_foboot_failure_standing(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", core.Problem("error", "timed out"))])
    foboot = next(t for t in _check(FOMU, tmp_path, {"variant": "evt"}, run)["tests"] if t["test"] == "foboot")
    assert foboot["result"] == "fail" and foboot["output"] == ["CDONE before 1, in reset 0, after 1"]
    journal = next(c for c in run.calls if c[0] == "journalctl")
    assert journal[:3] == ["journalctl", "-k", "-b"]


def test_a_test_asked_for_by_name_runs_without_its_needs(tmp_path, fomu_usb):
    """The fact tests do not run when tests are named, so `needs` has nothing to judge: what was asked for runs."""
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run, tests=["uart"])
    assert [t["test"] for t in report["tests"]] == ["uart"] and "not_run" not in report


def test_a_foboot_that_was_not_on_usb_before_the_reset_either_says_so(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, ""))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    foboot = next(t for t in report["tests"] if t["test"] == "foboot")
    assert foboot["result"] == "fail" and "not on USB before the reset either" in foboot["reason"]


@pytest.mark.parametrize("answer, said", [
    ((2, "fomu-header-error: python3-libgpiod (the gpiod module) is not installed\n"), "python3-libgpiod"),
    ((1, "Traceback ...\nKeyError: 9\n"), "fomu_header_id.py exited 1: Traceback ... KeyError: 9"),
    ((0, "nothing it should say\n"), "fomu_header_id.py exited 0"),
])  # fmt: skip
def test_a_header_that_could_not_be_read_is_an_error(tmp_path, fomu_usb, answer, said):
    report = _check(FOMU, tmp_path, {"variant": "evt"}, Runner([("fomu_header_id.py", answer)]))
    assert report["result"] == "error"
    assert said in report["identity"]["flash_error"] and report["tests"][0]["result"] == "error"


def test_a_header_line_left_driven_is_an_error(tmp_path, fomu_usb):
    pins = "".join(f"{g}: {'op' if g == 27 else 'ip'}    -- | lo // GPIO{g}\n" for g in (8, 9, 10, 11, 17, 24, 25, 27))
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("pinctrl get 8,9", (0, pins))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    assert report["result"] == "error" and "GPIO27 was left op, not an input" in report["identity"]["flash_error"]


def test_a_test_board_says_when_each_test_starts_and_how_it_ended(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    events = []
    _check(FOMU, tmp_path, {"variant": "evt"}, Runner([("fomu_header_id.py", _says(FOMU_READING))]),
           event=lambda stage, d: events.append((stage, d)))  # fmt: skip
    assert events[0][0] == "fpga-board-identified" and events[0][1]["flash_uid"] == FOMU_UID
    assert events[1:] == [(stage, {"test": test, **extra}) for test in ("header", "foboot", "header-load", "uart",
                                                                                "flash", "foboot-after")
                          for stage, extra in (("fpga-test-started", {}),
                                               ("fpga-test-finished", {"result": "pass", "reason": ""}))]  # fmt: skip


def test_an_arty_says_who_it_is_before_its_tests_with_its_whole_idcode(tmp_path):
    events, kept = [], []
    report = _check(ARTY, tmp_path, ARTY_FOUND, Runner(), board_key="arty",
                    event=lambda stage, d: events.append((stage, d)), **{identity.KEEP: kept.append})  # fmt: skip
    # the JTAG read (a test since #340) says who it is: identified follows it, before every other test
    assert [stage for stage, _ in events[:4]] == ["fpga-test-started", "fpga-test-finished", "fpga-board-identified",
                                                 "fpga-test-started"]  # fmt: skip
    assert events[0][1] == {"test": "jtag"} and events[3][1]["test"] == "uart"
    assert kept == [report["identity"]]  # handed to the runner, so a crash after this keeps it
    assert report["identity"] == {
        "board": "arty", "kind": "arty", "variant": "a7-35", "serial": "210319B", "usb": "1-1",
        "idcode": "0x0362d093", "idcode_version": 0, "idcode_part_number": "0x362d", "idcode_manufacturer_id": "0x049",
        "idcode_manufacturer": "Xilinx", "idcode_device": "XC7A35T", "dna": DNA, **FLASH_INFO_FIELDS,
    }  # fmt: skip
    assert events[2][1] == identity.details(report["identity"])


def test_a_jtag_chain_with_nothing_on_it_is_an_idcode_error(tmp_path):
    report = _check(ARTY, tmp_path, ARTY_FOUND, Runner([("--detect", (1, "JTAG init failed"))]))
    assert report["identity"]["idcode_error"] == report["jtag"]["reason"]
    assert "idcode" not in report["identity"]


# -- the device DNA --------------------------------------------------------------------------------------------


def test_an_arty_with_a_good_dna_has_it_in_its_identity_event_and_state(tmp_path):
    events = []
    run = Runner([("--read-dna", (0, 'Jtag frequency : requested 6.00MHz\n{"dna": "0x54b48664b04854"}\n'))],
                 flash=b"\0" * ARTY.flash_region["a7-35"])  # fmt: skip
    report = _check(ARTY, tmp_path, ARTY_FOUND, run, event=lambda stage, d: events.append((stage, d)))
    assert report["result"] == "pass" and report["jtag"]["result"] == "pass"
    assert report["jtag"]["dna"] == report["identity"]["dna"] == report["state"]["dna"] == DNA  # 16 digits
    assert events[2] == ("fpga-board-identified", identity.details(report["identity"]))
    assert events[2][1]["dna"] == DNA and "dna_error" not in report["identity"]
    assert [c for c in run.calls if "--read-dna" in c] == [["openFPGALoader", "-b", "arty", "--read-dna"]]


@pytest.mark.parametrize("stuck", ["0x0000000000000000", "0x01ffffffffffffff"])
def test_a_dna_of_all_zeros_or_all_ones_is_no_dna_and_fails_the_board(tmp_path, stuck):
    run = Runner([("--read-dna", (0, f'{{"dna": "{stuck}"}}\n'))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    reason = f"device DNA over JTAG reads {int(stuck, 16):#x}: the DNA port is not being read"
    assert report["result"] == "fail" and report["jtag"]["result"] == "fail"
    assert report["jtag"]["reason"] == report["identity"]["dna_error"] == reason
    assert report["reason"].startswith(f"jtag fail: {reason}")
    assert "dna" not in report["identity"] and "dna" not in report["state"]
    assert report["identity"]["idcode"] == "0x0362d093"  # the IDCODE was read all the same


def test_a_dna_read_that_exits_non_zero_fails_the_board_and_says_why(tmp_path):
    text = "Error: Failed to claim FPGA device: read_dna only supported for 7-series style Xilinx FPGA\n"
    run = Runner([("--read-dna", (1, text))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    reason = f"openFPGALoader --read-dna read no device DNA (exit 1): {text.strip()}"
    assert report["result"] == "fail" and report["jtag"]["reason"] == report["identity"]["dna_error"] == reason
    assert "dna" not in report["state"]
    # a DNA printed by a run that failed is not trusted, and a run that printed no DNA read none
    for rc, text in [(1, DNA_LINE), (0, "Jtag frequency : requested 6.00MHz\n")]:
        run = Runner([("--read-dna", (rc, text))], flash=b"\0" * ARTY.flash_region["a7-35"])
        report = _check(ARTY, tmp_path, ARTY_FOUND, run)
        assert report["result"] == "fail" and "dna" not in report["identity"], report["jtag"]
        assert report["identity"]["dna_error"].startswith(f"openFPGALoader --read-dna read no device DNA (exit {rc})")


def test_a_dna_read_that_cannot_run_is_its_problems_result(tmp_path):
    run = Runner([("--read-dna", core.Problem("error", "openFPGALoader is not installed"))],
                 flash=b"\0" * ARTY.flash_region["a7-35"])  # fmt: skip
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["result"] == "error" and report["jtag"]["result"] == "error"
    assert report["identity"]["dna_error"] == "the device DNA could not be read: openFPGALoader is not installed"


@pytest.mark.parametrize(
    "scan",
    [(1, "JTAG init failed"), (2, ARTY_SCAN), (0, _scan(0x13631093)), (0, _scan(0x0362D093, 0x0362D093))],
    ids=["no-chain", "scan-exit", "wrong-part", "two-devices"],
)
def test_the_dna_is_not_read_unless_the_scan_found_the_one_fpga_expected(tmp_path, scan):
    run = Runner([("--detect", scan)], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert not any("--read-dna" in c for c in run.calls)
    assert report["jtag"]["result"] == "fail" and report["identity"]["dna_error"] == testbench.DNA_SKIPPED
    assert "dna" not in report["state"] and "--read-dna" not in report["jtag"]["reason"]  # the scan's reason only


def test_the_netv2_reads_its_dna_on_its_scans_pins_and_puts_them_back(tmp_path):
    run = Runner([("pinctrl get", (0, NETV2_PINS))], flash=b"\0" * NETV2.flash_region["a7-100"])
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    assert _passed_what_it_has(report) and report["identity"]["dna"] == report["state"]["dna"] == DNA
    read = run.calls.index(["openFPGALoader", "--cable", "libgpiod", "--pins", "27:22:4:17", "--read-dna"])
    assert run.calls[read - 1] == ["pinctrl", "get", "4,17,27,22"]
    assert run.calls[read + 1 : read + 5] == [["pinctrl", "set", *g.split()] for g in
                                              ("4 ip pn", "17 ip pu", "22 ip pd", "27 a3 pn")]  # fmt: skip


@pytest.mark.parametrize("problem", [core.Problem("fail", "openFPGALoader did not finish within 60 s: "),
                                     core.Problem("error", "openFPGALoader is not installed")])  # fmt: skip
def test_the_netv2_puts_its_pins_back_when_the_dna_read_itself_fails(tmp_path, problem):
    run = Runner([("pinctrl get", (0, NETV2_PINS)), ("--read-dna", problem)],
                 flash=b"\0" * NETV2.flash_region["a7-100"])  # fmt: skip
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    read = run.calls.index(["openFPGALoader", "--cable", "libgpiod", "--pins", "27:22:4:17", "--read-dna"])
    assert run.calls[read + 1 : read + 5] == [["pinctrl", "set", *g.split()] for g in
                                              ("4 ip pn", "17 ip pu", "22 ip pd", "27 a3 pn")]  # fmt: skip
    assert report["jtag"]["result"] == problem.result and problem.reason in report["identity"]["dna_error"]
    assert "dna" not in report["state"]


def test_the_netv2_dna_is_not_read_when_its_pins_cannot_be_put_back(tmp_path):
    run = Runner([("pinctrl get", core.Problem("error", "pinctrl is not installed"))],
                 flash=b"\0" * NETV2.flash_region["a7-100"])  # fmt: skip
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    assert not any("--read-dna" in c for c in run.calls)  # nothing driven
    assert report["jtag"]["result"] == "error" and "pinctrl is not installed" in report["identity"]["dna_error"]
    run = Runner([("pinctrl set 4", (1, "no such pin"))], flash=b"\0" * NETV2.flash_region["a7-100"])
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    assert report["identity"]["dna"] == DNA  # read, but a pin left driven is still an error
    assert report["jtag"]["result"] == "error" and "could not put GPIO4 back" in report["jtag"]["reason"]


# -- the flash's identity (openFPGALoader --flash-info-json, through the SPI-over-JTAG bridge) -------------------


def _flash_info_calls(run):
    return [c for c in run.calls if "--flash-info-json" in c]


def test_the_netv2_reads_its_flash_identity_after_its_dna_before_any_load_and_puts_its_pins_back(tmp_path):
    events = []
    run = Runner([("pinctrl get", (0, NETV2_PINS))], flash=b"\0" * NETV2.flash_region["a7-100"])
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run, board_key="netv2",
                    event=lambda stage, d: events.append((stage, d)))  # fmt: skip
    assert _passed_what_it_has(report), report
    (info,) = _flash_info_calls(run)
    assert info[:-1] == ["openFPGALoader", "--cable", "libgpiod", "--pins", "27:22:4:17", "--fpga-part",
                         "xc7a100tfgg484", "--flash-info-json"]  # fmt: skip
    at = run.calls.index(info)
    assert run.calls.index(["openFPGALoader", "--cable", "libgpiod", "--pins", "27:22:4:17", "--read-dna"]) < at
    assert run.calls[at - 1] == ["pinctrl", "get", "4,17,27,22"]
    assert run.calls[at + 1 : at + 5] == [["pinctrl", "set", *g.split()] for g in
                                          ("4 ip pn", "17 ip pu", "22 ip pd", "27 a3 pn")]  # fmt: skip
    first_load = next(i for i, c in enumerate(run.calls) if any(".bit" in a for a in c))  # openocd: "pld load 0 …"
    assert at < first_load
    # the one fpga-board-identified, keyed as before, carries the flash's fields
    identified = [d for stage, d in events if stage == "fpga-board-identified"]
    assert identified == [identity.details(report["identity"])]
    assert {k: report["identity"][k] for k in FLASH_INFO_FIELDS} == FLASH_INFO_FIELDS
    assert identified[0]["flash_uid"] == FLASH_INFO_FIELDS["flash_uid"] and identified[0]["flash_source"] == "jtag"
    assert report["state"]["flash_jedec"] == "0x20ba18"


def test_the_netv2_on_a_pi5_reads_its_flash_identity_over_rp1pio():
    run = Runner()
    fields, faults = NETV2.read_flash_identity(_host(NETV2, PI5, None), "a7-35", {"result": "pass"}, run)
    (info,) = _flash_info_calls(run)
    assert info[:-1] == ["openFPGALoader", "-c", "rp1pio", "--pins", "27:22:4:17", "--fpga-part", "xc7a35tfgg484",
                         "--flash-info-json"]  # fmt: skip
    assert (fields, faults) == (FLASH_INFO_FIELDS, [])


def test_the_arty_reads_its_flash_identity_with_its_board_cable_and_part():
    run = Runner()
    fields, faults = ARTY.read_flash_identity(_host(ARTY), "a7-35", {"result": "pass"}, run)
    assert run.calls == [["openFPGALoader", "-b", "arty", "--flash-info-json", run.calls[0][-1]]]
    assert run.calls[0][-1].endswith("/flash-info.json")
    assert (fields, faults) == (FLASH_INFO_FIELDS, [])


@pytest.mark.parametrize(
    ("answer", "flash_info", "why"),
    [
        ((1, "Fail\nunable to read the unique ID\n"), None,
         "openFPGALoader --flash-info-json exited 1: Fail unable to read the unique ID"),
        ((1, "Fail\n"), FLASH_INFO, "openFPGALoader --flash-info-json exited 1: Fail"),  # a file is not trusted
        ((0, "done\n"), None, "openFPGALoader --flash-info-json exited 0 and wrote no file: done"),
        ((0, ""), "{not json", "openFPGALoader --flash-info-json wrote a file that is not JSON"),
        ((0, ""), b"\xff\xfe{", "openFPGALoader --flash-info-json wrote a file that is not JSON"),
        ((0, ""), {**FLASH_INFO, "version": 1},
         "openFPGALoader's flash-info JSON is not one this reads: it is version 1; this reader takes only version 2"),
        ((0, ""), {**FLASH_INFO, "flashes": FLASH_INFO["flashes"] * 2},
         "openFPGALoader's flash-info JSON is not one this reads: it describes 2 flashes, not the board's one"),
        (core.Problem("error", "openFPGALoader is not installed"), None,
         "openFPGALoader --flash-info-json could not be run: openFPGALoader is not installed"),
    ],
    ids=["exit-no-file", "exit-with-file", "no-file", "not-json", "not-utf-8", "version-1", "two-flashes",
         "not-installed"],
)  # fmt: skip
def test_a_flash_identity_that_cannot_be_read_is_a_flash_error_and_the_board_an_error(
    tmp_path, answer, flash_info, why
):
    events = []
    run = Runner([("--flash-info-json", answer)], flash=b"\0" * ARTY.flash_region["a7-35"], flash_info=flash_info)
    report = _check(ARTY, tmp_path, ARTY_FOUND, run, event=lambda stage, d: events.append((stage, d)))
    assert report["identity"]["flash_error"].startswith(why), report["identity"]["flash_error"]
    assert not {k for k in report["identity"] if k.startswith("flash") and k != "flash_error"}
    assert report["result"] == "error" and f"flash_error: {report['identity']['flash_error']}" in report["reason"]
    assert [d["flash_error"] for stage, d in events if stage == "fpga-board-identified"] == [
        report["identity"]["flash_error"]]  # fmt: skip
    assert "flash_jedec" not in report["state"]
    # the tests still ran: the identity is not what they test
    assert [t["test"] for t in report["tests"]] == ["jtag", "uart", "ddr", "flash", "ethernet", "wiring"]


def test_the_flash_identity_is_not_read_unless_the_jtag_check_passed(tmp_path):
    run = Runner([("--read-dna", (1, "no DNA"))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert not _flash_info_calls(run)
    assert report["identity"]["flash_error"] == testbench.FLASH_INFO_SKIPPED
    # the jtag test has failed the board; not reading the flash after it is no error of its own
    assert report["result"] == "fail" and "flash_error" not in report["reason"]


def test_the_netv2_flash_identity_read_with_a_pin_left_driven_is_an_error(tmp_path):
    run = Runner([("pinctrl set 4", [(0, ""), (1, "no such pin")])],
                 flash=b"\0" * NETV2.flash_region["a7-100"])  # fmt: skip
    report = _check(NETV2, tmp_path, _netv2_found("0x13631093"), run)
    assert report["jtag"]["result"] == "pass" and report["identity"]["flash_uid"] == FLASH_INFO_FIELDS["flash_uid"]
    assert report["result"] == "error"
    assert "after openFPGALoader --flash-info-json: could not put GPIO4 back" in report["reason"]


def test_the_state_records_the_flash_jedec_id_openfpgaloader_read_not_the_test_designs(tmp_path):
    """The flash test's design prints a JEDEC ID too (it stays in its test entry); the state's is the identity's,
    so the two never disagree."""
    run = Runner([("test_spiflash.py", (0, "JEDEC ID: 0xEF 0x40 0x18\nRESULT: PASS"))],
                 flash=b"\0" * ARTY.flash_region["a7-35"])  # fmt: skip
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    assert report["state"]["flash_jedec"] == report["identity"]["flash_jedec"] == "0x20ba18"
    assert next(t for t in report["tests"] if t["test"] == "flash")["flash_jedec"] == "0xef4018"


def test_identify_never_reads_the_flash_identity_on_the_arty_or_the_netv2():
    """--identify loads nothing: the bridge would replace the running design. The flash's fields come from the
    boot report (report_fields)."""
    run = Runner([("pinctrl get", (0, NETV2_PINS))])
    ARTY.identify(_host(ARTY), ARTY_FOUND, {"board_key": "arty"}, runner=run)
    NETV2.identify(_host(NETV2), _netv2_found("0x13631093"), {"board_key": "netv2"}, runner=run)
    assert not _flash_info_calls(run) and not [c for c in run.calls if "--dump-flash" in c]
    assert ARTY.report_fields == NETV2.report_fields == ("flash",)


def test_a_board_whose_check_stops_before_its_tests_still_says_who_it_is(tmp_path, monkeypatch):
    _installed(monkeypatch)
    events, run = [], Runner()
    report = _check(TT, tmp_path, {"variant": "tt-fpga", "usb": "1-2", "serial": "E661"}, run, tests=["nope"],
                    event=lambda stage, d: events.append((stage, d)))  # fmt: skip
    assert report["result"] == "error"
    assert events == [("fpga-board-identified", {"board": "tt", "kind": "tt", "variant": "tt-fpga", "serial": "E661",
                                                 "usb": "1-2", "usb_serial": "E661",
                                                 "schema": "fpga-identity/1"})]  # fmt: skip
    assert run.calls == []  # the port was never taken, so rpi-hwid was not run either


# -- the commands and the debug tool ---------------------------------------------------------------------------


def test_the_board_commands_take_the_board_from_their_name(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.runner, "run", lambda options, prog: seen.update(options, prog=prog) or 0)
    assert cli.board_main(["--no-publish"], prog="fpgas-tt-fpga-verify") == 0
    assert seen["board"] == "tt" and seen["prog"] == "fpgas-tt-fpga-verify"
    with pytest.raises(SystemExit):
        cli.board_main([], prog="fpgas-nothing-verify")


def test_update_and_test_cannot_be_given_together(monkeypatch):
    monkeypatch.setattr(cli.runner, "run", lambda options, prog: 0)
    with pytest.raises(SystemExit):
        cli.board_main(["--update", "--test", "uart"], prog="fpgas-arty-verify")
    with pytest.raises(SystemExit):
        cli.verify_main(["--update", "--test", "uart"])


@pytest.mark.parametrize("prog", ["fpgas-verify", "fpgas-acorn-flash"] + [
    f"fpgas-{slug}-{kind}" for slug in ("acorn", "arty", "netv2", "fomu", "tt-fpga") for kind in ("verify", "debug")
])  # fmt: skip
def test_every_help_fits_an_80_column_console(prog, monkeypatch, capsys):
    from fpgas_online_verify.boards.acorn import spi_flash

    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setattr(sys, "argv", [prog])
    with pytest.raises(SystemExit):
        if prog == "fpgas-verify":
            cli.verify_main(["--help"])
        elif prog == "fpgas-acorn-flash":
            spi_flash.main(["--help"])
        else:
            cli.board_main(["--help"], prog=prog)
    text = capsys.readouterr().out
    assert text.startswith(f"usage: {prog} ") and max(map(len, text.splitlines())) <= 80


def test_the_acorn_commands_offer_only_the_options_its_check_uses(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(cli.runner, "run", lambda options, prog: seen.update(options) or 0)
    cli.board_main(["--test", "jtag"], prog="fpgas-acorn-verify")
    assert seen["tests"] == ["jtag"]
    for option in (["--port", "/dev/ttyAMA0"], ["--variant", "cle-101"]):  # it loads nothing: no UART, no variant
        with pytest.raises(SystemExit):
            cli.board_main(option, prog="fpgas-acorn-verify")
    with pytest.raises(SystemExit):
        cli.board_main(["--help"], prog="fpgas-acorn-verify")
    out = capsys.readouterr().out
    always = " ".join(t for t in ACORN.tests if t != "power-cycle")
    assert f"tests in the boot check:\n  {always}\n" in out
    assert "in the boot check only with `power-cycle-check = on`:\n  power-cycle\n" in out
    assert "/etc/fpgas-verify/*.ini" in out and "power-cycle-check = on or off" in out
    assert all(len(line) <= 80 for line in out.splitlines())
    with pytest.raises(SystemExit):  # the debug tool has no per-test commands for the Acorn
        cli.board_main(["--help"], prog="fpgas-acorn-debug")
    out = capsys.readouterr().out
    assert "usage: fpgas-acorn-debug [options] COMMAND\n" in out and "tests in the boot check" not in out


def test_the_help_lists_every_result_the_check_gives():
    assert [r for r, _ in cli.RESULTS] == list(core.SEVERITY)


def test_the_report_goes_to_the_boot_path_only_when_not_given(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.runner, "run", lambda options, prog: seen.update(options) or 0)
    cli.board_main([], prog="fpgas-arty-verify")
    assert "report" not in seen  # runner.run picks: the boot report, or stdout for --test


def test_test_option_reaches_the_check_as_the_tests_to_run(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.runner, "run", lambda options, prog: seen.update(options) or 0)
    cli.board_main(["--test", "uart", "--test", "ddr"], prog="fpgas-arty-verify")
    assert seen["tests"] == ["uart", "ddr"]  # what TestBoard.check reads


class _Parsed(Exception):
    pass


@pytest.mark.parametrize(("board", "test"), [
    pytest.param(b, name, id=f"{b.name}-{name}") for b in (ARTY, NETV2, FOMU, TT)
    for name, t in (*b.tests.items(), *((f"script_tests/{n}", t) for n, t in b.script_tests.items())) if "script" in t
])  # fmt: skip
def test_every_test_is_given_only_arguments_its_script_takes(board, test, monkeypatch):
    """An argument the script does not know ends it before it tests anything, and the board fails for it."""
    kind, _, name = test.rpartition("/")
    t = getattr(board, kind or "tests")[name]
    root = pathlib.Path(__file__).parents[1]
    found = [p for top in ("designs", "verify/src", "packaging") for p in (root / top).rglob(t["script"])]
    assert len(found) == 1, f"{t['script']}: {found}"
    monkeypatch.setitem(sys.modules, "gpiod", mock.MagicMock())  # only a Pi has it
    monkeypatch.setitem(sys.modules, "gpiod.line", mock.MagicMock())
    spec = importlib.util.spec_from_file_location("a_host_script", found[0])
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    parse = cli.argparse.ArgumentParser.parse_args

    def parse_then_stop(self, args=None, namespace=None):
        parse(self, args, namespace)  # exits 2 on an argument it does not know
        raise _Parsed

    monkeypatch.setattr(cli.argparse.ArgumentParser, "parse_args", parse_then_stop)
    values = {"port": "/dev/x", "controller": "rp2350", "asic_project": "tt_um_factory_test"}
    monkeypatch.setattr("sys.argv", [t["script"], *(a.format(**values) for a in t["args"])])
    with pytest.raises(_Parsed):
        script.main()


def test_debug_list_shows_every_test_and_whether_the_boot_check_runs_it(tmp_path, capsys):
    args = cli.argparse.Namespace(command="list", images=_install(tmp_path, ARTY), variant=None, port=None)
    assert debug.run(ARTY, args) == 0
    out = capsys.readouterr().out
    assert "ddr        a7-35    boot check" in out and "wiring     a7-35    boot check" in out
    assert "pmod       a7-35    debug only" in out
    assert "(not installed)" not in out


def test_the_fomu_has_a_pin_test_of_its_own_header_and_no_pmod_loopback():
    """The EVT's Pmod pads reach no Pi pin, so a loopback over them could never pass (#202)."""
    assert "pmod" not in FOMU.tests and "pmod" not in FOMU.abouts
    assert FOMU.tests["pmod-pin-id"]["args"] == ["--board", "fomu"] and not FOMU.tests["pmod-pin-id"].get("verify")


def _fomu_pin_test(monkeypatch, tmp_path, live):
    monkeypatch.setattr(debug, "_live", live)
    monkeypatch.setattr(debug, "_load", lambda board, argv: live(argv))
    args = _fomu_debug(monkeypatch, "test", test="pmod-pin-id", extra=[])
    args.images = _install(tmp_path, FOMU)
    return debug.run(FOMU, args)


def test_the_pi_lets_go_of_the_fomus_lines_before_a_design_drives_them(monkeypatch, tmp_path):
    """GPIO7 is the Pi's SPI0 CE1, an output: the design must not be loaded while the Pi drives it."""
    ran = []
    assert _fomu_pin_test(monkeypatch, tmp_path, lambda argv: ran.append([str(a) for a in argv]) or 0) == 0
    free, load = ran.index(["pinctrl", "set", "2,3,4,7,18,22", "ip"]), [a[0] for a in ran].index("openFPGALoader")
    assert ran[0][0] == "rmmod" and free < load


def test_a_line_the_pi_would_not_let_go_of_stops_the_load(monkeypatch, tmp_path, capsys):
    ran = []
    live = lambda argv: ran.append(argv[0]) or (1 if argv[0] == "pinctrl" else 0)  # noqa: E731
    assert _fomu_pin_test(monkeypatch, tmp_path, live) == 1
    assert "openFPGALoader" not in ran and "could not be set to inputs" in capsys.readouterr().out


def test_a_netv2_load_stopped_by_sigterm_puts_the_jtag_pins_back():
    """systemd stops the check while openocd drives the lines: they must not stay driven (#393)."""
    calls = []

    def runner(argv, timeout):
        calls.append([str(a) for a in argv])
        if argv[0] == "openocd":
            os.kill(os.getpid(), signal.SIGTERM)
        return 0, "".join(f"{pin}: ip    -- | lo // GPIO{pin} = input\n" for pin in netv2.JTAG_GPIOS)

    with pytest.raises(core.Terminated), core.sigterm_exits():
        NETV2.over_jtag(runner, ["openocd", "-c", "init"], 60, load=True)
    after = calls[[c[0] for c in calls].index("openocd") + 1 :]
    assert {c[2] for c in after if c[:2] == ["pinctrl", "set"]} == {str(pin) for pin in netv2.JTAG_GPIOS}


def test_a_debug_command_stopped_by_sigterm_leaves_through_every_finally(monkeypatch):
    done = []

    def slow(board, host, args):
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            core.stop_if_asked()
            raise AssertionError("SIGTERM did not stop the command")
        finally:
            done.append("put back")

    monkeypatch.setattr(ARTY, "facts", lambda port=None: _host(ARTY))
    monkeypatch.setattr(debug, "hold_lock", lambda *a: _Nothing())
    monkeypatch.setattr(debug, "commands", lambda board: {"program": (slow, "", True)})
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(SystemExit) as stopped:
        debug.run(ARTY, cli.argparse.Namespace(command="program", port=None))
    assert stopped.value.__cause__ is None  # not the AssertionError
    assert stopped.value.code == 143 and done == ["put back"] and signal.getsignal(signal.SIGTERM) == before


def test_debug_check_finds_a_damaged_bitstream(tmp_path, capsys):
    images = _install(tmp_path, FOMU, corrupt="pmod-pin-id-fomu-evt/kosagi_fomu_evt.bin")
    args = cli.argparse.Namespace(command="check", images=images, variant=None, port=None)
    assert debug.run(FOMU, args) == 1
    assert "BAD" in capsys.readouterr().out


def test_debug_test_loads_then_runs_with_extra_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(ARTY, "facts", lambda port=None: _host(ARTY))
    monkeypatch.setattr(debug, "hold_lock", lambda *a: _Nothing())
    ran = []
    monkeypatch.setattr(debug, "_live", lambda argv: ran.append([str(a) for a in argv]) or 0)
    monkeypatch.setattr(debug, "_load", lambda board, argv: debug._live(argv))
    images = _install(tmp_path, ARTY)
    args = cli.argparse.Namespace(command="test", test="wiring", extra=["--hat-port", "JA"], images=images,
                                  variant=None, port=None)  # fmt: skip
    assert debug.run(ARTY, args) == 0
    assert ran[0] == ["rmmod", "spidev", "spi_bcm2835"]
    assert ran[1] == ["openFPGALoader", "-b", "arty", str(images / "pmod-pin-id-arty-a7-35t/digilent_arty.bit")]
    # the extra arguments follow the boot check's; identify_pmod_pins.py lets --hat-port win over --board
    assert ran[2][1].endswith("identify_pmod_pins.py") and ran[2][2:] == ["--board", "arty", "--hat-port", "JA"]


def test_the_acorn_debug_tool_can_identify_and_has_no_test_loading():
    assert set(debug.commands(ACORN)) == {"detect", "identify"}
    assert {"detect", "list", "check", "program", "test"} == set(debug.commands(ARTY))
    assert set(debug.commands(FOMU)) == {"detect", "list", "check", "program", "test", "reset"}  # foboot back (#135)


def _fomu_debug(monkeypatch, command, **more):
    monkeypatch.setattr(FOMU, "facts", lambda port=None: _host(FOMU))
    monkeypatch.setattr(debug, "hold_lock", lambda *a: _Nothing())
    return cli.argparse.Namespace(command=command, images=None, variant=None, port=None, **more)


@pytest.mark.parametrize("comes_back, rc, said", [(True, 0, "foboot (1209:5bf0) back on USB"),
                                                  (False, 1, "did not come back on USB")])  # fmt: skip
def test_fpgas_fomu_debug_reset_puts_foboot_back(monkeypatch, capsys, fomu_usb, comes_back, rc, said):
    """#135: after a by-name test the Fomu runs a design with no USB; the operator finishes with `reset`."""
    if comes_back:
        fomu_usb.append(FOBOOT_USB)
    monkeypatch.setattr(fomu, "run", Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, ""))]))
    assert debug.run(FOMU, _fomu_debug(monkeypatch, "reset")) == rc
    assert said in capsys.readouterr().out


def test_a_by_name_fomu_load_says_how_to_put_foboot_back(tmp_path, monkeypatch, capsys):
    args = _fomu_debug(monkeypatch, "program", test="uart", extra=[])
    args.images = _install(tmp_path, FOMU)
    monkeypatch.setattr(debug, "_live", lambda argv: 0)
    monkeypatch.setattr(debug, "_load", lambda board, argv: debug._live(argv))
    assert debug.run(FOMU, args) == 0
    assert "fpgas-fomu-debug reset" in capsys.readouterr().out


@pytest.mark.parametrize(("left", "rc"), [([], 0), (["GPIO11 was left op, not an input"], 1)])
def test_a_by_name_header_load_that_leaves_a_line_driven_fails(tmp_path, monkeypatch, capsys, left, rc):
    args = _fomu_debug(monkeypatch, "test", test="header-load", extra=[])
    args.images = _install(tmp_path, FOMU)
    ran = []
    monkeypatch.setattr(debug, "_live", lambda argv: ran.append(argv) or 0)
    monkeypatch.setattr(debug, "_load", lambda board, argv: 0)
    monkeypatch.setattr(fomu, "lines_left_driven", lambda runner: left)
    assert debug.run(FOMU, args) == rc
    assert any("test_uart.py" in str(a) for argv in ran for a in argv) == (not left)
    assert all(line in capsys.readouterr().out for line in left)


def test_a_header_load_is_stopped_by_sigterm_before_the_check_would_kill_it():
    """openFPGALoader gives the header's lines back on SIGTERM; a SIGKILL leaves them driven and the iCE40 in reset."""
    argv = FOMU.program_argv("x.bin", _host(FOMU), "header-load")
    assert argv[0] == "timeout" and "--kill-after=30" in argv
    limit = int(argv[argv.index("openFPGALoader") - 1])
    assert limit + 30 < testbench.PROGRAM_TIMEOUT
    assert FOMU.program_argv("x.bin", _host(FOMU), "uart")[0] == "openFPGALoader"


def test_a_failed_by_name_fomu_load_does_not_say_the_design_runs(tmp_path, monkeypatch, capsys):
    args = _fomu_debug(monkeypatch, "program", test="uart", extra=[])
    args.images = _install(tmp_path, FOMU)
    monkeypatch.setattr(debug, "_live", lambda argv: 1)  # the DFU load failed: foboot may still be there
    monkeypatch.setattr(debug, "_load", lambda board, argv: debug._live(argv))
    assert debug.run(FOMU, args) == 1
    assert "fpgas-fomu-debug reset" not in capsys.readouterr().out


def test_a_by_name_fomu_test_whose_host_test_fails_still_says_the_design_runs(tmp_path, monkeypatch, capsys):
    args = _fomu_debug(monkeypatch, "test", test="uart", extra=[])
    args.images = _install(tmp_path, FOMU)
    # the load worked; the host test failed: the design runs all the same (the serial-getty stop in pre_steps
    # runs through _live too, so answers in call order would not reach the load)
    monkeypatch.setattr(debug, "_live", lambda argv: 1 if any(str(a).endswith("test_uart.py") for a in argv) else 0)
    monkeypatch.setattr(debug, "_load", lambda board, argv: debug._live(argv))
    assert debug.run(FOMU, args) == 1
    assert "fpgas-fomu-debug reset" in capsys.readouterr().out


def test_fpgas_fomu_debug_reset_holds_the_boards_lock(monkeypatch, fomu_usb):
    held = []
    args = _fomu_debug(monkeypatch, "reset")
    monkeypatch.setattr(debug, "hold_lock", lambda lock, title: held.append(lock) or _Nothing())
    fomu_usb.append(FOBOOT_USB)
    monkeypatch.setattr(fomu, "run", Runner([("fomu_header_id.py", _says(FOMU_READING))]))
    assert debug.run(FOMU, args) == 0 and held == [FOMU.lock]


def test_a_full_fomu_check_gives_no_by_name_warning(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    report = _check(FOMU, tmp_path, {"variant": "evt"}, Runner([("fomu_header_id.py", _says(FOMU_READING))]))
    assert "warnings" not in report


def test_a_by_name_fomu_check_warns_that_foboot_is_off_usb(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run, tests=["uart"])
    assert any("fpgas-fomu-debug reset" in w for w in report.get("warnings", []))


class _Nothing:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# -- which Tiny Tapeout board it is: the board's own word (#124) ------------------------------------------------

# A demo board with a Tiny Tapeout chip, as rpi-hwid's tinytapeout_verdict() gives one (chip "asic", a shuttle).
# Not read from a board: no chip board has been powered since rpi-hwid could read one. The values are what the
# SDK's sources give (2.0.4 is the last release for the RP2040 boards; its demo board detection says "TT06+").
TT_CHIP_BOARD = {**TT_BOARD, "shuttle": "tt06", "chip": "asic", "repo": "TinyTapeout/tinytapeout-06",
                 "commit": "abc1234", "demoboard": "TT06+", "sdk": "2.0.4", "mcu": "RP2040",
                 "machine": "Raspberry Pi Pico with RP2040",
                 "how": "Tiny Tapeout SDK 2.0.4 on Raspberry Pi Pico with RP2040; chip ROM shuttle=tt06"}  # fmt: skip


def test_a_board_that_says_it_is_an_fpga_board_is_a_tt_fpga_and_only_then_is_a_design_loaded(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert _passed_what_it_has(report) and report["variant"] == report["identity"]["variant"] == "tt-fpga"
    asked = run.calls.index(RPI_HWID_TT)
    loads = [i for i, c in enumerate(run.calls) if c[:3] == TT_LOAD or "tt_test_wrapper.py" in " ".join(c)]
    assert loads and min(loads) > asked  # the board is asked first


WIRING = "tt_pmod_wiring.py"
WRONG_RIBBON = "the ui_in ribbon (to HAT JA): ui_in[5] (Pmod pin 8) did not reach HAT JA pin 8"


# A chip on the RP2350 demo board, as board eea2df10a3c07d1e said on 2026-11-25
TT_V3_CHIP = {"shuttle": "ttgf0p3", "repo": "TinyTapeout/tinytapeout-gf-0p3", "commit": "30504769",
              "demoboard": "TTDBv3 [3.2]", "sdk": "3.1.1", "mcu": "RP2350"}  # fmt: skip


def _wiring_said(rc, line):
    """tt_pmod_wiring.py's answer: its report, its WIRING: line, then RESULT."""
    return WIRING, (rc, f"== Wiring check: asic cabling ==\nWIRING: {line}\nRESULT: {'PASS' if rc == 0 else 'FAIL'}\n")


def _index(run, needle):
    return next(i for i, c in enumerate(run.calls) if needle in " ".join(c))


def _sdk_starts(run):
    return [i for i, c in enumerate(run.calls) if SDK_START in " ".join(c)]


def test_a_board_with_a_tiny_tapeout_chip_has_its_wiring_tested_and_passes_with_nothing_loaded(tmp_path, monkeypatch):
    """#132, and Tim on 2026-10-05: "Fail until wiring is tested". The `sdk` test, then the `wiring` test
    (tt_pmod_wiring.py, no bitstream) while the bridge is stopped. The script puts the board back from RAM itself:
    the check starts the SDK once only, before it asks the board who it is."""
    _installed(monkeypatch)
    events = []
    run = Runner([_rpi_hwid(TT_CHIP_BOARD), _wiring_said(0, "all 24 Pmod signals reached the Pi where they should")])
    report = _check(TT, tmp_path, TT_FOUND, run, event=lambda stage, d: events.append((stage, d)))
    assert report["variant"] == "tt-asic" and report["identity"]["variant"] == "tt-asic"
    assert report["identity"]["chip"] == "asic" and report["identity"]["shuttle"] == "tt06"
    assert report["result"] == "pass" and "reason" not in report and "not_run" not in report
    sdk, wiring = report["tests"]
    assert (sdk["test"], sdk["result"]) == ("sdk", "pass") and "reason" not in sdk
    assert sdk["output"][-1] == "SDK 2.0.x on an RP2040 supports a tt06 chip"
    assert (wiring["test"], wiring["result"]) == ("wiring", "pass") and "bitstream" not in wiring
    assert wiring["output"][-2] == "WIRING: all 24 Pmod signals reached the Pi where they should"
    assert _nothing_loaded(report, run) and "bitstreams" not in report and _restarted_last(run)
    # the wiring test runs on the board's port, against the cabling the boards have, after the board was asked
    argv = run.calls[_index(run, WIRING)]
    assert argv[0] == sys.executable and argv[1].endswith(WIRING)
    assert argv[2:] == ["--port", "/dev/ttyACM0", "--controller", "rp2040", "--cabling", "asic", "--no-daemon",
                        "--asic-project", "tt_um_factory_test", "--time-limit",
                        str(tt_fpga.WIRING_TIME_LIMIT)]  # fmt: skip
    stop = run.calls.index(["systemctl", "stop", "fpgas-tt.service"])
    assert stop < run.calls.index(RPI_HWID_TT) < _index(run, WIRING)
    # one SDK start, before rpi-hwid asks the board; none after the wiring test (no second boot.log rewrite)
    (first,) = _sdk_starts(run)
    assert first < run.calls.index(RPI_HWID_TT)
    assert [stage for stage, _ in events] == ["fpga-board-identified", *["fpga-test-started", "fpga-test-finished"] * 2]
    assert events[4][1] == {"test": "wiring", "result": "pass", "reason": ""}
    assert report["state"] == {"variant": "tt-asic", "serial": "E661"} and "warnings" not in report
    # no bitstreams need be installed for it: the package's designs are the FPGA board's
    bare = TT.check(_host(TT), TT_FOUND, {"images": tmp_path / "none"}, runner=Runner([_rpi_hwid(TT_CHIP_BOARD)]))
    assert bare["result"] == "pass" and [t["test"] for t in bare["tests"]] == ["sdk", "wiring"]


def test_a_ribbon_that_is_not_where_it_should_be_fails_the_board_and_is_named(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_CHIP_BOARD), _wiring_said(1, WRONG_RIBBON)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "fail" and report["reason"] == f"wiring fail: {WRONG_RIBBON}"
    assert report["tests"][-1]["reason"] == WRONG_RIBBON
    assert len(_sdk_starts(run)) == 1 and _restarted_last(run)


@pytest.mark.parametrize("answer, result, reason", [
    # exit 2: it could not make its reading at all
    (_wiring_said(2, "the wiring could not be tested: no raw REPL banner"), "error",
     "the wiring could not be tested: no raw REPL banner"),
    # a script that printed no WIRING: line
    ((WIRING, (1, "Traceback (most recent call last):\nKeyError: 'x'\n")), "fail", "the test exited 1"),
    # killed at the check's limit: it could not finish, nor put back what it changed
    ((WIRING, core.Problem("fail", "python3.11 did not finish within 300 s: ")), "error",
     "the wiring test did not finish within 300 s"),
])  # fmt: skip
def test_a_wiring_test_that_could_not_finish_is_said_as_that(tmp_path, monkeypatch, answer, result, reason):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_CHIP_BOARD), answer])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == result and report["tests"][-1] == {**report["tests"][-1], "result": result}
    assert report["tests"][-1]["reason"] == reason and report["reason"] == f"wiring {result}: {reason}"
    assert len(_sdk_starts(run)) == 1 and _restarted_last(run)


def _tt_host_script(name):
    spec = importlib.util.spec_from_file_location(name, host_tests.path(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_wiring_test_stops_itself_well_before_the_check_would_kill_it():
    """It stops at WIRING_TIME_LIMIT and puts everything back, with up to 75 s for its SDK fallback: all inside the
    check's own limit, which kills it outright."""
    assert tt_fpga.WIRING_TIME_LIMIT + tt_fpga.WIRING_TEARDOWN <= tt_fpga.WIRING_TIMEOUT
    wiring = _tt_host_script("tt_pmod_wiring")
    assert tt_fpga.WIRING_TEARDOWN == wiring.TEARDOWN_SECONDS + wiring.FALLBACK_SECONDS
    assert wiring.FALLBACK_SECONDS >= tt_fpga.SDK_START_TIMEOUT  # tt_sdk_start.py's own limit fits in it
    run = Runner([_wiring_said(0, "ok")])
    seen = []
    TT.run_script_test("wiring", _host(TT), lambda argv, timeout: seen.append((argv, timeout)) or run(argv, timeout),
                       {"mcu": "RP2040"})  # fmt: skip
    ((argv, timeout),) = seen
    assert timeout == tt_fpga.WIRING_TIMEOUT and argv[-2:] == ["--time-limit", str(tt_fpga.WIRING_TIME_LIMIT)]


@pytest.mark.parametrize("said, controller", [({}, "rp2040"), (TT_V3_CHIP, "rp2350")])
def test_the_wiring_test_is_told_the_pin_map_of_the_microcontroller_the_board_said_it_has(
    tmp_path, monkeypatch, said, controller
):
    """The RP2040 boards and the RP2350 board have ui_in, uio and uo_out on different GPIOs: the wrong map would
    drive pins that are not the board's ui_in and uio (the RP2350's project selector among them)."""
    _installed(monkeypatch)
    run = Runner([_rpi_hwid({**TT_CHIP_BOARD, **said}), _wiring_said(0, "ok")])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "pass" and [t["test"] for t in report["tests"]] == ["sdk", "wiring"]
    argv = run.calls[_index(run, "tt_pmod_wiring.py")]
    assert argv[argv.index("--controller") + 1] == controller and argv[argv.index("--cabling") + 1] == "asic"
    assert set(tt_fpga.WIRING_CONTROLLER) == {row[2] for row in tt_fpga.SDK_SUPPORTED if row[0] == "asic"}


def test_a_board_whose_microcontroller_has_no_pin_map_is_not_wiring_tested_and_no_pin_is_driven():
    run = Runner([])
    for facts in ({"mcu": "RP9999"}, {}, None):
        done = TT.run_script_test("wiring", _host(TT), run, facts)
        assert done["result"] == "error" and "has no pin map for the board's microcontroller" in done["reason"]
    assert run.calls == []


def _device_tree(tmp_path, product=None):
    """A Pi's /proc/device-tree: with a hat node naming `product`, or with no HAT."""
    root = tmp_path / "device-tree"
    root.mkdir(parents=True)
    (root / "model").write_bytes(b"Raspberry Pi 3 Model B Plus Rev 1.3\0")
    if product is not None:
        (root / "hat").mkdir()
        (root / "hat" / "product").write_bytes(product.encode() + b"\0")
    return root


def test_the_pis_hat_is_read_from_its_device_tree_and_is_not_guessed(tmp_path):
    assert tt_fpga.pi_hat(_device_tree(tmp_path / "pmod", "Pmod HAT Adaptor")) == "Pmod HAT Adaptor"
    assert tt_fpga.pi_hat(_device_tree(tmp_path / "none")) == ""
    assert tt_fpga.pi_hat(tmp_path / "not-a-pi") is None  # no device tree: not known, never "no HAT"
    unread = _device_tree(tmp_path / "unread")
    (unread / "hat").mkdir()
    assert tt_fpga.pi_hat(unread) is None  # a hat node with no product: not known
    assert tt_fpga.pi_hat() is None  # the tests' own machine is not the Pi (conftest)


def test_a_demo_board_is_found_with_the_pis_hat_only_when_that_is_known(tmp_path, monkeypatch):
    (tmp_path / "usb").mkdir()
    usb = _usb(tmp_path / "usb", **{"1-2": ("2e8a", "0005", "E661")})
    assert TT.spot(_host(TT), usb, []) == [TT_FOUND]
    monkeypatch.setattr(tt_fpga, "DEVICE_TREE", _device_tree(tmp_path / "none"))
    assert TT.spot(_host(TT), usb, []) == [{**TT_FOUND, "pi_hat": ""}]
    monkeypatch.setattr(tt_fpga, "DEVICE_TREE", _device_tree(tmp_path / "pmod", "Pmod HAT Adaptor"))
    assert TT.spot(_host(TT), usb, []) == [{**TT_FOUND, "pi_hat": "Pmod HAT Adaptor"}]


@pytest.mark.parametrize("hat, what", [("", "it has no HAT"), ("PoE+ HAT", "its HAT is a PoE+ HAT")])
def test_a_chip_board_on_a_pi_with_no_pmod_hat_is_not_wiring_tested_and_passes_on_its_sdk(
    tmp_path, monkeypatch, hat, what
):
    """Tim, 2026-11-25: "When no Pmod HAT exists, then the pmod wiring check should be skipped." No ribbons, so
    nothing to test: the script is not run, no pin is driven, and `wiring` is not applicable, with the reason."""
    _installed(monkeypatch)
    found = {**TT_FOUND, "pi_hat": hat}
    run = Runner([_rpi_hwid({**TT_CHIP_BOARD, **TT_V3_CHIP})])
    report = _check(TT, tmp_path, found, run)
    assert report["result"] == "pass" and [t["test"] for t in report["tests"]] == ["sdk"]
    assert "not_run" not in report and "reason" not in report
    assert report["warnings"] == [f"wiring not tested: this Pi has no Pmod HAT ({what}), so the board has no "
                                  "ribbons to the Pi to test: USB only"]  # fmt: skip
    assert not any(WIRING in " ".join(c) for c in run.calls)
    why = f"this Pi has no Pmod HAT ({what}), so the board has no ribbons to the Pi to test: USB only"
    assert TT.planned("tt-asic", {}, found) == ["sdk"]
    assert TT.not_applicable("tt-asic", found)["wiring"] == why
    assert TT.planned(None, {}, found) == ["sdk"] and TT.not_applicable(None, found)["wiring"] == why
    for variant in ("tt-fpga", "tt-asic", None):  # each common check is still planned or not applicable, never both
        planned, cannot = TT.planned(variant, {}, found), TT.not_applicable(variant, found)
        assert set(checks.COMMON) - set(planned) == set(cannot) and not set(planned) & set(cannot)


def test_an_fpga_board_on_a_pi_with_no_pmod_hat_runs_its_other_tests_and_not_the_pin_id_scan(tmp_path, monkeypatch):
    _installed(monkeypatch)
    found = {**TT_FOUND, "pi_hat": ""}
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, found, run)
    assert _passed_what_it_has(report)
    assert [t["test"] for t in report["tests"]] == ["sdk", "dip-switches", "uart", "spram"]
    assert not any("pmod-pin-id" in " ".join(c) or "identify_pmod_pins.py" in " ".join(c) for c in run.calls)
    assert "wiring" not in TT.planned("tt-fpga", {}, found) and "wiring" in TT.not_applicable("tt-fpga", found)
    assert len(report["warnings"]) == 1 and report["warnings"][0].startswith("wiring not tested: this Pi has no")
    # asked for by name, the pin-ID scan runs whatever the HAT
    asked = Runner([_rpi_hwid(TT_BOARD)])
    named = _check(TT, tmp_path / "named", found, asked, tests=["wiring"])
    assert [t["test"] for t in named["tests"]] == ["wiring"] and "warnings" not in named
    assert any("identify_pmod_pins.py" in " ".join(c) for c in asked.calls)


def test_an_rp2350_board_that_did_not_say_it_is_a_ttdbv3_is_not_wiring_tested_and_no_pin_is_driven():
    """The SDK knows an earlier RP2350 board with ui_in, uio, the project reset and the clock on other GPIOs."""
    run = Runner([])
    for board in ("TTDBv3 Alpha", "TTDBv3Alpha", None, "TT06+"):
        done = TT.run_script_test("wiring", _host(TT), run, {"mcu": "RP2350", "demoboard": board})
        assert done["result"] == "error" and "pin map is the TTDBv3's" in done["reason"], board
    assert run.calls == []
    for board in ("TTDBv3", "TTDBv3 [3.2]"):
        assert TT.script_values({"mcu": "RP2350", "demoboard": board}) == {
            "controller": "rp2350", "asic_project": "tt_um_factory_test"}  # fmt: skip
    assert TT.script_values({"mcu": "RP2040", "demoboard": None})["controller"] == "rp2040"


@pytest.mark.parametrize("shuttle,project", [("tt03p5", "tt_um_test"), ("tt04", "tt_um_factory_test"),
                                             ("tt08", "tt_um_factory_test")])  # fmt: skip
def test_the_wiring_test_is_told_the_shuttles_loopback_project(shuttle, project):
    """TT03p5 has no tt_um_factory_test; its tt_um_test is the same logic under another name."""
    run = Runner([_wiring_said(0, "ok")])
    TT.run_script_test("wiring", _host(TT), run, {"mcu": "RP2040", "shuttle": shuttle})
    argv = next(c for c in run.calls if any("tt_pmod_wiring.py" in str(a) for a in c))
    assert argv[argv.index("--asic-project") + 1] == project


@pytest.mark.parametrize("found", [TT_FOUND, {**TT_FOUND, "pi_hat": "Pmod HAT Adaptor"}])
def test_a_pi_with_a_pmod_hat_or_whose_hat_is_not_known_is_wiring_tested(tmp_path, monkeypatch, found):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_CHIP_BOARD), _wiring_said(1, WRONG_RIBBON)])
    report = _check(TT, tmp_path, found, run)
    assert report["result"] == "fail" and [t["test"] for t in report["tests"]] == ["sdk", "wiring"]
    assert "wiring" in TT.planned("tt-asic", {}, found) and "wiring" not in TT.not_applicable("tt-asic", found)


def test_a_chip_board_with_another_fault_says_both_and_an_fpga_board_has_no_wiring_test_of_this_kind(
    tmp_path, monkeypatch
):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid({**TT_CHIP_BOARD, "sdk": "1.2.2"}), _wiring_said(1, WRONG_RIBBON)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "fail"
    # a board whose SDK is not one for its chip cannot select the chip's factory test: wiring is not run
    assert report["reason"] == "sdk fail: a tt06 chip needs SDK 2.0.x on an RP2040, and the board runs SDK 1.2.2 " \
                               "on an RP2040; wiring not run: it needs sdk to pass first"  # fmt: skip
    assert report["not_run"] == {"wiring": "it needs sdk to pass first"} and not any(WIRING in " ".join(c)
                                                                                      for c in run.calls)  # fmt: skip
    # the FPGA board's wiring test loads its design (the pin-ID scan): the chip board's script is not run there
    fpga_run = Runner([_rpi_hwid(TT_BOARD)])
    fpga = _check(TT, tmp_path / "fpga", TT_FOUND, fpga_run)
    assert fpga["result"] == "pass" and "not_run" not in fpga
    assert not any(WIRING in " ".join(c) for c in fpga_run.calls)
    assert [t["test"] for t in fpga["tests"]] == ["sdk", "dip-switches", "wiring", "uart", "spram"]


def test_the_report_of_a_chip_board_whose_ribbon_is_wrong_reads_plainly(tmp_path, monkeypatch):
    _installed(monkeypatch)
    board = _check(TT, tmp_path, TT_FOUND, Runner([_rpi_hwid(TT_CHIP_BOARD), _wiring_said(1, WRONG_RIBBON)]))
    report = {"result": "fail", "mode": "tt", "boards": [board]}
    shown = runner.summary(report)
    assert "  tt tt-asic: fail" in shown and "    sdk        pass" in shown
    assert f"    wiring     fail: {WRONG_RIBBON}" in shown
    closing = conclusion.lines(report)
    assert "  tt tt-asic: fail (1 test passed, 1 failed)" in closing
    assert "is not where it should be" in " ".join(closing) and "#the-wiring-test" in " ".join(closing)
    sent = runner.details(report)
    assert sent["board0"] == "tt tt-asic fail" and sent["board0_tests"] == "sdk=pass wiring=fail"
    assert "board0_not_run" not in sent and sent["board0_reason"] == f"wiring fail: {WRONG_RIBBON}"


@pytest.mark.parametrize("said, variant, why", [
    # a chip the SDK release on the board does not know: it could not select a project on it
    ({"sdk": "1.2.2"}, "tt-asic",
     "a tt06 chip needs SDK 2.0.x on an RP2040, and the board runs SDK 1.2.2 on an RP2040"),
    ({"mcu": "RP2350", "sdk": "3.1.0"}, "tt-asic",
     "a tt06 chip needs SDK 2.0.x on an RP2040, and the board runs SDK 3.1.0 on an RP2350"),
    ({"shuttle": "tt03p5", "sdk": "2.0.4"}, "tt-asic",
     "a tt03p5 chip needs SDK 1.2.x on an RP2040, and the board runs SDK 2.0.4 on an RP2040"),
    ({"shuttle": "tt10"}, "tt-asic",
     "no SDK release is recorded as supporting a tt10 chip"),
    # a TT09 chip sits on the RP2350 demo board: an RP2040 saying it carries one is not a board the SDK supports
    ({"shuttle": "tt09"}, "tt-asic",
     "a tt09 chip needs SDK 3.0.x on an RP2350 or SDK 3.1.x on an RP2350, and the board runs SDK 2.0.4 on an RP2040"),
    ({"shuttle": "ttgf0p3", "mcu": "RP2350", "sdk": "3.0.7"}, "tt-asic",
     "a ttgf0p3 chip needs SDK 3.1.x on an RP2350, and the board runs SDK 3.0.7 on an RP2350"),
    ({"mcu": None}, "tt-asic", "the board did not say its microcontroller"),
    ({"sdk": "dev"}, "tt-asic", "the board's SDK release reads 'dev', which is not a release number"),
    # what ttboard.VERSION is on a board with no release file
    ({"sdk": "0.0.0"}, "tt-asic",
     "a tt06 chip needs SDK 2.0.x on an RP2040, and the board runs SDK 0.0.0 on an RP2040"),
    ({"chip": "fpga", "shuttle": None, "mcu": "RP2350", "sdk": "3.0.8", "demoboard": "TTDBv3 [3.2]"}, "tt-fpga",
     "the FPGA breakout needs SDK 3.1.x on an RP2350, and the board runs SDK 3.0.8 on an RP2350"),
])  # fmt: skip
def test_a_board_whose_sdk_is_not_one_for_its_chip_fails_the_sdk_test_with_what_it_said(
    tmp_path, monkeypatch, said, variant, why
):
    _installed(monkeypatch)
    report = _check(TT, tmp_path, TT_FOUND, Runner([_rpi_hwid({**TT_CHIP_BOARD, **said})]))
    assert report["variant"] == variant and report["result"] == "fail"
    assert report["tests"][0]["test"] == "sdk" and report["tests"][0]["reason"] == why
    assert f"sdk fail: {why}" in report["reason"]
    assert any(line.startswith("SDK release: ") for line in report["tests"][0]["output"])


@pytest.mark.parametrize("shuttle, sdk, mcu", [
    ("tt03p5", "1.2.2", "RP2040"), ("tt04", "2.0.4", "RP2040"), ("tt05", "2.0.0", "RP2040"),
    ("tt07", "v2.0.3", "RP2040"), ("tt08", "2.0.4", "RP2040"),
    # the RP2350 demo boards at welland, as each said on 2026-11-25
    ("tt09", "3.0.7", "RP2350"), ("tt09", "3.1.1", "RP2350"),
    ("ttgf0p2", "3.1.1", "RP2350"), ("ttgf0p2", "3.0.7", "RP2350"), ("ttgf0p3", "3.1.1", "RP2350"),
    # board 223925d0950e70a7, as its boot check said on 2026-11-27; 3.1.1 builds its shuttle file in too
    ("ttsky25b", "3.0.7", "RP2350"), ("ttsky25b", "3.1.1", "RP2350"),
])  # fmt: skip
def test_every_chip_the_fleet_has_passes_the_sdk_test_on_the_release_line_for_it(shuttle, sdk, mcu):
    # the commit only matters where dies share the shuttle's name: the two ttgf0p2 boards gave 7416232b, 2026-11-26
    facts = {"chip": "asic", "shuttle": shuttle, "commit": "7416232b", "mcu": mcu, "sdk": sdk}
    result, reason, lines = tt_fpga.sdk_check("tt-asic", facts)
    assert (result, reason) == ("pass", None) and f"supports a {shuttle} chip" in lines[-1]


TTGF0P2 = {**TT_V3_CHIP, "shuttle": "ttgf0p2", "repo": "TinyTapeout/tinytapeout-gf-0p2", "commit": "7416232b"}


def test_the_two_dies_that_say_ttgf0p2_are_told_apart_by_the_rom_commit(tmp_path, monkeypatch):
    """#374: TTGF0p2 and its power-gated variant have the same shuttle name in their ROM and are different chips."""
    _installed(monkeypatch)

    def check(commit):
        said = {**TT_CHIP_BOARD, **TTGF0P2, "commit": commit}
        return _check(TT, tmp_path / str(commit), TT_FOUND, Runner([_rpi_hwid(said)]))

    plain = check("7416232b")
    assert plain["result"] == "pass" and plain["identity"]["tinytapeout_die"] == "ttgf0p2"
    gated = check("ff701baa")
    assert gated["identity"]["shuttle"] == "ttgf0p2" and gated["identity"]["tinytapeout_die"] == "ttgf0p2-powergate"
    assert gated["result"] == "fail"
    assert gated["tests"][0]["reason"] == "no SDK release is recorded as supporting a ttgf0p2-powergate chip"
    for commit in ("12345678", None):
        other = check(commit)
        assert other["result"] == "fail" and other["identity"]["tinytapeout_die"] == "ttgf0p2-unknown"
        assert other["tests"][0]["reason"] == (
            f"the chip's ROM says ttgf0p2, the name of 2 different dies, and its commit is {commit or 'not given'}, "
            "which is neither 7416232b (ttgf0p2) nor ff701baa (ttgf0p2-powergate)")  # fmt: skip


def test_a_shuttle_name_that_is_one_dies_alone_needs_no_commit():
    assert tt_fpga.die("tt07", None) == "tt07" and tt_fpga.die(None, None) is None
    assert all(len(c) == 8 and c == c.lower() for dies in tt_fpga.DIES.values() for c in dies)


def test_single_tests_asked_of_a_chip_board_are_refused_and_nothing_is_loaded(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_CHIP_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run, tests=["uart"])
    assert report["result"] == "error" and report["variant"] == "tt-asic" and _nothing_loaded(report, run)
    assert report["reason"] == "the board is a tt-asic: uart is for a tt-fpga, so nothing was loaded"
    assert report["tests"] == [] and "not_run" not in report
    # an empty list names no test: nothing is refused, and the whole check runs, its wiring test too
    none = _check(TT, tmp_path / "none", TT_FOUND, Runner([_rpi_hwid(TT_CHIP_BOARD)]), tests=[])
    assert [t["test"] for t in none["tests"]] == ["sdk", "wiring"] and none["result"] == "pass"


def test_an_fpga_board_whose_sdk_test_fails_still_has_its_designs_loaded_and_tested(tmp_path, monkeypatch):
    _installed(monkeypatch)
    report = _check(TT, tmp_path, TT_FOUND, Runner([_rpi_hwid({**TT_BOARD, "sdk": "3.0.8"})]))
    assert [(t["test"], t["result"]) for t in report["tests"]] == [("sdk", "fail"), ("dip-switches", "pass"),
                                                                    ("wiring", "pass"), ("uart", "pass"),
                                                                    ("spram", "pass")]  # fmt: skip
    assert report["result"] == "fail" and report["reason"].startswith("sdk fail: the FPGA breakout needs SDK 3.1.x")


def test_rpi_hwid_gives_shuttles_in_lower_case_and_unknown_as_none_which_is_what_the_table_is_keyed_by():
    """rpi-hwid's tinytapeout_verdict() lower-cases the ROM's shuttle and gives None for "unknown" (read in
    mithro/rpi-hwid src/rpi_hwid/tinytapeout.py at 7d871be), so SDK_SUPPORTED holds lower-case names only."""
    shuttles = [s for row in tt_fpga.SDK_SUPPORTED for s in row[1] if s]
    assert shuttles and all(s == s.lower() and s != "unknown" for s in shuttles)


def test_single_tests_asked_of_an_fpga_board_run_alone(tmp_path, monkeypatch):
    _installed(monkeypatch)
    report = _check(TT, tmp_path, TT_FOUND, Runner([_rpi_hwid(TT_BOARD)]), tests=["uart"])
    assert report["result"] == "pass" and [t["test"] for t in report["tests"]] == ["uart"]


def test_a_chip_board_whose_shuttle_could_not_be_read_has_no_variant(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid({**TT_CHIP_BOARD, "shuttle": None})])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "error" and report["variant"] is None and _nothing_loaded(report, run)
    assert report["reason"] == f"{tt_fpga.NOT_SAID}: it has a Tiny Tapeout chip whose shuttle could not be read"


def test_an_rp2_in_its_boot_loader_fails_as_not_running_the_firmware_and_its_port_is_left_alone(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner()
    report = _check(TT, tmp_path, {**TT_FOUND, "usb_id": "2e8a:0003"}, run)
    assert report["result"] == "fail" and report["variant"] is None and _nothing_loaded(report, run)
    assert report["reason"] == f"{tt_fpga.NOT_TT_FIRMWARE}: it is in its USB boot loader (2e8a:0003)"
    assert not any(MAIN_PY in " ".join(c) or "rpi-hwid" in " ".join(c) for c in run.calls)


def test_a_variant_asked_for_that_the_board_does_not_say_it_is_loads_nothing(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_CHIP_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run, variant="tt-fpga")
    assert report["result"] == "error" and _nothing_loaded(report, run)
    assert "--variant tt-fpga was asked for, but the board says it is a tt-asic" in report["reason"]
    agreed = Runner([_rpi_hwid(TT_BOARD)])
    assert _passed_what_it_has(_check(TT, tmp_path / "again", TT_FOUND, agreed, variant="tt-fpga"))


def test_only_an_rp2_that_can_be_a_demo_board_is_a_tiny_tapeout_board(tmp_path):
    """MicroPython's USB serial (0005, 000f: the two ids the fpgas-tt udev rule matches) or the boot loader
    (0003): not a debug probe (000c) or anything else of Raspberry Pi's, which until #124 was called a tt-fpga."""
    usb = _usb(tmp_path, **{"1-1": ("2e8a", "000c", "PROBE"), "1-2": ("2e8a", "000f", "A"),
                            "1-3": ("2e8a", "0003", None), "1-4": ("2e8a", "0005", "B"),
                            "1-5": ("2e8a", "00c0", "HUB")})  # fmt: skip
    found = TT.spot(_host(TT), usb, [])
    assert [(f["usb"], f["usb_id"], f["variant"]) for f in found] == [
        ("1-2", "2e8a:000f", None), ("1-3", "2e8a:0003", None), ("1-4", "2e8a:0005", None)]  # fmt: skip


# -- what the check leaves running (#139) ------------------------------------------------------------------

DISPLAY = "tt-display-tt-fpga/tt_fpga_platform.bin"


def _loads(run):
    """The designs that went to the board, in order: by openFPGALoader, or by the UART test's bridge."""
    return [c[5 if c[:3] == TT_LOAD else 3].rsplit("/", 2)[-2] for c in run.calls
            if c[:3] == TT_LOAD or "tt_test_wrapper.py" in " ".join(c)]  # fmt: skip


def test_the_check_of_an_fpga_board_ends_by_leaving_the_display_design_running(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert _passed_what_it_has(report) and "warnings" not in report
    assert report["left_running"] == {"design": "display", "bitstream": DISPLAY}
    # it is the last thing sent to the board: after every test, and nothing follows it but the bridge's start
    assert _loads(run) == ["tt-display-tt-fpga", "pmod-pin-id-tt-fpga", "uart-test-tt-fpga", "spram-test-tt-fpga",
                           "tt-display-tt-fpga"]  # fmt: skip
    last = run.calls[-2]
    assert last == [*TT_LOAD, "-d", "/dev/ttyACM0", last[5]] and last[5].endswith(DISPLAY) and _restarted_last(run)
    # it is no test: not in the tests, and nothing is run to read it
    assert [t["test"] for t in report["tests"]] == ["sdk", "dip-switches", "wiring", "uart", "spram"]
    assert "display" not in TT.tests
    shown = runner.summary({"result": "pass", "mode": "tt", "boards": [report]})
    assert f"    left running: the display design ({DISPLAY})" in shown and "WARNING" not in shown
    sent = runner.details({"result": "pass", "mode": "tt", "boards": [report]})
    assert sent["board0_left_running"] == "display" and "board0_warnings" not in sent


def test_a_display_design_that_cannot_be_loaded_is_a_warning_not_the_boards_result(tmp_path, monkeypatch):
    """The board was tested before it; the design is for the camera. But it is said, in the report and the event."""
    _installed(monkeypatch)
    run = Runner([(DISPLAY, [(0, TT_LOADED), (1, "ERROR: no device found on /dev/ttyACM0")]), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "pass" and "reason" not in report and "left_running" not in report
    assert report["warnings"] == [
        "the display design, which the check leaves running, could not be loaded (loading it failed (exit 1): "
        "ERROR: no device found on /dev/ttyACM0): the board is left as its last test left it"]  # fmt: skip
    assert [t["result"] for t in report["tests"]] == ["pass", "pass", "pass", "pass", "pass"] and _restarted_last(run)
    whole = {"result": "pass", "mode": "tt", "boards": [report]}
    assert "    WARNING: the display design, which the check leaves running, could not" in runner.summary(whole)
    assert runner.details(whole)["board0_warnings"] == report["warnings"][0]
    # a damaged or absent file is the same warning, and nothing is sent to the board for it; the DIP switch read,
    # which needs that design under it (#166), is an error then: the switches were not read
    images = _install(tmp_path / "damaged", TT, corrupt=DISPLAY)
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = TT.check(_host(TT), TT_FOUND, {"images": images}, runner=run)
    assert report["result"] == "error" and "does not match its manifest" in report["warnings"][0]
    dip = report["tests"][1]
    assert dip["test"] == "dip-switches" and dip["result"] == "error" and "does not match its manifest" in dip["reason"]
    assert _loads(run) == ["pmod-pin-id-tt-fpga", "uart-test-tt-fpga", "spram-test-tt-fpga"]


def test_an_spram_that_fails_fails_the_board_in_the_designs_words_and_no_answer_is_an_error(tmp_path, monkeypatch):
    """#343: test_spram.py's last "SPRAM:" line is the reason; its exit 2 (the design never answered) is an error."""
    _installed(monkeypatch)
    said = "SPRAM: FAIL at 0x10008000 read 0x00000000 expected 0x00004000"
    run = Runner([("test_spram.py", (1, f"Opening /dev/pts/3 at 115200 baud...\n{said}\n")), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    spram = report["tests"][-1]
    assert (spram["test"], spram["result"]) == ("spram", "fail") and spram["reason"] == said[len("SPRAM: ") :]
    assert report["result"] == "fail" and report["reason"] == f"spram fail: {said[len('SPRAM: ') :]}"
    silent = "SPRAM: no answer from the SPRAM test design in 15 s: nothing was tested"
    run = Runner([("test_spram.py", (2, silent)), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path / "silent", TT_FOUND, run)
    assert report["tests"][-1]["result"] == "error" and report["result"] == "error"
    assert report["reason"] == "spram error: no answer from the SPRAM test design in 15 s: nothing was tested"


def test_the_display_design_is_left_after_single_tests_and_after_a_failed_test_too(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run, tests=["wiring"])
    assert _loads(run) == ["pmod-pin-id-tt-fpga", "tt-display-tt-fpga"]
    assert report["left_running"]["design"] == "display"
    run = Runner([("tt_test_wrapper.py", (1, "could not enter raw repl")), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path / "failed", TT_FOUND, run)
    assert report["result"] == "fail" and report["left_running"]["design"] == "display"
    assert _loads(run)[-1] == "tt-display-tt-fpga"


def test_a_load_that_times_out_is_a_warning_and_a_failing_boards_closing_lines_keep_it_apart(tmp_path, monkeypatch):
    _installed(monkeypatch)
    # the display design is loaded twice: for the DIP switch read first (it loads), and last (it times out)
    run = Runner([(DISPLAY, [(0, TT_LOADED), core.Problem("error", "openFPGALoader did not finish within 300 s")]),
                  ("tt_test_wrapper.py", (1, "could not enter raw repl")), _rpi_hwid(TT_BOARD)])  # fmt: skip
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "fail" and "did not finish within 300 s" in report["warnings"][0]
    assert "did not finish" not in report["reason"]  # the warning is not a reason the board failed
    closing = conclusion.lines({"result": "fail", "mode": "tt", "boards": [report]})
    assert sum(line.startswith("    warning (not why it did not pass): the display design") for line in closing) == 1


def test_nothing_is_left_running_on_a_board_that_did_not_say_it_is_an_fpga_board(tmp_path, monkeypatch):
    """The display design is an FPGA bitstream: it goes only to a board that said it carries the FPGA."""
    _installed(monkeypatch)
    for said in (TT_CHIP_BOARD, {**TT_CHIP_BOARD, "shuttle": None}):
        run = Runner([_rpi_hwid(said)])
        report = _check(TT, tmp_path / str(said["shuttle"]), TT_FOUND, run)
        assert _loads(run) == [] and "left_running" not in report and "warnings" not in report
    assert set(TT.left_running) == {"tt-fpga"} and not any(b.left_running for b in (ARTY, NETV2, FOMU))


def test_the_bitstreams_package_holds_the_display_design_and_the_debug_listing_shows_it(tmp_path, capsys):
    assert ("display", "tt-fpga", DISPLAY) in TT.artifacts()
    assert len(TT.artifacts()) == len(TT.tests) + 1 and len(ARTY.artifacts()) == len(ARTY.tests) * len(ARTY.variants)
    images = _install(tmp_path, TT)
    args = cli.argparse.Namespace(command="list", images=images, variant=None, port=None)
    assert debug.run(TT, args) == 0
    assert f"display    tt-fpga  left running {DISPLAY}" in capsys.readouterr().out


def test_two_demo_boards_on_one_pi_are_both_an_error_and_neither_is_touched(tmp_path, monkeypatch):
    """#124: the check has one port for a demo board, so with two it does not know which one it would talk to."""
    _installed(monkeypatch)
    usb = _usb(tmp_path, **{"1-2": ("2e8a", "0005", "A"), "1-4": ("2e8a", "0005", "B"),
                            "1-1": ("2e8a", "000c", "PROBE")})  # fmt: skip
    found = TT.spot(_host(TT), usb, [])
    assert [(f["usb"], f["beside"]) for f in found] == [("1-2", ["1-4"]), ("1-4", ["1-2"])]
    for one in found:
        run = Runner([_rpi_hwid(TT_BOARD)])
        report = _check(TT, tmp_path / one["usb"], one, run)
        assert report["result"] == "error" and report["variant"] is None and _nothing_loaded(report, run)
        assert report["reason"] == tt_fpga.ONE_PORT.format(n=2, port="/dev/ttyACM0")
        assert report["reason"].startswith("2 Raspberry Pi RP2 boards that can be Tiny Tapeout demo boards")
        assert not any(MAIN_PY in " ".join(c) or SDK_START in " ".join(c) or "rpi-hwid" in " ".join(c)
                       for c in run.calls)  # fmt: skip
        assert report["identity"]["serial"] == one["serial"] and report["found"]["beside"]
    # one board alone has no such key, and is checked as before
    (tmp_path / "one").mkdir()
    (alone,) = TT.spot(_host(TT), _usb(tmp_path / "one", **{"1-2": ("2e8a", "0005", "A")}), [])
    assert "beside" not in alone


def test_no_other_board_settles_its_variant_late():
    """The hook is the Tiny Tapeout board's alone: every other board's check runs as it did."""
    assert TT.variant_from_board and not any(b.variant_from_board for b in (ARTY, NETV2, FOMU))
    assert not any(b.fact_tests or b.pending or b.script_tests for b in (ARTY, NETV2))
    assert FOMU.fact_tests_for("evt") == ["header", "foboot"] and not (FOMU.pending or FOMU.script_tests)
    # a variant no bitstream is for is checked by its fact and script tests, which load nothing; none is pending
    assert TT.fact_tests_for("tt-asic") == ["sdk"] and "tt-asic" not in TT.variants
    assert TT.script_tests_for("tt-asic") == ["wiring"] and TT.script_tests_for("tt-fpga") == []
    # the FPGA board's wiring test loads a design (TT.tests); the chip board's is a script test, run only there
    assert TT.pending == {} and TT.tests["wiring"]["artifact"].startswith("pmod-pin-id-")


def test_a_chip_board_whose_demo_board_was_not_detected_is_still_a_tt_asic(tmp_path, monkeypatch):
    """rpi-hwid gives null for a demo board the SDK did not detect: on an FPGA board that is a failed read, on a
    chip board it is not, and the chip and shuttle the board did say are kept."""
    _installed(monkeypatch)
    run = Runner([_rpi_hwid({**TT_CHIP_BOARD, "demoboard": None, "mcu": None})])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["variant"] == "tt-asic" and "tinytapeout_error" not in report["identity"]
    assert report["identity"]["shuttle"] == "tt06" and report["identity"]["demoboard"] is None
    assert tt_fpga.tinytapeout_fields("E661", Runner([_rpi_hwid({**TT_CHIP_BOARD, "chip": None})])) == {
        "tinytapeout_error": "rpi-hwid tinytapeout --json --no-stop-service: rpi-hwid could not read chip"}  # fmt: skip


def test_an_fpga_board_with_no_bitstreams_is_an_error_identified_once_and_nothing_is_loaded(tmp_path, monkeypatch):
    _installed(monkeypatch)
    events = []
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = TT.check(_host(TT), TT_FOUND, {"images": tmp_path / "none", "event": lambda s, d: events.append(s)},
                      runner=run)  # fmt: skip
    assert report["result"] == "error" and report["variant"] == "tt-fpga" and _nothing_loaded(report, run)
    assert events == ["fpga-board-identified"] and report["identity"]["chip"] == "fpga"
    assert _restarted_last(run)


def test_a_test_the_tt_board_does_not_have_is_an_error_before_the_board_is_touched(tmp_path, monkeypatch):
    _installed(monkeypatch)
    run = Runner([_rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run, tests=["nonesuch"])
    assert report["result"] == "error" and "has no test nonesuch" in report["reason"] and run.calls == []
    assert report["variant"] is None and "variant" not in report["identity"]


def test_by_hand_the_debug_tool_does_not_guess_a_tt_boards_variant():
    import argparse

    from fpgas_online_verify import debug

    with pytest.raises(core.Problem, match="pass --variant \\(tt-fpga\\)"):
        debug._variant(TT, _host(TT), argparse.Namespace(variant=None))
    assert debug._variant(TT, _host(TT), argparse.Namespace(variant="tt-fpga")) == "tt-fpga"
    assert debug._variant(FOMU, _host(FOMU), argparse.Namespace(variant=None)) == "evt"


# -- the DIP switches (#166) -----------------------------------------------------------------------------------


def test_the_dip_switches_are_read_first_under_the_display_design_and_one_on_fails_the_board(tmp_path, monkeypatch):
    _installed(monkeypatch)
    said = "DIP_SWITCHES: switch 4 is on: set all DIP switches off"
    run = Runner([("tt_dip_switches.py", (1, f"{said}\n")), _rpi_hwid(TT_BOARD)])
    report = _check(TT, tmp_path, TT_FOUND, run)
    assert report["result"] == "fail"
    dip = report["tests"][1]
    assert dip == {**dip, "test": "dip-switches", "result": "fail", "bitstream": DISPLAY,
                   "reason": "switch 4 is on: set all DIP switches off"}  # fmt: skip
    # the display design went to the board (openFPGALoader leaves the RP2350's pins high-impedance), then the read,
    # on the board's port
    load = next(c for c in run.calls if c[:3] == TT_LOAD)
    read = next(c for c in run.calls if "tt_dip_switches.py" in " ".join(c))
    assert load == [*TT_LOAD, "-d", "/dev/ttyACM0", load[5]] and load[5].endswith(DISPLAY)
    assert read[2:] == ["/dev/ttyACM0"]
    assert (
        run.calls.index(load)
        < run.calls.index(read)
        < run.calls.index(next(c for c in run.calls if "pmod-pin-id" in " ".join(c)))
    )
    # nothing is stopped for its port: the RP2350's USB serial has no login console
    assert not any("serial-getty" in " ".join(c) for c in run.calls)
    assert "dip-switches fail: switch 4 is on: set all DIP switches off" in runner.summary(
        {"result": "fail", "mode": "tt", "boards": [report]}
    )


def test_dip_switches_that_could_not_be_read_are_an_error_with_the_scripts_reason(tmp_path, monkeypatch):
    _installed(monkeypatch)
    said = "DIP_SWITCHES: the DIP switches could not be read from the board (exit 1): no device"
    run = Runner([("tt_dip_switches.py", (2, f"{said}\n")), _rpi_hwid(TT_BOARD)])
    dip = _check(TT, tmp_path, TT_FOUND, run)["tests"][1]
    assert (dip["result"], dip["reason"]) == ("error", said.removeprefix("DIP_SWITCHES: "))
    # a script that dies without its last word is the plain fail it always was
    run = Runner([("tt_dip_switches.py", (1, "Traceback (most recent call last):\n")), _rpi_hwid(TT_BOARD)])
    dip = _check(TT, tmp_path / "again", TT_FOUND, run)["tests"][1]
    assert (dip["result"], dip["reason"]) == ("fail", "the test exited 1")


def test_a_pin_id_failure_keeps_the_routing_it_read_as_its_reason(tmp_path):
    """The registry and the board page keep only the reason: "the test exited 1" lost which connector each HAT
    connector reads (every Welland Arty, 2026-10-04; test-designs issue #58)."""
    said = "PIN-ID: 0/24 pins match: HAT JA reads Arty JC, HAT JB reads Arty JD, HAT JC reads Arty JB"
    run = Runner([("identify_pmod_pins.py", (1, f"| GPIO8 | ... |\n{said}\nRESULT: FAIL\n"))],
                 flash=b"\x5a" * ARTY.flash_region["a7-35"])  # fmt: skip
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    pin_id = next(t for t in report["tests"] if t["test"] == "wiring")
    assert (pin_id["result"], pin_id["reason"]) == ("fail", said.removeprefix("PIN-ID: "))
    assert report["reason"] == f"wiring fail: {said.removeprefix('PIN-ID: ')}"
    assert TT.tests["wiring"]["says"] == ARTY.tests["wiring"]["says"] == "PIN-ID:"


def test_an_ethernet_failure_keeps_the_step_that_failed_as_its_reason(tmp_path):
    """The reason "the test exited 1" did not say whether the link, ARP or ping failed (test-designs issue #333)."""
    said = "ETHERNET: no link on eth1 after 60 s, so ARP and ping were not tried"
    run = Runner([("test_ethernet.py", (1, f"  Link: FAIL (no carrier on eth1 after 60s)\n{said}\n"))],
                 flash=b"\x5a" * ARTY.flash_region["a7-35"])  # fmt: skip
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    ethernet = next(t for t in report["tests"] if t["test"] == "ethernet")
    assert (ethernet["result"], ethernet["reason"]) == ("fail", said.removeprefix("ETHERNET: "))
    assert ARTY.tests["ethernet"]["says"] == NETV2.tests["ethernet"]["says"] == "ETHERNET:"


def test_an_ethernet_test_that_could_not_run_is_an_error_with_its_reason(tmp_path):
    """The script exits 2 when an `ip` command or the UART fails before it can test anything (issue #334)."""
    said = "ETHERNET: could not read the BIOS on /dev/ttyUSB1: [Errno 2] could not open port /dev/ttyUSB1"
    run = Runner([("test_ethernet.py", (2, f"{said}\n"))], flash=b"\x5a" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    ethernet = next(t for t in report["tests"] if t["test"] == "ethernet")
    assert (ethernet["result"], ethernet["reason"]) == ("error", said.removeprefix("ETHERNET: "))


# -- #347: the foboot from before the reset is not the one after it -----------------------------------------


def test_the_foboot_from_before_the_reset_still_listed_is_waited_out(monkeypatch):
    """15 Oct 2026, the welland Fomu: right after the header reset the old foboot was still listed (foboot_seconds
    0.0), the wait ended, and the DFU load found no device. Now the wait ends only on a new enumeration."""
    now, looks = [0.0], [0]

    def devices():  # the old one (devnum 5) for two looks, then gone for one, then back as devnum 6
        looks[0] += 1
        if looks[0] <= 3:  # the look before the reset, and two after it
            return [{**FOBOOT_USB, "devnum": "5"}]
        return [] if looks[0] == 4 else [{**FOBOOT_USB, "devnum": "6"}]

    monkeypatch.setattr(fomu, "usb_devices", devices)
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    found = {"variant": "evt"}
    FOMU.port_facts(_host(FOMU), found, Runner([("fomu_header_id.py", _says(FOMU_READING))]))
    assert found["foboot_before_reset"] is True and found["foboot_seconds"] == 1.5 and found["usb"] == "1-1.2"


def test_a_foboot_that_never_leaves_usb_fails_foboot_and_says_so(tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(fomu, "usb_devices", lambda: [{**FOBOOT_USB, "devnum": "5"}])  # never re-enumerates
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    foboot = next(t for t in report["tests"] if t["test"] == "foboot")
    assert foboot["result"] == "fail" and fomu.STALE in foboot["reason"]
    assert not any(c[:3] == ["openFPGALoader", "-b", "fomu"] for c in run.calls)  # nothing was loaded over DFU


def test_the_closing_reset_waits_for_a_new_foboot_too(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(fomu, "usb_devices", lambda: [{**FOBOOT_USB, "devnum": "5"}])
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    after = FOMU.reset_to_foboot(_host(FOMU), Runner([("fomu_header_id.py", _says(FOMU_READING))]))
    assert after["result"] == "fail" and fomu.STALE in after["reason"]


def test_usb_devices_reads_each_devices_number(tmp_path):
    dev = tmp_path / "1-1.2"
    dev.mkdir()
    for name, value in (("idVendor", "1209"), ("idProduct", "5bf0"), ("devnum", "7")):
        (dev / name).write_text(value + "\n")
    assert core.usb_devices(tmp_path) == [{"vendor": "1209", "product": "5bf0", "serial": None, "path": "1-1.2",
                                           "devnum": "7"}]  # fmt: skip


# -- what each board's check should run (checks.py, #340) ------------------------------------------------------

EVERY_VARIANT = [(b, v) for b in (ARTY, NETV2, FOMU) for v in b.variants]
EVERY_VARIANT += [(TT, "tt-fpga"), (TT, "tt-asic"), (TT, None), (ACORN, "cle-215+")]


@pytest.mark.parametrize("board, variant", EVERY_VARIANT)
def test_every_board_type_answers_for_every_common_check(board, variant):
    """Tim, 15 Oct 2026: "*Anything* which has an FPGA should be getting jtag, anything which has wires should be
    getting wiring, etc." Each common check is planned, or not applicable with a reason; never both, never neither."""
    planned, cannot = board.planned(variant, {}), board.not_applicable(variant)
    assert set(checks.COMMON) - set(planned) == set(cannot), (board.name, variant)
    assert not set(planned) & set(cannot)
    assert all(why and len(why) < 300 for why in cannot.values())  # the site cuts a value at 300
    assert set(cannot) <= set(checks.COMMON)
    assert all(t in checks.GROUP_OF for t in planned)  # a KeyError in the report otherwise


def test_every_test_a_board_can_report_has_a_group():
    names = {t for b in (ARTY, NETV2, FOMU, TT) for t in [*b.tests, *b.fact_tests, *b.script_tests]}
    names |= {"jtag", FOMU.closing_test, *ACORN.planned(None, {"power_cycle_check": True})}
    assert names - set(checks.GROUP_OF) == set()
    assert set(checks.GROUP_OF.values()) == set(checks.GROUPS)


def test_basic_holds_only_the_checks_every_board_answers_for():
    """Tim, 16 Oct 2026 (coord-74, #361): "Why is `header` in basic when it appears to be fomu only?" A check one board
    type runs on hardware of its own is board-specific; basic is the common checks a board gets first."""
    basic = {t for t, g in checks.GROUP_OF.items() if g == "basic"}
    assert basic and basic <= set(checks.COMMON)
    assert checks.GROUP_OF["header"] == "board-specific"


def test_jtag_is_planned_on_every_board_with_jtag_and_wiring_on_every_board_with_cabling():
    assert [b.planned(v)[0] for b, v in ((ARTY, "a7-35"), (NETV2, "a7-35"), (NETV2, "a7-100"))] == ["jtag"] * 3
    assert "jtag" in ACORN.planned(None, {})
    assert "wiring" in ARTY.planned("a7-35") and "wiring" in TT.planned("tt-fpga") and "wiring" in TT.planned("tt-asic")
    assert "no JTAG port" in FOMU.not_applicable("evt")["jtag"] and "foboot" in FOMU.not_applicable("evt")["jtag"]
    assert "RP2350" in TT.not_applicable("tt-fpga")["jtag"]


def test_the_plans_in_running_order():
    assert ARTY.planned("a7-35") == ["jtag", "uart", "ddr", "flash", "ethernet", "wiring"]
    assert NETV2.planned("a7-100") == ["jtag", "uart", "ddr", "flash", "ethernet", "wiring"]
    assert FOMU.planned("evt") == ["header", "foboot", "header-load", "uart", "flash", "wiring", "foboot-after"]
    assert ACORN.planned(None, {}, {"variant": "cle-215+"})[-1] == "wiring"
    assert TT.planned("tt-fpga") == ["sdk", "dip-switches", "wiring", "uart", "spram"]
    assert TT.planned("tt-asic") == ["sdk", "wiring"] and TT.planned(None) == ["sdk", "wiring"]


def test_an_arty_reports_its_jtag_read_as_its_first_test_and_its_reason_once(tmp_path):
    run = Runner([("--detect", (0, _scan(0x13631093)))], flash=b"\0" * ARTY.flash_region["a7-35"])
    report = _check(ARTY, tmp_path, ARTY_FOUND, run)
    jtag = report["tests"][0]
    assert jtag["test"] == "jtag" and jtag["result"] == "fail" and jtag["reason"] == report["jtag"]["reason"]
    assert report["reason"].count("jtag fail:") == 1


def test_a_test_not_written_yet_is_not_run_with_its_issue_and_fails_the_board(tmp_path, monkeypatch):
    """Tim, coord-64 (16 Oct 2026): "Fail until tested"."""
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-35"])
    report = _check(NETV2, tmp_path, _netv2_found("0x0362d093"), run)
    assert report["result"] == "fail", report
    assert report["reason"] == "ethernet not run: no boot-check test yet: fpgas.online-test-designs #341"
    assert report["not_run"] == {"ethernet": "no boot-check test yet: fpgas.online-test-designs #341"}
    assert [t["test"] for t in report["tests"]] == ["jtag", "uart", "ddr", "flash"]
    assert all(t["result"] == "pass" for t in report["tests"])  # the tests it has still run and are reported
    # the switch off: the board keeps its result
    monkeypatch.setattr(checks, "UNTESTED_FAILS", False)
    report = _check(NETV2, tmp_path, _netv2_found("0x0362d093"), run)
    assert report["result"] == "pass", report


def test_a_fomu_whose_header_failed_says_why_its_closing_reset_was_not_run(tmp_path, fomu_usb):
    fomu_usb.append(FOBOOT_USB)
    run = Runner([("fomu_header_id.py", _says({**FOMU_READING, "cdone_in_reset": 1, "flash": None}))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    assert report["not_run"]["foboot-after"] == "it needs header to pass first"
    assert report["not_run"]["header-load"] == "it needs header to pass first"


def test_a_card_the_acorn_module_names_as_another_board_has_no_acorn_plan():
    """A PCIe Screamer or a PicoEVB is found by the Acorn module and named (check.OTHER_BOARDS): it gets none of the
    Acorn's tests or reasons (the site then says what it does for a board with no plan)."""
    other = {"variant": "cle-215+", "title": "PCIe Screamer (PCILeech image)"}
    assert ACORN.planned(None, {}, other) == [] and ACORN.not_applicable(None, other) == {}
    assert ACORN.planned(None, {}, {"variant": "cle-215+"})[0] == "pcie-link"


def test_a_long_stopped_reason_is_cut_to_what_the_site_keeps_and_says_so(tmp_path):
    long = "x" * 400
    assert (
        checks.stopped(long).startswith("the check stopped before it: xxx")
        and len(checks.fit(checks.stopped(long))) == 300
    )
    assert checks.fit(checks.stopped(long)).endswith(checks.CUT) and checks.fit("short") == "short"


# -- wiring derived from the tests that cover each wire (checks.derive) -----------------------------------------


def test_every_board_with_wires_plans_wiring():
    """Tim, 15 Oct 2026: "anything which has wires should be getting wiring": a pin-by-pin test (Arty, TT FPGA, TT
    chip), or derived from the tests that cover each wire (NeTV2, Fomu, Acorn)."""
    for board, variant in [(ARTY, "a7-35"), (NETV2, "a7-35"), (NETV2, "a7-100"), (FOMU, "evt"), (TT, "tt-fpga"),
                           (TT, "tt-asic"), (ACORN, "cle-215+")]:  # fmt: skip
        assert "wiring" in board.planned(variant, {}, {"variant": variant}), board.name
        assert "wiring" not in board.not_applicable(variant, {"variant": variant})
    assert set(NETV2.derived("a7-35")["wiring"][0]) == {"jtag", "uart"}
    assert set(FOMU.derived("evt")["wiring"][0]) == {"header", "uart"}
    assert set(ACORN.derived(None, {})["wiring"][0]) == {"jtag", "p2-uart", "p2-serial", "p2-gpio"}
    assert ARTY.derived("a7-35") == {} and TT.derived("tt-fpga") == {}  # a pin-by-pin test of their own


def _derived(tests, not_run=None):
    report = {"tests": [{"test": t, "result": r} for t, r in tests], **({"not_run": not_run} if not_run else {})}
    checks.derive(report, {"wiring": (("jtag", "p2-uart", "p2-serial"), "its two cables")})
    return report


def test_derived_wiring_passes_when_every_source_passed():
    wiring = _derived([("jtag", "pass"), ("p2-uart", "pass"), ("p2-serial", "pass")])["tests"][-1]
    assert wiring == {"test": "wiring", "from": ["jtag", "p2-uart", "p2-serial"], "about": "its two cables",
                      "result": "pass"}  # fmt: skip


def test_derived_wiring_takes_the_first_source_that_did_not_pass():
    wiring = _derived([("jtag", "pass"), ("p2-uart", "fail"), ("p2-serial", "error")])["tests"][-1]
    assert (wiring["result"], wiring["reason"]) == ("fail", "p2-uart fail")
    wiring = _derived([("jtag", "error"), ("p2-uart", "pass")])["tests"][-1]  # p2-serial not run, but jtag erred
    assert (wiring["result"], wiring["reason"]) == ("error", "jtag error")


def test_derived_wiring_is_not_run_when_a_source_did_not_run():
    report = _derived([("jtag", "pass"), ("p2-uart", "pass")], not_run={"p2-serial": "golden image"})
    assert "wiring" not in [t["test"] for t in report["tests"]]
    assert report["not_run"]["wiring"] == "it is derived from jtag, p2-uart, p2-serial: p2-serial did not run"


def test_a_netv2_check_reports_its_wiring_from_jtag_and_uart(tmp_path):
    run = Runner(flash=b"\0" * NETV2.flash_region["a7-35"])
    found = _netv2_found("0x0362d093")
    report = _check(NETV2, tmp_path, found, run)
    runner.plan(NETV2, report, found, {})
    wiring = report["tests"][-1]
    assert wiring["test"] == "wiring" and wiring["result"] == "pass" and wiring["from"] == ["jtag", "uart"]
    flat = runner.details({"result": report["result"], "boards": [report]})
    assert "wiring=pass" in flat["board0_tests"]
    assert flat["board0_wiring_from"] == "its wires to the Pi are the header's JTAG lines (jtag) and UART lines (uart)"


def test_a_fomu_whose_foboot_failed_has_its_wiring_not_run_and_its_result_unchanged(tmp_path, fomu_usb):
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("openFPGALoader", (1, "no device found"))])
    found = {"variant": "evt"}
    report = _check(FOMU, tmp_path, found, run)
    before = report["result"]
    runner.plan(FOMU, report, found, {})
    assert report["result"] == before
    assert report["not_run"]["wiring"] == "it is derived from header, uart: uart did not run"


def test_an_acorn_setup_without_p2_gpio_wires_derives_its_wiring_from_the_wires_it_has():
    report = {"tests": [{"test": t, "result": "pass"} for t in ("jtag", "p2-uart", "p2-serial")],
              "not_run": {"p2-gpio": "J5 and H5 are not wired on the blade setup"}, "unwired": ["p2-gpio"]}  # fmt: skip
    checks.derive(report, ACORN.derived(None, {}))
    wiring = report["tests"][-1]
    assert wiring["test"] == "wiring" and wiring["result"] == "pass" and "wiring" not in report["not_run"]


def test_a_failed_derived_wiring_does_not_change_the_board_result():
    report = {"result": "fail", "tests": [{"test": "jtag", "result": "pass"}, {"test": "uart", "result": "fail"}]}
    checks.derive(report, NETV2.derived("a7-35"))
    assert report["result"] == "fail" and report["tests"][-1]["reason"] == "uart fail"


def test_a_card_named_as_another_board_derives_nothing():
    assert ACORN.derived(None, {"variant": "cle-215+", "title": "PicoEVB"}) == {}


def _fomu_usb_looks(monkeypatch, looks):
    """usb_devices() gives each list in `looks` in turn, then the last one for ever; the clock moves with the waits."""
    now = [0.0]
    monkeypatch.setattr(fomu, "usb_devices", lambda: looks.pop(0) if len(looks) > 1 else looks[0])
    monkeypatch.setattr(fomu, "_clock", lambda: now[0])
    monkeypatch.setattr(fomu, "_sleep", lambda s: now.__setitem__(0, now[0] + s))


def test_a_closing_reset_with_foboot_listed_before_it_passes_on_the_new_one(monkeypatch):
    """fpgas-fomu-debug reset on a Fomu already in foboot: the old one is listed before, a new one after."""
    _fomu_usb_looks(monkeypatch, [[{**FOBOOT_USB, "devnum": "5"}], [{**FOBOOT_USB, "devnum": "5"}],
                                  [{**FOBOOT_USB, "devnum": "6"}]])  # fmt: skip
    after = FOMU.reset_to_foboot(_host(FOMU), Runner([("fomu_header_id.py", _says(FOMU_READING))]))
    assert after["result"] == "pass" and "back on USB 0.5 s" in after["output"][0]


def test_a_foboot_that_does_not_come_back_is_not_called_stale(monkeypatch):
    _fomu_usb_looks(monkeypatch, [[]])  # nothing before (a test design ran), nothing after
    run = Runner([("fomu_header_id.py", _says(FOMU_READING)), ("journalctl", (0, ""))])
    after = FOMU.reset_to_foboot(_host(FOMU), run)
    assert after["result"] == "fail" and "did not come back" in after["reason"] and fomu.STALE not in after["reason"]


def test_a_foboot_whose_device_number_cannot_be_read_is_an_error_said_not_a_timeout(tmp_path, monkeypatch):
    _fomu_usb_looks(monkeypatch, [[{**FOBOOT_USB, "devnum": None}]])
    run = Runner([("fomu_header_id.py", _says(FOMU_READING))])
    report = _check(FOMU, tmp_path, {"variant": "evt"}, run)
    tests = {t["test"]: t for t in report["tests"]}
    assert tests["header"]["result"] == "error" and "devnum" in tests["header"]["reason"]
    assert not any("fomu_header_id.py" in " ".join(c) for c in run.calls)  # nothing was reset
    after = FOMU.reset_to_foboot(_host(FOMU), run)
    assert after["result"] == "error" and "devnum" in after["reason"]


# -- what each planned test checks, one line (Board.about, #346) -----------------------------------------------

ABOUT_VARIANTS = [(b, v) for b in (ARTY, NETV2, FOMU) for v in b.variants]
ABOUT_VARIANTS += [(TT, "tt-fpga"), (TT, "tt-asic"), (TT, None), (ACORN, "cle-215+")]


@pytest.mark.parametrize("board, variant", ABOUT_VARIANTS)
def test_every_planned_test_says_what_it_checks_in_one_short_line(board, variant):
    found = {"variant": variant}
    about = board.about(variant, found)
    for test in board.planned(variant, {"power_cycle_check": True}, found):
        text = about[test]  # a planned test without one is a bug (runner.plan's KeyError)
        assert text and len(text) <= checks.ABOUT_MAX and "\n" not in text, (board.name, test, text)


def test_every_selectable_test_says_what_it_checks():
    for board in (ARTY, NETV2, FOMU, TT):
        about = {**board.about(None), **{t: x for v in board.variants for t, x in board.about(v).items()}}
        assert set(board.tests) <= set(about), board.name


def test_a_derived_tests_description_is_where_it_comes_from():
    assert NETV2.about("a7-35")["wiring"] == NETV2.derived("a7-35")["wiring"][1]
    assert TT.about("tt-asic")["wiring"] != TT.about("tt-fpga")["wiring"]  # the same name, another test
    assert ACORN.about(None, {"variant": "cle-215+", "title": "PicoEVB"}) == {}
