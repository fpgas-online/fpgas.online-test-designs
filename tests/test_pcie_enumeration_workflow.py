"""The PCIe Enumeration build (#98): its placement may change only in a pull request that runs this workflow.

So the workflow's pull_request paths must cover every file of this repository the two scripts import (directly or
through other modules of ours), every file of ours the jobs run, and the files that fix the Python packages and
the toolchain image. And the cross compiler, which the container installs from Ubuntu's archive, is pinned."""

import ast
import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "pcie-enumeration-build.yml"
GATEWARE = REPO / "designs" / "pcie-enumeration" / "gateware"
SCRIPTS = [GATEWARE / f"{name}.py" for name in ("pcie_soc_acorn", "pcie_soc_netv2")]
CONTAINER_SCRIPT = REPO / "designs" / "pcie-enumeration" / "build_in_container.sh"
PINS = {"gcc-riscv64-unknown-elf": "13.2.0-11ubuntu1+12", "binutils-riscv64-unknown-elf": "2.42-1ubuntu1+6"}


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def _paths():
    return _workflow()[True]["pull_request"]["paths"]  # YAML 1.1 reads the key `on` as true


def _covered(path, patterns):
    """GitHub's paths filter: `**` matches across directories, `*` within one."""
    for pattern in patterns:
        regex = "".join(
            ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
            for part in re.split(r"(\*\*|\*)", pattern)
        )
        if re.fullmatch(regex, path):
            return True
    return False


def _module_file(module):
    base = REPO / Path(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _our_imports(source_file):
    """The files of this repository a module imports: `designs.…` modules, and `from designs.x import module`."""
    found = set()
    for node in ast.walk(ast.parse(source_file.read_text())):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        else:
            continue
        for module in modules:
            if module.split(".")[0] == "designs":
                path = _module_file(module)
                if path is not None:
                    found.add(path)
    return found


def _build_inputs():
    """Every file of ours the two scripts load, followed through imports, with the scripts/ files those name."""
    seen, todo = set(), list(SCRIPTS)
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.add(path)
        todo += _our_imports(path)
    named = set()
    for path in seen:
        for name in re.findall(r'"scripts"\s*/\s*"([^"]+)"', path.read_text()):
            named.add(REPO / "scripts" / name)
    return seen | named


def test_the_import_walk_finds_the_shared_modules_and_the_scripts_file():
    inputs = {p.relative_to(REPO).as_posix() for p in _build_inputs()}
    assert "designs/_shared/platform_fixups.py" in inputs
    assert "designs/_shared/build_helpers.py" in inputs
    assert "scripts/fix_yosys_edif_libref.py" in inputs


def test_every_file_of_ours_the_scripts_load_is_in_the_pull_request_paths():
    missing = [
        p.relative_to(REPO).as_posix()
        for p in sorted(_build_inputs())
        if not _covered(p.relative_to(REPO).as_posix(), _paths())
    ]
    assert missing == []


def test_every_file_of_ours_the_jobs_run_is_in_the_pull_request_paths():
    run = "\n".join(step.get("run", "") for job in _workflow()["jobs"].values() for step in job["steps"])
    run += "\n" + CONTAINER_SCRIPT.read_text()  # what the jobs run through build_in_container.sh (#487)
    used = sorted(set(re.findall(r"\b((?:designs|scripts)/[\w./+-]+\.(?:py|sh))\b", run)))
    assert used  # the walk found the patch, the wrapper and the scripts
    assert [p for p in used if not (REPO / p).is_file()] == []
    assert [p for p in used if not _covered(p, _paths())] == []


@pytest.mark.parametrize(
    "path",
    ["pyproject.toml", "uv.lock", ".python-version", ".gitmodules", ".github/workflows/pcie-enumeration-build.yml"],
)
def test_the_packages_the_submodule_and_the_workflow_itself_are_in_the_paths(path):
    assert _covered(path, _paths())


def test_no_path_is_excluded():
    assert [p for p in _paths() if p.startswith("!")] == []


def test_every_job_pins_the_cross_compiler():
    """The jobs install the cross compiler only through build_in_container.sh, whose one apt-get install pins it."""
    in_jobs = [
        step.get("run", "")
        for job in _workflow()["jobs"].values()
        for step in job["steps"]
        if "apt-get" in step.get("run", "")
    ]
    assert in_jobs == []
    installs = [
        line for line in CONTAINER_SCRIPT.read_text().replace("\\\n", " ").splitlines() if "apt-get install" in line
    ]
    assert len(installs) == 1
    words = installs[0].split()
    for package, version in PINS.items():
        assert f"{package}={version}" in words, installs[0]
    assert not [w for w in words if "riscv" in w and "=" not in w], installs[0]


# The container build is one script, run by CI, the README and make (#487)

STAGES = ["install", "deps", "prepare", "build"]


def _container_jobs():
    return {name: job for name, job in _workflow()["jobs"].items() if "container" in job}


def _image():
    (image,) = {job["container"]["image"] for job in _container_jobs().values()}
    return image


def test_every_container_job_runs_the_script_one_stage_per_step_and_nothing_else():
    """Each job: checkout, then the script's four stages in order for its own board and variant, then the upload of
    the bitstream that board and variant make."""
    jobs = _container_jobs()
    assert len(jobs) == 5
    for name, job in jobs.items():
        runs = [s["run"] for s in job["steps"] if "run" in s]
        calls = [
            re.fullmatch(r"bash designs/pcie-enumeration/build_in_container\.sh (\S+) (\S+) (\S+)", r) for r in runs
        ]
        assert all(calls), (name, runs)
        assert [c[3] for c in calls] == STAGES, name
        (board,), (variant,) = {c[1] for c in calls}, {c[2] for c in calls}
        (upload,) = [s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact")]
        built = f"designs/pcie-enumeration/build/{board}-{variant.replace('+', 'p')}-yosys-nextpnr/gateware/"
        assert upload["with"]["path"].startswith(built), (name, upload["with"]["path"])


def test_the_install_and_deps_stages_keep_their_time_limits():
    for name, job in _container_jobs().items():
        limits = {s["run"].split()[-1]: s.get("timeout-minutes") for s in job["steps"] if "run" in s}
        assert limits["install"] == 15 and limits["deps"] == 15, name


def test_the_build_stage_gives_the_image_s_toolchain_paths():
    """What the build step's env gave before #487, and the ceiling every build here uses (#471)."""
    text = CONTAINER_SCRIPT.read_text()
    build = text[text.index("        build)") :]
    for setting in (
        "CHIPDB=/chipdb",
        "PRJXRAY_DB_DIR=/nextpnr-xilinx/xilinx/external/prjxray-db",
        "NEXTPNR_XILINX_PYTHON_DIR=/nextpnr-xilinx/xilinx/python",
        'GIT_CEILING_DIRECTORIES="$PWD"',
        '--variant "$variant" --toolchain openxc7 --build',
    ):
        assert setting in build, setting


def _readme_command():
    readme = (REPO / "designs" / "pcie-enumeration" / "README.md").read_text()
    section = readme.split("## Building", 1)[1].split("\n## ", 1)[0]
    (block,) = re.findall(r"```sh\n(.*?)```", section, re.DOTALL)
    return " ".join(block.replace("\\\n", " ").split())


def test_the_readme_runs_the_script_in_the_image_the_workflow_pins():
    assert _readme_command() == (
        f'docker run --rm -v "$PWD":/w -w /w {_image()} '
        "bash designs/pcie-enumeration/build_in_container.sh acorn cle-215+"
    )


def test_make_runs_the_readme_command():
    import subprocess

    out = subprocess.run(
        ["make", "-n", "build-pcie-enumeration", "PCIE_BOARD=acorn", "PCIE_VARIANT=cle-215+"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert " ".join(out.replace("\\\n", " ").split()) == _readme_command().replace('"$PWD"', f'"{REPO}"')


def _refused(argv, tmp_path):
    """Run the script with stand-ins, first on PATH, for every command a stage runs: each fails loudly. A broken
    argument check then fails the test at once instead of running apt-get or uv on the machine running the tests."""
    import os
    import subprocess

    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name in ("apt-get", "curl", "sh", "uv", "rm", "mv", "cp", "chmod"):
        (stubs / name).write_text('#!/bin/bash\necho "a stage ran $0" >&2\nexit 99\n')
        (stubs / name).chmod(0o755)
    env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}")
    done = subprocess.run(["bash", str(CONTAINER_SCRIPT), *argv], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert done.returncode == 2 and done.stderr.startswith("usage:") and done.stdout == "", done.stderr


@pytest.mark.parametrize("argv", [[], ["acorn"], ["vivado", "a7-35"], ["acorn", "cle-101", "flash"]])
def test_the_script_refuses_what_it_does_not_know_before_doing_anything(argv, tmp_path):
    _refused(argv, tmp_path)


def _stage(name):
    """The body of one stage of the script's case statement."""
    text = CONTAINER_SCRIPT.read_text()
    start = text.index(f"        {name})\n")
    return text[
        start : text.index("            ;;\n        ", start) if name != "build" else text.index("\n    esac", start)
    ]


def test_prepare_patches_the_site_types_and_clears_the_chipdb_for_the_netv2_only():
    """As before #487 (384d5fc): every board gets the FASM wrapper; only the NeTV2's jobs patched the GTP site types
    and cleared the chipdb, and the Acorn builds keep the image's chipdb (213ba91: one made again from the patched
    site types made nextpnr-xilinx segfault)."""
    prepare = _stage("prepare")
    netv2, rest = prepare.split('if [ "$board" = netv2 ]; then', 1)[1].split("            fi\n", 1)
    assert "patch_gtp_sitetype.py" in netv2 and "rm -f /chipdb/*.bin" in netv2
    assert "patch_gtp_sitetype.py" not in rest and "/chipdb" not in rest
    assert "patch_gtp_sitetype.py" not in prepare.split("if [", 1)[0]
    for line in (
        "mv /prjxray/env/bin/fasm2frames /prjxray/env/bin/fasm2frames.real",
        "cp designs/_shared/fasm2frames_wrapper.py /prjxray/env/bin/fasm2frames",
        "chmod +x /prjxray/env/bin/fasm2frames",
    ):
        assert line in rest, line


def test_the_stages_after_install_have_uv_and_the_prjxray_tools_on_path_in_the_old_order():
    text = CONTAINER_SCRIPT.read_text()
    guarded = (
        '    if [ "$stage" != install ] && [ -z "$on_path" ]; then\n'
        '        export PATH="/prjxray/env/bin:$HOME/.local/bin:$PATH"\n'
    )
    assert guarded in text
    assert text.count("export PATH=") == 1


def test_run_with_no_stage_it_does_all_four_in_order():
    assert "stages=(install deps prepare build)" in CONTAINER_SCRIPT.read_text()


def test_the_build_stage_passes_only_the_variant_and_the_toolchain():
    build = _stage("build")
    lines = [" ".join(c.split()) for c in build.replace("\\\n", " ").splitlines() if "uv run python" in c]
    assert sorted(lines) == sorted(
        f'GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/pcie-enumeration/gateware/pcie_soc_{b}.py '
        '--variant "$variant" --toolchain openxc7 --build'
        for b in ("acorn", "netv2")
    )


@pytest.mark.parametrize(
    ("board", "variant"),
    [("acorn", "a7-35"), ("netv2", "cle-101"), ("acorn", "cle-215p"), ("netv2", "a7-35 a7-100"), ("acorn", "")],
)
def test_a_variant_of_another_board_is_refused_before_anything_runs(board, variant, tmp_path):
    _refused([board, variant], tmp_path)
