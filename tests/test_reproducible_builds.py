"""Builds of commits that change nothing a design is built from make the same design (#471).

Three things in the pinned LiteX made every CI build of a SoC different:

* the BIOS prints "LiteX git sha1", from ``git rev-parse HEAD`` run in LiteX's package directory
  (``litex.build.tools.get_litex_git_revision``). Our ``.venv`` is inside this checkout, so that was this
  repository's commit, and every merge, a docs page included, changed every BIOS ROM and so the netlist. With
  ``GIT_CEILING_DIRECTORIES`` set to the checkout, git finds no repository there and LiteX writes "--------";
* the SoC identifier, a ROM in the gateware, gets Python's ``time.time()`` when ``ident_version`` is on
  (``SoC.add_identifier``), and LiteX's argument parser turns it on unless ``--no-ident-version`` is given;
* the BIOS prints ``__DATE__`` and ``__TIME__``. ``add_identifier`` leaves that line out
  (``BIOS_NO_BUILD_TIME``) whenever the identifier carries no time, so ``--no-ident-version`` removes it too.

So every build command of a SoC sets ``GIT_CEILING_DIRECTORIES`` to the checkout, and every one whose script
takes ``ident_version`` from LiteX's parser passes ``--no-ident-version``. Scripts that set ``ident_version``
in their own code are listed in ``IDENT_VERSION_IN_SOURCE``: the flag cannot turn it off there, so those builds
still differ from run to run until their source changes (issue #471).
"""

import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
BUILD = re.compile(r"^\s+(?:\S.*?)?uv run (?:\S+ )*?python (?P<script>designs/\S+\.py)")
CEILING = 'GIT_CEILING_DIRECTORIES="$PWD"'

# Their source sets ident_version=True itself (or through designs/_shared/build_helpers.default_soc_kwargs), so
# the identifier keeps the build's time whatever the command line says.
IDENT_VERSION_IN_SOURCE = {
    "designs/pcie-enumeration/gateware/pcie_soc_acorn.py",
    "designs/pcie-enumeration/gateware/pcie_soc_netv2.py",
    "designs/uart/gateware/uart_soc_acorn.py",
    "designs/uart/gateware/uart_soc_arty.py",
    "designs/uart/gateware/uart_soc_netv2.py",
}


def build_commands():
    """(workflow, script, the command's lines joined) for every `uv run python designs/...` in a workflow."""
    found = []
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        lines = wf.read_text().splitlines()
        for i, line in enumerate(lines):
            m = BUILD.match(line)
            if not m:
                continue
            command = [line]
            while command[-1].rstrip().endswith("\\"):
                i += 1
                command.append(lines[i])
            joined = " ".join(part.strip().rstrip("\\").strip() for part in command)
            found.append((wf.name, m["script"], joined.removeprefix("run: ")))
    return found


def is_soc(script):
    return re.search(r"\bSoCCore\b|\bBaseSoC\b", (REPO / script).read_text()) is not None


def uses_litex_parser(script):
    """The script hands LiteX's parsed arguments, ident_version among them, to its SoC."""
    text = (REPO / script).read_text()
    return "soc_argdict" in text and 'pop("ident_version"' not in text


SOC_BUILDS = [c for c in build_commands() if is_soc(c[1])]


def test_there_are_soc_builds_to_check():
    assert len(SOC_BUILDS) >= 20


@pytest.mark.parametrize(("workflow", "script", "command"), SOC_BUILDS)
def test_every_soc_build_hides_this_repository_from_litex(workflow, script, command):
    assert command.startswith(CEILING + " uv run "), f"{workflow}: {script} is built without {CEILING}"


@pytest.mark.parametrize(("workflow", "script", "command"), SOC_BUILDS)
def test_every_parser_driven_identifier_leaves_out_the_build_time(workflow, script, command):
    if script in IDENT_VERSION_IN_SOURCE or not uses_litex_parser(script):
        assert "--no-ident-version" not in command, f"{workflow}: --no-ident-version does nothing for {script}"
        return
    assert "--no-ident-version" in command, f"{workflow}: {script} puts the build's time in its identifier"


def test_the_scripts_that_set_ident_version_themselves_still_do():
    # If one of them stops, it belongs with the others, and IDENT_VERSION_IN_SOURCE should lose it.
    for script in IDENT_VERSION_IN_SOURCE:
        text = (REPO / script).read_text()
        assert re.search(r"ident_version\s*=\s*True", text) or "default_soc_kwargs" in text, script
