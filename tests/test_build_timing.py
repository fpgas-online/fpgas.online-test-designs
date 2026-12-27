"""Every design a "Build: " workflow builds either goes through require_timing() or is named, with its reason, by
timing_not_required() in its own build script (#504).

LiteX runs nextpnr with --timing-allow-fail unless told otherwise: a design that misses its clock then prints a
Warning, its job stays green, and its bitstream ships. require_timing() (or require_litex_boards_timing(), or
constrain_openxc7_clocks() on openXC7) makes nextpnr strict; the probe in test-designs PR 503 showed both forms.

The scripts are read from the workflows, so a new design or a new build workflow cannot slip past. The check is
static: it follows each script's imports within this repository and looks for a call; it does not run the build.
"""

import ast
import pathlib
import re

import pytest
import yaml

from designs._shared import platform_fixups

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
STRICT = {"require_timing", "require_litex_boards_timing", "constrain_openxc7_clocks"}
EXCEPTION = "timing_not_required"
NOT_COLLECTED = "Build: PCIe Enumeration"  # tests/test_collect_bitstreams.py pins this as the one left out

# Known not to be strict, and not collected: each entry is the issue that records it. Not a reason to stay so: the
# PCIe Enumeration builds miss timing on main (#505), and each entry goes when its script calls require_timing().
KNOWN_NOT_STRICT = {
    "designs/pcie-enumeration/gateware/pcie_soc_acorn.py": "#505",
    "designs/pcie-enumeration/gateware/pcie_soc_netv2.py": "#505",
}


def _build_scripts():
    """{script path: workflow name} for every gateware script a "Build: " workflow runs."""
    scripts = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text())
        if not str(workflow.get("name", "")).startswith("Build: "):
            continue
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                run = step.get("run", "")
                # A step may build through a shell script of ours (the PCIe builds' build_in_container.sh).
                for shell in re.findall(r"\bbash ([\w./-]+\.sh)\b", run):
                    run += "\n" + (ROOT / shell).read_text()
                for script in re.findall(r"designs/[\w-]+/gateware/\w+\.py", run):
                    scripts[script] = workflow["name"]
    return scripts


SCRIPTS = _build_scripts()


def _module_file(name):
    for candidate in (ROOT / (name.replace(".", "/") + ".py"), ROOT / name.replace(".", "/") / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _calls(tree, names):
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) in names
    ]


def _imports(tree):
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("designs"):
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Import):
            names = [alias.name for alias in node.names if alias.name.startswith("designs")]
        for name in names:
            found = _module_file(name)
            if found:
                yield found


def _strict_call(path, seen=None):
    """The file, among *path* and the repository modules it imports, that calls a strict-timing helper."""
    seen = set() if seen is None else seen
    if path in seen:
        return None
    seen.add(path)
    tree = ast.parse(path.read_text())
    # platform_fixups defines the helpers, and they call each other: importing it is not calling one.
    if path.name != "platform_fixups.py" and _calls(tree, STRICT):
        return path
    for module in _imports(tree):
        found = _strict_call(module, seen)
        if found:
            return found
    return None


def _exception_reasons(path):
    reasons = []
    for call in _calls(ast.parse(path.read_text()), {EXCEPTION}):
        args = list(call.args[1:]) + [kw.value for kw in call.keywords if kw.arg == "reason"]
        reasons += [a.value for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return reasons


def test_the_workflows_name_the_build_scripts():
    assert "designs/tt-display/gateware/tt_display.py" in SCRIPTS
    assert any(workflow == NOT_COLLECTED for workflow in SCRIPTS.values())
    assert len(SCRIPTS) > 20


@pytest.mark.parametrize("script", sorted(SCRIPTS))
def test_each_build_goes_through_require_timing_or_names_its_exception(script):
    if script in KNOWN_NOT_STRICT:
        pytest.skip(f"known not strict: {KNOWN_NOT_STRICT[script]}")
    path = ROOT / script
    strict = _strict_call(path)
    reasons = _exception_reasons(path)
    collected = "collected into a package" if SCRIPTS[script] != NOT_COLLECTED else "not collected"
    assert strict or reasons, (
        f"{script} ({SCRIPTS[script]}, {collected}) builds with nextpnr's --timing-allow-fail: call require_timing()"
        f" for its clocks, or {EXCEPTION}(platform, reason) in it with the reason it is not strict"
    )
    assert not (strict and reasons), (
        f"{script} is strict through {strict.relative_to(ROOT)} and also names an exception"
    )
    assert all(reason.strip() for reason in reasons), f"{script}: an empty reason"


@pytest.mark.parametrize("script", sorted(KNOWN_NOT_STRICT))
def test_a_known_non_strict_build_is_one_that_is_not_collected_and_still_not_strict(script):
    """An entry here cannot hide a collected design, and goes once its script is strict or names an exception."""
    assert SCRIPTS.get(script) == NOT_COLLECTED, f"{script}: only builds no package carries may be listed"
    path = ROOT / script
    assert not _strict_call(path) and not _exception_reasons(path), f"{script} is fixed: remove it from the list"


def test_the_exception_changes_nothing_in_the_build():
    class Toolchain:
        def build(self, *args, **kwargs):
            return kwargs

    class Platform:
        toolchain = Toolchain()

    platform = Platform()
    build = platform.toolchain.build
    platform_fixups.timing_not_required(platform, "a reason")
    assert platform.toolchain.build == build
    assert platform.toolchain.build(timingstrict=False) == {"timingstrict": False}


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_the_exception_needs_a_reason(reason):
    class Platform:
        class toolchain:
            pass

    with pytest.raises(ValueError):
        platform_fixups.timing_not_required(Platform(), reason)
