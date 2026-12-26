"""designs/README.md "Building" must give the openXC7 build CI runs, with CHIPDB set.

Without CHIPDB, LiteX's openXC7 flow stops before place and route, so a build command that leaves it out does not
work. The README's command is held, line by line, to the step of build-uart-test.yml's "Acorn CLE-215+" job that
builds the bitstream, and to what LiteX itself requires.
"""

import pathlib
import re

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


def _acorn_build_step():
    job = WORKFLOW["jobs"]["build-acorn-cle-215plus"]
    (step,) = [s for s in job["steps"] if s.get("name") == "Build Acorn CLE-215+ bitstream"]
    return step


def test_the_readme_runs_the_same_build_commands_as_ci():
    step = _acorn_build_step()
    readme = _commands(_building_block())
    assert readme[0] == "uv sync --extra build"
    assert readme[2:] == _commands(step["run"])


def test_the_readme_sets_chipdb_where_ci_does():
    step = _acorn_build_step()
    assert step["env"]["CHIPDB"] == "${{ github.workspace }}/chipdb"  # the checkout's top directory, + /chipdb
    assert _commands(_building_block())[1] == 'export CHIPDB="$PWD/chipdb"'
    assert "from the repository's top directory" in _building_section()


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


def test_the_acorn_scripts_docstring_sets_chipdb():
    doc = (REPO / "designs" / "uart" / "gateware" / "uart_soc_acorn.py").read_text().split('"""')[1]
    assert 'export CHIPDB="$PWD/chipdb"' in doc
