"""The program-<board> make targets name openFPGALoader's board for the variant they load (issue #527).

A target that loads build/<board>-$(VARIANT)-… must give openFPGALoader that variant's board name. An SRAM load
finds its FPGA by JTAG IDCODE and would work with either name, but a flash write (-f) loads the SPI bridge of the
board's part, so a 35T name on a 100T build is wrong the moment someone adds one. Every check here is `make -n`:
nothing is built or programmed.
"""

import pathlib
import re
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

# The -b value is a plain word or one $(call …) (which holds a space and a nested $(VARIANT)).
LOAD = re.compile(r"^\topenFPGALoader -b (\$\(call [^()]*\$\(VARIANT\)\)|\S+) build/(\w+)-\$\(VARIANT\)-", re.M)


def variant_targets():
    """(design directory, board) of every program target that loads a build named by $(VARIANT)."""
    found = []
    for makefile in sorted(REPO.glob("designs/*/Makefile")):
        text = makefile.read_text()
        for target, body in re.findall(r"^(program-[\w-]+):\n((?:\t.*\n)+)", text, re.M):
            for _name, board in LOAD.findall(body):
                assert target == f"program-{board}", f"{makefile}: {target} loads a {board} build"
                found.append((makefile.parent.name, board))
    return found


def make_program(design, board, variant):
    return subprocess.run(
        ["make", "-s", "-n", "-C", str(REPO / "designs" / design), f"program-{board}", f"VARIANT={variant}"],
        capture_output=True,
        text=True,
    )


def test_the_targets_are_found():
    # The three targets of #527 and its review; a new one is checked by the tests below without changing this.
    assert {("pmod-loopback", "arty"), ("pmod-loopback", "netv2"), ("pmod-pin-id", "arty")} <= set(variant_targets())


def test_no_target_writes_a_board_name_beside_a_variant_build():
    for makefile in sorted(REPO.glob("designs/*/Makefile")):
        for name, board in LOAD.findall(makefile.read_text()):
            assert name == f"$(call ofl_board,{board},$(VARIANT))", f"{makefile}: -b {name} for a {board} build"


@pytest.mark.parametrize("design,board", variant_targets())
def test_each_variant_is_loaded_with_its_own_board_name(design, board):
    text = (REPO / "designs" / design / "Makefile").read_text()
    variants = re.search(rf"^{board.upper()}_VARIANTS\s*:=\s*(.*)$", text, re.M).group(1).split()
    assert variants
    for variant in variants:
        run = make_program(design, board, variant)
        assert run.returncode == 0, run.stderr
        assert run.stdout.split()[:3] == ["openFPGALoader", "-b", BOARD_NAME[board, variant]], run.stdout
        assert f"build/{board}-{variant}-" in run.stdout


@pytest.mark.parametrize("design,board", variant_targets())
def test_an_unknown_variant_stops_make_and_says_why(design, board):
    run = make_program(design, board, "a7-50")
    assert run.returncode != 0
    assert run.stdout == ""
    assert f"no openFPGALoader board for {board} variant 'a7-50': add it to OFL_BOARD in mk/common.mk" in run.stderr
