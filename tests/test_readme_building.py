"""designs/README.md "Building" must give the openXC7 build CI runs, and say where CHIPDB comes from.

Without CHIPDB, LiteX's openXC7 flow stops before place and route. designs/_shared/platform_fixups.py gives it a
default, the repository's chipdb/, which is the path CI sets. The README's build command is held to the step of
build-uart-test.yml's "Arty A7-35T" job that builds the bitstream, and its account of CHIPDB to the code. Its
set-up, `make setup`, is held to CI's install commands by tests/test_install_toolchains.py.
"""

import pathlib
import re
import subprocess

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
README = (REPO / "designs" / "README.md").read_text()
WORKFLOW = yaml.safe_load((REPO / ".github" / "workflows" / "build-uart-test.yml").read_text())


def _building_section():
    return README.split("## Building", 1)[1].split("\n## ", 1)[0]


def _building_block():
    section = _building_section()
    blocks = re.findall(r"```sh\n(.*?)```", section, re.DOTALL)
    assert blocks, 'no ```sh block in designs/README.md "Building"'
    return blocks[0]


def _commands(text):
    """Shell lines with continuation joined and runs of spaces made one."""
    return [" ".join(line.split()) for line in text.replace("\\\n", " ").splitlines() if line.strip()]


def _arty_build_step():
    job = WORKFLOW["jobs"]["build-arty"]
    (step,) = [s for s in job["steps"] if s.get("name") == "Build Arty UART test bitstream"]
    return step


def test_the_readme_runs_the_same_build_commands_as_ci():
    readme = _commands(_building_block())
    assert readme[0] == "make setup"
    assert readme[1:] == _commands(_arty_build_step()["run"])  # exactly: CI does no set-up the README leaves out
    assert "from the repository's top directory" in _building_section()


def test_ci_builds_take_the_documented_path():
    """CI's snap builds set no CHIPDB and make no directory: like a local build, they use the default, so a passing CI
    build shows the documented build works. Only pcie-enumeration-build.yml's container jobs set it, to /chipdb,
    their image's. Checked at every level an env can be set, and any way a run block can name it."""
    from designs._shared.platform_fixups import DEFAULT_CHIPDB

    assert REPO / "chipdb" == DEFAULT_CHIPDB
    container = "pcie-enumeration-build.yml"
    found = []
    for workflow in sorted((REPO / ".github" / "workflows").glob("*.yml")):
        data = yaml.safe_load(workflow.read_text())
        allowed = (None, "/chipdb") if workflow.name == container else (None,)
        if (data.get("env") or {}).get("CHIPDB") is not None:
            found.append(f"{workflow.name}: workflow env")
        for name, job in data["jobs"].items():
            if (job.get("env") or {}).get("CHIPDB") is not None:
                found.append(f"{workflow.name} {name}: job env")
            for step in job.get("steps", []):
                if (step.get("env") or {}).get("CHIPDB") not in allowed or "CHIPDB" in step.get("run", ""):
                    found.append(f"{workflow.name} {name}: {step.get('name')}")
    assert found == []
    assert "openxc7" in _arty_build_step()["run"]
    assert "**`CHIPDB` defaults to `chipdb/` at the repository's top; set `CHIPDB` to use another directory.**" in (
        _building_section()
    )


def test_litex_still_stops_without_chipdb():
    """The README quotes LiteX's message; if LiteX's openXC7 flow stops needing CHIPDB, the README must change."""
    import litex.build.xilinx.yosys_nextpnr as flow

    source = pathlib.Path(flow.__file__).read_text()
    quoted = re.search(r'"(Error: please specify the directory, where you store [^"]*)"', README.replace("\n  ", " "))
    assert quoted, "designs/README.md does not quote LiteX's CHIPDB message"
    assert f'print("{quoted.group(1)}")' in source
    assert "os.environ.get('CHIPDB')" in source
    after = source.split(f'print("{quoted.group(1)}")', 1)[1]
    assert after.lstrip().startswith("exit(1)")


def test_the_chipdb_directory_is_ignored():
    import subprocess

    check = subprocess.run(["git", "check-ignore", "-q", "chipdb/xc7a200t.bin"], cwd=REPO)
    assert check.returncode == 0, "chipdb/ is not in .gitignore"


def test_nothing_under_designs_says_chipdb_must_be_set():
    """With the default, a sentence that CHIPDB must be set, or a CHIPDB= to copy, is false, in any .py or .md
    file of this repository under designs/ (git's files: not the third-party pcie_7x submodule). Markdown's
    backticks, and a sentence wrapped across lines, are read through."""
    c = r"`?CHIPDB`?"
    false = re.compile(
        rf"{c} must be set|{c} is required|[Rr]equires? (the |these )?(environment variables?|{c})"
        rf"|[Ss]et {c} (first|before)|export {c}|CHIPDB="
    )
    listed = subprocess.run(["git", "ls-files", "-z", "designs"], cwd=REPO, capture_output=True, text=True, check=True)
    files = [REPO / f for f in listed.stdout.split("\0") if f.endswith((".py", ".md"))]
    assert any(p.name == "uart_soc_acorn.py" for p in files)
    found = [str(p.relative_to(REPO)) for p in files if false.search(re.sub(r"\s+", " ", p.read_text()))]
    assert found == []
