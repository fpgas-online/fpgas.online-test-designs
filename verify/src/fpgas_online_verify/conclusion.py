"""The last lines of a check that did not pass, for a person who has not seen fpgas-verify before.

The summary above them (runner.summary) is every test in the order it ran, with a failed test's last lines of
output. These lines say it again plainly, and last, so they are what is left on the terminal: the verdict in
words; each board with its faults and its failed tests, one line of reason each; what was not run and why;
and what to do next, chosen from the faults found (ADVICE). The JSON report is for machines and is unchanged.

ADVICE holds the things to do that a reason alone can choose, from docs/verify/common-failures.md's "Common
failures", which has every message.
"""

import re
import textwrap

from .checks import NO_TEST_YET

DOCS = "https://docs.fpgas.online/en/latest/verify"  # the pages of docs/verify/, as the site publishes them
REPO_DOCS = "https://github.com/fpgas-online/fpgas.online-test-designs/blob/main/docs"
ACORN_PROGRAMMING = f"{REPO_DOCS}/hardware/acorn-pcie-programming.md"
ISSUES = "https://github.com/fpgas-online/fpgas.online-test-designs/issues"
# An issue the advice points at is named with what it is about, not by its number alone.
ISSUE_127 = "on a Compute Blade the JTAG test cannot have GPIO14 while the serial port holds it"
ISSUE_241 = "the record of what has been run on an Acorn on a Compute Blade"

VERDICT = {
    "changed": "the board, or what is in its flash, is not what was recorded last time",
    "fail": "a board did not pass",
    "missing": "no board was found",
    "error": "the check could not do all of its work; the lines below say what went wrong",
}

# Board names that are not their package and command names (fpgas-<slug>-debug, fpgas-online-<slug>-debug).
SLUGS = {"tt": "tt-fpga"}
BOARDS = "acorn, arty, fomu, netv2 or tt-fpga"  # what <board> stands for, when the report does not say which
# A Xilinx PCIe card that the Acorn's check found but whose IDs name another board (a PCIe Screamer, a PicoEVB:
# boards/acorn/check.py OTHER_BOARDS) is told to people under this name, not as an Acorn. The report's "board"
# stays the key of the check that found it, which the state file and the registry's identity use.
OTHER_PCIE = "xilinx-pcie"
WIDTH = 78  # of the advice, which is sentences; a reason is one line however long, so it can be searched for

# What a planned test with no boot-check test yet says (checks.NO_TEST_YET), up to its issue's number.
UNTESTED = re.escape(NO_TEST_YET.split("{", 1)[0])

# A fault of one wire of a Tiny Tapeout board that is a line something holds, not a ribbon to move.
HELD = r"\bh[eo]lds?\b"
# How each part of the wiring test's line after the first one starts (verdict() in designs/_host/tt_pmod_wiring.py
# joins them with "; ", as it joins the faults of one ribbon): where the faults of the ribbon before it end.
# tests/test_verify_conclusion.py fails when verdict() gets a part that is not known here.
NEXT_PART = r"(?:the |and some |these |uio and |uo_out was|uio\[\d\] \(Pmod pin \d+\)(?:,| and uo_out))"

# (what a reason says, what to do about it). Every entry whose pattern is found in any reason of the report is
# listed once, in this order.
ADVICE = (
    (UNTESTED,
     "Nothing was found wrong with the board for this: the check plans a test it does not have, and a board "
     "fails until each of its tests exists, so it is not offered. The reason names the issue that adds the test; "
     f"once that test is in the boot check, the board's next check runs it: {ISSUES}"),
    (r"reloading the NeTV2 under the bus can crash the Pi",
     "The tests replace the NeTV2's design, and a Xilinx FPGA is on this Raspberry Pi's PCIe bus: the NeTV2, or "
     "another card, which the check cannot tell apart. Nothing was loaded, and the flash was not read. If it is the "
     "NeTV2, detach it as in steps 1 and 2 of this page, then run the check again; do the same before you load a "
     "design by hand: "
     "https://docs.fpgas.online/en/latest/boards/netv2/setup/load-pi-5.html"),
    (r"unconverted: runs SQRL's factory image",
     "The Acorn still runs the image it was sold with, not the fpgas.online one, so only its PCIe link and its "
     "JTAG could be tested. It has to be converted once (the fpgas.online image loaded over JTAG, then written "
     f"to its flash with fpgas-acorn-flash): {ACORN_PROGRAMMING}"),
    (r"unconverted: runs the vendor XDMA sample",
     "The board runs Xilinx's XDMA sample design, not the fpgas.online one. If it is an Acorn, convert it: "
     f"{ACORN_PROGRAMMING}"),
    (r"running the golden image",
     "The Acorn fell back to its golden image: the operational image in its flash did not start. Write the "
     f"operational image again with fpgas-acorn-flash: {ACORN_PROGRAMMING}"),
    (r"is not an Acorn setup in wiring\.toml",
     "This host is not one of the Acorn setups the check knows the wiring of (a Raspberry Pi 5 with the PCIe "
     "HAT, a Compute Blade with a CM4 or CM5), so the tests that use its wires (JTAG, the P2 UART and GPIO) "
     "were not run. The tests over PCIe were."),
    (r"the board reset during the check|the board dropped off PCIe during the check",
     "The FPGA restarted, or lost its PCIe link, while it was being tested, so the check stopped there. This says "
     "nothing against its flash, its DRAM or its cables: do not write the flash because of it. Power-cycle the Pi; "
     "the check runs again at boot. If it happens again, add the report to fpgas.online-test-designs issue 327 "
     f"(an Acorn that reset during its boot check): {ISSUES}/327"),
    (r"BAR0 no longer reads the running design's identifier",
     "The card stopped answering over PCIe during the check, so what that test and the later ones read there is not "
     "what the card holds: do not write its flash because of it. Power-cycle the Pi; the check runs again at boot."),
    (r"the FPGA has not restarted since",
     "The FPGA kept its configuration across the Pi's restart: power-cycle the Pi (not a reboot), then run the "
     "check again."),
    (r"GPIO14 \(TMS\) is held by [0-9a-f]+\.serial \(.*the JTAG chain cannot be scanned",
     "The serial port has a pin JTAG needs, so the JTAG test could not run. On a Compute Blade the JTAG TMS "
     "wire and the serial port's TX are the same pin (GPIO14): while the serial port is on, JTAG cannot be "
     "tested there. Boot with the header's serial port off: in config.txt enable_uart=0 and no "
     "uart_2ndstage=1, in cmdline.txt no console=serial0. On a netbooted blade these files are on the gateway "
     "and may be shared by several hosts: changing the shared files changes every host that boots from them, "
     "giving the one blade its own copy changes only that blade; which to do is the gateway owner's choice. "
     "With all three changes, on one Compute Blade with a CM5, the pin was free and the JTAG test passed "
     f"(fpgas.online-test-designs issue 127, {ISSUE_127}): {ISSUES}/127"),
    # any other holder: not the serial port's own case above, which has its own words
    (r"^(?!.*GPIO14 \(TMS\) is held by [0-9a-f]+\.serial \().*is held by .*the JTAG chain cannot be scanned",
     "A JTAG pin is in use by a driver or by another program (the reason above names it), so the JTAG test "
     "could not run. Stop what has the pin, or take the pin away from it in the boot configuration, and run "
     "the check again."),
    (r"gpiod_line_request",
     "openFPGALoader could not have one of the JTAG pins, because a driver holds it (on a Compute Blade the "
     "serial port holds GPIO14, which is also the JTAG TMS wire). The check cannot test JTAG on such a host "
     f"while that driver holds the pin (fpgas.online-test-designs issue 127, {ISSUE_127}): {ISSUES}/127"),
    (r"no device on the (P1 )?JTAG chain|no UARTBone reply",
     "Nothing answered on a cable between the Pi and the board: check that the JTAG and UART cables are seated "
     "and wired as the board's page shows."),
    (r"did not say which Tiny Tapeout board it is",
     "The demo board could not be asked whether it carries an FPGA or a Tiny Tapeout chip, so nothing was "
     "loaded into it. The reason above says what stopped the read; if rpi-hwid is not installed, install it: "
     "sudo apt install python3-rpi-hwid, whose source is https://github.com/mithro/rpi-hwid How the check asks the "
     f"board: {DOCS}/tt-fpga.html#which-tiny-tapeout-board-it-is"),
    # A ribbon with a fault that is not a held line, anywhere among its named faults ("and 1 more" names none).
    (rf"the u\w+ ribbon \(to HAT J[ABC]\): (?:[^;]*{HELD}[^;]*; (?!and \d+ more)(?!{NEXT_PART}))*"
     rf"(?![^;]*{HELD})"
     r"|ribbons are on each other's HAT ports"
     r"|turned round and one position over",
     "A ribbon cable between the demo board's Pmod connectors and the Pi's Pmod HAT is not where it should be. "
     "The reason names the ribbon (by the demo board's ui_in, uio or uo_out Pmod, and the HAT port it should "
     "go to: ui_in to JA, uio to JB, uo_out to JC) and its Pmod and HAT pins. Seat it, move it to its port, or "
     f"turn it the right way round, and run the check again: {DOCS}/tt-fpga.html#the-wiring-test"),
    (r"the readings fit no single open wire",
     "The wiring test's readings fit no single wrong wire or ribbon: two neighbouring wires of a ribbon are most "
     "likely bridged. Look at the ribbon it names, around the HAT pins it saw joined; its READINGS: lines say what "
     f"each signal reached. Then run the check again: {DOCS}/tt-fpga.html#the-wiring-test"),
    (r"is held high on the demo board",
     "One of the demo board's ui_in lines is held high: a DIP switch that is on ties its line to 3.3 V. Set all "
     f"the DIP switches off and run the check again: {DOCS}/tt-fpga.html#the-wiring-test"),
    (r"is held low on the demo board|is held against the pulls on the demo board|that line is held low"
     r"|holds its line",
     "A line of the demo board's Pmods is held by something other than the check: a short (to ground, or to "
     "another wire), or a chip output that a wrong ribbon joins to it. The check does not drive such a line. Look "
     f"at the ribbon and the pins named for a short: {DOCS}/tt-fpga.html#the-wiring-test"),
    (r"the loopback cannot be confirmed",
     "The wiring test could not use the chip's factory test, because too few of its lines behaved: most often "
     "two ribbons are on each other's HAT ports, or one is turned round. Check that ui_in goes to HAT JA, uio to "
     f"JB and uo_out to JC, each the right way round; if they are, the chip: {DOCS}/tt-fpga.html#the-wiring-test"),
    (r"and the board runs SDK|no SDK release is recorded as supporting",
     "The Tiny Tapeout SDK on the demo board is not a release known to work with the chip it carries, so the "
     "board could not select a project on that chip. The board's firmware is installed by whoever looks after "
     "the board (the check writes nothing to it). If that release does support the chip, the check's table "
     f"lacks it: {ISSUES}"),
    (r"the name of \d+ different dies",
     "Several Tiny Tapeout chips call themselves by this one name, and they are told apart by the commit in the "
     "chip's ROM. This chip gave a commit that is not in the check's table, or none, so which SDK it needs is not "
     f"known and no design was tried. Report the line above with the commit it names: {ISSUES}"),
    (r"the readings were not steady",
     "The same wire read differently from one moment to the next: most often a loose contact. Seat the three "
     "ribbons at the demo board's Pmod connectors and at the Pi's Pmod HAT, and run the check again: "
     f"{DOCS}/tt-fpga.html#the-wiring-test"),
    # not for a board whose SDK came back after the soft reset the test then gives it: that one needs nothing
    (r"the board (?:stopped answering while it was sent|stopped reading what it is sent|did not finish|"
     r"could not start the command loop [^;]*timeout)"
     r"(?!.*its SDK was started again)",
     "The demo board's microcontroller stopped answering during the wiring test, and a reset over its serial "
     "port did not bring it back. Power-cycle it with its Raspberry Pi. If the next check ends the same way, report "
     f"the line above: {ISSUES}"),
    (r"bytes of heap free before it\): [^;]*MemoryError|RP2 heap too low",
     "The demo board's microcontroller has too little free memory beside its SDK for the wiring test, so the ribbons "
     f"were not tested. That is not a fault of the board or its wiring. Report the line above: {ISSUES}"),
    (r"is not running the Tiny Tapeout firmware",
     "The demo board's microcontroller is in its USB boot loader. Power-cycle the board; if it comes back the "
     "same, its firmware has to be installed again by whoever looks after the board."),
    (r"^the check was stopped \(SIGTERM\)",
     "Something ended the check before it finished (systemctl stop, a shutdown, or its time limit), so nothing is "
     "known about the board. Run it again: sudo fpgas-verify"),
    (r"could not put GPIO\d+ back to",
     "The Pi may still drive a pin of the board's header, against the board. Put the pin back by hand with the "
     "words of the reason above (sudo pinctrl set <gpio> <those words>), then run the check again."),
    (r"GPIO\d+ was left \w+, not an input",
     "The Pi may still drive a line of the Fomu's header, against the iCE40 and its flash. How to free the lines by "
     f"hand, in which order: {DOCS}/common-failures.html"),
    (r"pins' state could not be read|state of its pins could not be read",
     "The Pi's pins could not be read with pinctrl, so the NeTV2's JTAG was not driven and nothing is known about the "
     "board. The reason above says why; if pinctrl is not installed: sudo apt install raspi-utils-core"),
    (r"cannot open /dev/|the UART failed",
     "The Pi could not use the board's serial port, so nothing is known about the board. Another program may have "
     "the port open, or the USB cable the UART runs over may be loose."),
    (r"no BIOS prompt within",
     "The design loaded but did not answer on the serial port: check the board's UART wires to the Pi, or its USB "
     f"cable where the UART is in it. The other tests say which it is: {DOCS}/common-failures.html"),
    (r"is not installed",
     "A tool the check needs is not installed: the reason above names it."),
    (r"does not match its manifest|manifest\.json is missing",
     "The installed test bitstreams are damaged: sudo apt install --reinstall fpgas-online-<board>-bitstreams"),
    (r"no FPGA board is configured|conflicting fpga-board settings",
     "Say which board this host has: install one board's package (sudo apt install fpgas-online-<board>), or "
     "set `fpga-board` in /etc/fpgas-verify/*.ini."),
    (r"^no .* found: this host is set up for one|^none of the installed boards",
     "Check the board's power and cables. `sudo fpgas-<board>-debug detect` looks for it again without "
     "running the tests."),
)  # fmt: skip

# An Acorn on a Compute Blade (the report's `setup`, wiring.toml's carrier name) is not to be converted: the one time
# a design was loaded into a card on a blade, its PCIe endpoint did not come back. Where the report names that setup,
# the conversion advice above is replaced; where it names no setup, the warning is added to it, as the host may be a
# blade. Which host and which day is the record's (issue 241), not the tool's words.
BLADE = "Compute Blade"
# The docs page about JTAG on a Compute Blade, at its published address (docs.fpgas.online keeps no redirect).
BLADE_JTAG_PAGE = "https://docs.fpgas.online/en/latest/boards/acorn/checks/compute-blade-jtag.html"
NOT_ON_A_BLADE = (
    "On a Compute Blade, do not load a design into the card or convert it. The one time a design was loaded "
    "into a card on a blade, the card's PCIe endpoint did not come back: neither a bus rescan nor a root-complex "
    f"re-probe restored it (fpgas.online-test-designs issue 241, {ISSUE_241}): {ISSUES}/241 To test JTAG on a "
    f"blade: {BLADE_JTAG_PAGE}"
)
ON_A_BLADE = {
    r"unconverted: runs SQRL's factory image": "The Acorn still runs the image it was sold with, not the "
    "fpgas.online one, so only its PCIe link and its JTAG could be tested. " + NOT_ON_A_BLADE,
    r"unconverted: runs the vendor XDMA sample": "The board runs Xilinx's XDMA sample design, not the fpgas.online "
    "one. " + NOT_ON_A_BLADE,
    r"running the golden image": "The Acorn fell back to its golden image: the operational image in its flash did "
    "not start. " + NOT_ON_A_BLADE,
}

# The conversion steps do not work on a CLE-101 on a Raspberry Pi 5: loaded over JTAG, our design did not come back on
# PCIe, and they write the flash over PCIe (issue 329). A CLE-215+ comes back. One CLE-101 was converted by writing its
# flash over JTAG instead, once; there are no steps for that yet.
CLE_101 = "cle-101"
LEAVE_A_CLE_101 = (
    "Leave a CLE-101 on the image it has for now: after the fpgas.online design is loaded into one over JTAG, its PCIe "
    "endpoint does not come back, so fpgas-acorn-flash cannot write its flash. Writing the flash over JTAG worked the "
    f"one time it was done; there are no steps for it yet: {ISSUES}/329"
)
UNCONVERTED_CLE_101 = {
    r"unconverted: runs SQRL's factory image": "The Acorn still runs the image it was sold with, not the "
    "fpgas.online one, so only its PCIe link and its JTAG could be tested. " + LEAVE_A_CLE_101,
    r"unconverted: runs the vendor XDMA sample": "The board runs Xilinx's XDMA sample design, not the fpgas.online "
    "one. " + LEAVE_A_CLE_101,
}


def _for_card(pattern, text, setup, variant):
    """An entry's advice for the board's setup and variant: the blade's own where the report says it is a blade, else
    the CLE-101's own for one; with no setup or no variant named, the entry's and what would hold for that one."""
    if pattern not in ON_A_BLADE:
        return text
    if setup == BLADE:
        return ON_A_BLADE[pattern]
    if pattern in UNCONVERTED_CLE_101:
        if variant == CLE_101:
            text = UNCONVERTED_CLE_101[pattern]
        elif variant is None:
            text = f"{text} {LEAVE_A_CLE_101}"
    if setup is None:
        return f"{text} {NOT_ON_A_BLADE}"
    return text


def slug(board):
    return SLUGS.get(board, board)


def _failed(board):
    return [t for t in board.get("tests", []) if t["result"] != "pass"]


def own_reasons(board):
    """The board's reasons that belong to no one test: its reason without each failed test's part of it.

    One line for each stretch of the reason between two tests' parts. A stretch is not split further: a reason
    can itself hold "; " (a JTAG scan's faults), and half of one would not say what it is about."""
    parts = [board.get("reason", "")]
    fragments = [f"{t['test']} {t['result']}: {t.get('reason', '')}" for t in _failed(board)]
    # a test the board needs and the check does not have (testbench.py's `pending`) is on its "not run" line
    fragments += [f"{test} not run: {why}" for test, why in (board.get("not_run") or {}).items()]
    for fragment in fragments:
        for i, part in enumerate(parts):
            if fragment in part:
                parts[i : i + 1] = part.split(fragment, 1)
                break
    return [part for part in (p.strip().removeprefix(";").removesuffix(";").strip() for p in parts) if part]


def only_untested(board):
    """Whether all that kept the board from passing is planned tests with no boot-check test yet."""
    not_run = (board.get("not_run") or {}).values()
    untested = [why for why in not_run if re.match(UNTESTED, why)]
    return bool(untested) and len(untested) == len(not_run) and not _failed(board) and not own_reasons(board)


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def shown(board):
    """(name, variant) a person is told for one board's report: the other board a card's IDs name is
    xilinx-pcie with what the IDs say it is; every other board is its check's name and its variant."""
    title = (board.get("found") or {}).get("title")
    if title:
        return OTHER_PCIE, title
    return board["board"], board.get("variant")


def _not_run(board):
    """[(the tests, why)]: the tests not run, those with one reason together."""
    by_reason = {}
    for test, why in (board.get("not_run") or {}).items():
        by_reason.setdefault(why, []).append(test)
    return [(tests, why) for why, tests in by_reason.items()]


def _reasons(report):
    """[(the board it is about or None, the reason)]: the report's own, then each board's."""
    out = [(None, report.get("reason", ""))]
    for b in report["boards"]:
        mine = [*own_reasons(b), *(t.get("reason", "") for t in _failed(b)), *(b.get("not_run") or {}).values()]
        out += [(shown(b)[0], r) for r in mine]
    return [(board, r) for board, r in out if r]


def advice(report):
    """What to do about the faults found. `<board>` in an entry is the board its reason is about, or the one
    the host is set up for; when the report names neither, the reader is told what it stands for."""
    reasons = _reasons(report)
    mode = report.get("mode")
    out = []
    for pattern, text in ADVICE:
        about = [board for board, r in reasons if re.search(pattern, r)]
        if not about:
            continue
        board = about[0] or (mode if mode and mode != "auto" else None)
        if board == OTHER_PCIE and "<board>" in text:  # an Acorn tool is not for another board, nor is one ours
            continue
        found = next((b for b in report["boards"] if b["board"] == board), {})
        text = _for_card(pattern, text, found.get("setup"), found.get("variant"))
        if "<board>" in text:
            text = text.replace("<board>", slug(board)) if board else f"{text} (<board> is {BOARDS})"
        out.append(text)
    return out


def lines(report, kept_in=None):
    """The closing lines for a report whose result is not "pass"."""
    result = report["result"]
    out = ["", f"RESULT: {result.upper()}: {VERDICT.get(result, result)}."]
    if "reason" in report:
        out.append(f"  {report['reason']}")
    for b in report["boards"]:
        tests = b.get("tests", [])
        failed = _failed(b)
        counts = [_plural(len(tests) - len(failed), "test") + " passed", f"{len(failed)} failed"] if tests else []
        if b.get("not_run"):
            counts.append(f"{len(b['not_run'])} not run")
        name = " ".join(filter(None, shown(b)))
        out.append(f"  {name}: {b['result']} ({', '.join(counts) or 'no test ran'})")
        out += [f"    fault: {reason}" for reason in own_reasons(b)]
        out += [f"    failed: {t['test']}: {t.get('reason') or t['result']}" for t in failed]
        out += [f"    not run: {', '.join(names)}: {why}" for names, why in _not_run(b)]
        if b.get("tests_skipped"):
            out.append(f"    not run: {', '.join(b['tests_skipped'])}: this board has no such test")
        out += [f"    warning (not why it did not pass): {w}" for w in b.get("warnings", [])]
    changes = report.get("state", {}).get("changes", [])
    out += [f"  changed: {change}" for change in changes]
    out.append("What to do:")
    todo = advice(report)
    if changes:
        todo.append("If the change was meant (a board flashed or swapped on purpose), accept it: "
                    "sudo fpgas-verify --update")  # fmt: skip
    for b in report["boards"]:
        if b["result"] != "pass" and shown(b)[0] != OTHER_PCIE and not only_untested(b):
            # no debug tool is ours for another board, and none finds a test that is not written yet
            todo.append(f"To look at the {b['board']} board yourself: sudo fpgas-{slug(b['board'])}-debug --help "
                        f"(sudo apt install fpgas-online-{slug(b['board'])}-debug)")  # fmt: skip
    todo.append(f"What each message means: {DOCS}/common-failures.html#common-failures")
    for text in todo:  # a URL is never broken
        out += textwrap.wrap(text, WIDTH, initial_indent="  * ", subsequent_indent="    ", break_long_words=False,
                             break_on_hyphens=False)  # fmt: skip
    if kept_in and kept_in != "stdout":
        out.append(f"The whole report, for a program to read (JSON): {kept_in}")
    return out
