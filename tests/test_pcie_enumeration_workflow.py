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
    installs = [
        line
        for job in _workflow()["jobs"].values()
        for step in job["steps"]
        for line in step.get("run", "").replace("\\\n", " ").splitlines()
        if "apt-get install" in line
    ]
    builds = [job for job in _workflow()["jobs"].values() if "container" in job]  # Lint builds nothing
    assert len(builds) == 5 and len(installs) == len(builds)
    for line in installs:
        words = line.split()
        for package, version in PINS.items():
            assert f"{package}={version}" in words, line
        assert not [w for w in words if "riscv" in w and "=" not in w], line
