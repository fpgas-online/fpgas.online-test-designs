"""The program-<board> make targets name openFPGALoader's board for the build they load (issue #527).

A target that loads build/<board>-<variant>-… must give openFPGALoader that variant's board name. An SRAM load
finds its FPGA by JTAG IDCODE and would work with either name, but a flash write (-f) loads the SPI bridge of the
board's part, so a 35T name on a 100T build is wrong the moment someone adds one.

The tests judge what make would run, not how a Makefile spells it: every program-* target of every design is run
with `make -n` at each variant, and every openFPGALoader command it prints is checked. Nothing is built or
programmed.
"""

import pathlib
import re
import shlex
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]

# openFPGALoader's board names, as the fpgas.online build has them (mithro/openFPGALoader 2e5bcf3, src/board.hpp):
# "arty" xc7a35tcsg324 (line 148), "arty_a7_100t" xc7a100tcsg324 (line 150), "netv2" xc7a35tfgg484 (line 243),
# "netv2_100" xc7a100tfgg484 (line 245). Written out here, not read from mk/common.mk, so a wrong table there fails.
BOARD_NAME = {
    ("arty", "a7-35"): "arty",
    ("arty", "a7-100"): "arty_a7_100t",
    ("netv2", "a7-35"): "netv2",
    ("netv2", "a7-100"): "netv2_100",
}
VARIANTS = ("a7-35", "a7-100")
BUILD = re.compile(r"(?:^|/)build/(arty|netv2)-(a7-35|a7-100)-")


def program_targets():
    """(design directory, target) for every program-* target of every design Makefile."""
    found = []
    for makefile in sorted(REPO.glob("designs/*/Makefile")):
        for target in re.findall(r"^(program-[\w-]+)\s*:", makefile.read_text(), re.M):
            found.append((makefile.parent.name, target))
    return found


def make_n(design, target, variant):
    return subprocess.run(
        ["make", "-s", "-n", "-C", str(REPO / "designs" / design), target, f"VARIANT={variant}"],
        capture_output=True,
        text=True,
    )


def loads(output):
    """(-b value, (board, variant) of the build it loads) for each openFPGALoader command make printed that loads
    an Arty or NeTV2 build; None for the board name when the command gives no -b."""
    found = []
    for line in output.splitlines():
        words = shlex.split(line)
        if not words or pathlib.PurePath(words[0]).name != "openFPGALoader":
            continue
        builds = [m.groups() for w in words if (m := BUILD.search(w))]
        if not builds:
            continue
        assert len(builds) == 1, line
        name = next((words[i + 1] for i, w in enumerate(words[:-1]) if w in ("-b", "--board")), None)
        found.append((name, builds[0]))
    return found


ALL_TARGETS = program_targets()


def variant_targets():
    """The targets whose build follows VARIANT: at VARIANT=a7-100 they load an a7-100 build."""
    return [(d, t) for d, t in ALL_TARGETS if any(b[1] == "a7-100" for _n, b in loads(make_n(d, t, "a7-100").stdout))]


def test_the_targets_are_found():
    # The three of #527 and its review, found by what make runs.
    assert {("pmod-loopback", "program-arty"), ("pmod-loopback", "program-netv2"), ("pmod-pin-id", "program-arty")} <= (
        set(variant_targets())
    )


@pytest.mark.parametrize("design,target", ALL_TARGETS)
def test_every_load_of_an_arty_or_netv2_build_names_that_builds_board(design, target):
    for variant in VARIANTS:
        run = make_n(design, target, variant)
        assert run.returncode == 0, run.stderr
        for name, build in loads(run.stdout):
            assert name == BOARD_NAME[build], f"{design} {target} VARIANT={variant}: -b {name} loads {build}"


@pytest.mark.parametrize("design,target", variant_targets())
def test_an_unknown_variant_stops_make_and_says_why(design, target):
    board = target.removeprefix("program-")
    run = make_n(design, target, "a7-50")
    assert run.returncode != 0
    assert run.stdout == ""
    assert f"no openFPGALoader board for {board} variant 'a7-50': add it to OFL_BOARD in mk/common.mk" in run.stderr
