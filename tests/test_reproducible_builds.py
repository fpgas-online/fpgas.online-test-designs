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
takes ``ident_version`` from LiteX's parser passes ``--no-ident-version``. No script sets ``ident_version`` in its
own code, where the flag could not turn it off: the three openXC7 UART tests did, through
``designs/_shared/build_helpers.default_soc_kwargs``, and so did the two PCIe enumeration scripts, so every merge
placed and routed them anew; the UART tests' published bitstreams changed at every merge, and on 26 Dec 2026 one
such placement of the NiteFury PCIe build failed fasm2frames and stopped a publish (#471, #480).

``.github/workflows/reproducible-build.yml`` builds each of its designs with its publishing workflow's own command,
which the last tests here hold it to, so that check is of what ships.
"""

import pathlib
import re

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
BUILD = re.compile(r"^\s+(?:\S.*?)?uv run (?:\S+ )*?python (?P<script>designs/\S+\.py)")
CEILING = 'GIT_CEILING_DIRECTORIES="$PWD"'

# ident_version set to True by assignment, keyword, dict entry or setdefault; or the identifier added directly
# (SoC.add_identifier's with_build_time defaults to True).
FORCES_IDENT_VERSION = re.compile(
    r"""ident_version["']?\]?\s*[=:]\s*True|setdefault\(\s*["']ident_version["']\s*,\s*True|add_identifier\("""
)
# The Acorn LitePCIe SoC is not built by any workflow here: its bitstreams are a pinned Vivado release, which
# designs/acorn-pcie/tools/publish_release.py makes once and never rebuilds; it is one of the driver's version
# inputs (packaging/acorn-litepcie/build_debs.py), so changing it would change every driver package.
PINNED_RELEASE_SOURCES = {"designs/acorn-pcie/gateware/acorn_pcie_soc.py"}


# The PCIe Enumeration jobs build through this script (#487): its build commands are read as a workflow's.
CONTAINER_SCRIPT = REPO / "designs" / "pcie-enumeration" / "build_in_container.sh"


def build_commands():
    """(workflow, script, the command's lines joined) for every `uv run python designs/...` in a workflow, or in
    the PCIe Enumeration jobs' container script."""
    found = []
    for wf in [*sorted(WORKFLOWS.glob("*.yml")), CONTAINER_SCRIPT]:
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
    """The script hands LiteX's parsed arguments, ident_version among them, to its SoC: itself, or through
    build_helpers.default_soc_kwargs, which returns parser.soc_argdict."""
    text = (REPO / script).read_text()
    return ("soc_argdict" in text or "default_soc_kwargs(parser" in text) and 'pop("ident_version"' not in text


SOC_BUILDS = [c for c in build_commands() if is_soc(c[1])]


def test_there_are_soc_builds_to_check():
    assert len(SOC_BUILDS) >= 20
    pcie = {script for wf, script, _ in SOC_BUILDS if wf == CONTAINER_SCRIPT.name}
    assert pcie == {f"designs/pcie-enumeration/gateware/pcie_soc_{b}.py" for b in ("netv2", "acorn")}


@pytest.mark.parametrize(("workflow", "script", "command"), SOC_BUILDS)
def test_every_soc_build_hides_this_repository_from_litex(workflow, script, command):
    assert command.startswith(CEILING + " uv run "), f"{workflow}: {script} is built without {CEILING}"


@pytest.mark.parametrize(("workflow", "script", "command"), SOC_BUILDS)
def test_every_parser_driven_identifier_leaves_out_the_build_time(workflow, script, command):
    if not uses_litex_parser(script):
        assert "--no-ident-version" not in command, f"{workflow}: --no-ident-version does nothing for {script}"
        return
    assert "--no-ident-version" in command, f"{workflow}: {script} puts the build's time in its identifier"


def test_no_design_forces_the_build_time_into_its_identifier():
    """In a script's own code (or a helper's) ident_version=True cannot be turned off by --no-ident-version."""
    sources = sorted(
        p.relative_to(REPO).as_posix() for p in (REPO / "designs").rglob("*.py") if "/build/" not in p.as_posix()
    )
    assert "designs/_shared/build_helpers.py" in sources
    forcing = [
        s for s in sources if s not in PINNED_RELEASE_SOURCES and FORCES_IDENT_VERSION.search((REPO / s).read_text())
    ]
    assert forcing == []


def test_the_pinned_release_sources_are_built_by_no_workflow():
    built = {script for _, script, _ in build_commands()}
    assert PINNED_RELEASE_SOURCES - built == PINNED_RELEASE_SOURCES
    for source in PINNED_RELEASE_SOURCES:
        assert (REPO / source).exists(), source


def test_the_pattern_catches_every_way_a_script_forced_it():
    for text in (
        'soc_kwargs.setdefault("ident_version", True)',
        'self.add_identifier("ident", identifier="x")',
        'soc_kwargs["ident_version"] = True',
        "ident_version=True,",
        "ident_version  = True,",
        "soc_kwargs['ident_version']=True",
        '"ident_version": True',
    ):
        assert FORCES_IDENT_VERSION.search(text), text
    for text in ('soc_kwargs.pop("ident_version", None)', "ident_version = False", "with_build_time=ident_version"):
        assert not FORCES_IDENT_VERSION.search(text), text


# The reproducibility workflow: each of its designs is built there with the command that publishes it.
REPRO = yaml.safe_load((WORKFLOWS / "reproducible-build.yml").read_text())
REPRO_JOB = REPRO["jobs"]["three-builds"]
MATRIX = REPRO_JOB["strategy"]["matrix"]["include"]
# The builds this check repeats, by workflow and job: the LiteFury (CLE-101) DDR test, which it always built (the
# largest openXC7 SoC with a BIOS here; Acorn packages come from the pinned release, so its bitstream is in none),
# and the three packaged openXC7 UART tests, whose published bitstreams changed at every merge until their builds
# passed --no-ident-version (#471). The other packaged Arty and NeTV2 SoCs (DDR, SPI flash, Ethernet) are not
# repeated here: their configuration data was byte-identical across the published builds 2077, 2083 and 2086.
REPEATED_BUILDS = {
    ("build-ddr-test.yml", "build-acorn-cle-101"),
    ("build-uart-test.yml", "build-arty"),
    ("build-uart-test.yml", "build-netv2-a7-35"),
    ("build-uart-test.yml", "build-netv2-a7-100"),
}


def _publish_command(workflow, out):
    """The one build command of *workflow* whose build directory is *out*, as one line."""
    jobs = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"]
    found = []
    for name, job in jobs.items():
        runs = [s["run"] for s in job["steps"] if "run" in s and " designs/" in s["run"] and "--build" in s["run"]]
        uploads = [s["with"]["path"] for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact")]
        if any(out + "/" in path for path in uploads):
            (run,) = runs
            found.append((name, " ".join(part.strip().rstrip("\\").strip() for part in run.strip().splitlines())))
    assert len(found) == 1, (workflow, out, found)
    return found[0]


@pytest.mark.parametrize("entry", MATRIX, ids=[e["design"] for e in MATRIX])
def test_the_reproducibility_check_builds_exactly_what_is_published(entry):
    job, command = _publish_command(entry["publish"], entry["out"])
    assert command == f"{CEILING} uv run python {entry['script']} {entry['args']} --build", job


def test_the_reproducibility_check_repeats_exactly_the_builds_it_names():
    covered = {(e["publish"], _publish_command(e["publish"], e["out"])[0]) for e in MATRIX}
    assert covered == REPEATED_BUILDS


def test_the_reproducibility_build_step_runs_the_matrix_command():
    (step,) = [s for s in REPRO_JOB["steps"] if s.get("name") == "Build three times"]
    assert step["env"] == {"OUT": "${{ matrix.out }}", "SCRIPT": "${{ matrix.script }}", "ARGS": "${{ matrix.args }}"}
    assert f'{CEILING} uv run python "$SCRIPT" $ARGS --build >' in step["run"]
