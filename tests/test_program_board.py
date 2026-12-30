"""The program-<board> make targets name openFPGALoader's board for the build they load (issue #527).

A target that loads build/<board>-<variant>-… must give openFPGALoader that variant's board name. An SRAM load
finds its FPGA by JTAG IDCODE and would work with either name, but a flash write (-f) loads the SPI bridge of the
board's part, so a 35T name on a 100T build is wrong the moment someone adds one.

The tests judge what make would run, not how a Makefile spells it: every program-* target of every design is run
with `make -n` at each variant, and every openFPGALoader command it prints is checked (see loads() for where a
command may start). The targets come from make's own database: a Makefile that fails, or a pattern rule written
`program-…%…:` at the start of its rule line, fails the tests. Nothing is built or programmed.

NOT seen, by choice (the tests read make's output; they do not parse shell): a command after a separator written
with no space round it (`true;openFPGALoader …`), one inside a quoted string (`bash -c '…'`), one in a script
file the recipe runs, and a pattern rule written another way (`program-%.a program-%.b:`, `foo-% program-%:`,
`program%:`). No Makefile here does any of these.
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
    """(design directory, target) for every program-* target of every design, as make itself lists them: its
    database (`make -pRrq`), so a target named beside others, from an included file or through $(eval) is found.
    -q exits 1 when a target is out of date, which is no error here; the database must still be printed."""
    found = []
    for makefile in sorted(REPO.glob("designs/*/Makefile")):
        run = subprocess.run(["make", "-pRrq", "-C", str(makefile.parent)], capture_output=True, text=True)
        # 1: a target is out of date, which is no error here. 2: the Makefile failed, and its targets would drop out.
        assert run.returncode in (0, 1) and "# Make data base" in run.stdout, run.stderr
        # A pattern rule (program-%) runs for any name, so no list of targets can check it: refuse one written first
        # on its rule line (the other spellings are in the module docstring's NOT seen).
        assert not re.search(r"^program-[^\s:]*%[^\s:]*:", run.stdout, re.M), f"{makefile}: a program-% pattern rule"
        targets = sorted(set(re.findall(r"^(program-[\w.+-]+):", run.stdout, re.M)))
        found += [(makefile.parent.name, t) for t in targets]
    return found


def make_n(design, target, variant):
    return subprocess.run(
        ["make", "-s", "-n", "-C", str(REPO / "designs" / design), target, f"VARIANT={variant}"],
        capture_output=True,
        text=True,
    )


def loads(output):
    """(-b value, (board, variant) of the build it loads) for each openFPGALoader command make printed that loads
    an Arty or NeTV2 build; None for the board name when the command gives none. A command is found wherever it
    starts: after `sudo` or `env X=1`, after `&&`, `||`, `;` or `|` standing as words of their own, by any path; a line
    continued with `\\` is one."""
    found = []
    for line in output.replace("\\\n", " ").splitlines():
        words = shlex.split(line, posix=True)
        commands, current = [], []
        for word in words:
            if word in ("&&", "||", ";", "|"):
                commands.append(current)
                current = []
            else:
                current.append(word)
        commands.append(current)
        for command in commands:
            start = next((i for i, w in enumerate(command) if pathlib.PurePath(w).name == "openFPGALoader"), None)
            if start is None:
                continue
            args = command[start + 1 :]
            builds = [m.groups() for w in args if (m := BUILD.search(w))]
            if not builds:
                continue
            assert len(builds) == 1, line
            name = None
            for i, w in enumerate(args):
                if w in ("-b", "--board") and i + 1 < len(args):
                    name = args[i + 1]
                elif w.startswith("--board="):
                    name = w.removeprefix("--board=")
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
