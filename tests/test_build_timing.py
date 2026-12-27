"""Every design a "Build: " workflow builds either goes through require_timing() or is named, with its reason, by
timing_not_required() in its own build script (#504).

LiteX runs nextpnr with --timing-allow-fail unless told otherwise: a design that misses its clock then prints a
Warning, its job stays green, and its bitstream ships. require_timing() (or require_litex_boards_timing(), or
constrain_openxc7_clocks() on openXC7) makes nextpnr strict; the probe in test-designs PR 503 showed both forms.

The scripts are read from the workflows. A step that names a design in a way this cannot read (a variable, python
-m, a job that calls another workflow), or a "Build: " workflow with no script found, fails the test rather than
leave a design out. The check is static: it follows what each script calls, through this repository's modules
(a function, a class and its bases), to a strict call. Importing a module that has one is not enough. It does not
run the build.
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


def _step_text(run):
    """A step's commands, with each shell script of ours it runs appended (the PCIe builds' build_in_container.sh)."""
    for shell in sorted(set(re.findall(r"[\w./-]+\.sh\b", run))):
        if (ROOT / shell.removeprefix("./")).is_file():
            run += "\n" + (ROOT / shell.removeprefix("./")).read_text()
    return run


def _build_scripts():
    """({script path: {workflow names}}, [problems]) for every gateware script a "Build: " workflow runs.

    A step this cannot read is a problem, not a skip: a script named through a variable, a module run with -m, or a
    job that calls another workflow would otherwise leave its design out of the check.
    """
    scripts, problems = {}, []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text())
        name = str(workflow.get("name", ""))
        if not name.startswith("Build: "):
            continue
        found = 0
        for job_id, job in workflow["jobs"].items():
            if "uses" in job:
                problems.append(f"{path.name}: job {job_id} calls another workflow, which this test cannot read")
            for step in job.get("steps", []):
                run = _step_text(step.get("run", ""))
                for hidden in re.findall(r"designs/\S*\$\{?\S*|python3? -m designs\.\S+", run):
                    problems.append(f"{path.name}: job {job_id} names a design it builds as {hidden!r}")
                for script in re.findall(r"designs/[\w-]+/gateware/[\w/]+\.py", run):
                    scripts.setdefault(script, set()).add(name)
                    found += 1
        if not found:
            problems.append(f"{path.name} ({name}) builds no gateware script this test can find")
    return scripts, problems


SCRIPTS, PROBLEMS = _build_scripts()


def _collected(script):
    return any(workflow != NOT_COLLECTED for workflow in SCRIPTS[script])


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


def _bindings(tree):
    """{name: (module file, attribute or None)} for every name the module imports from this repository."""
    bound = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("designs"):
            for alias in node.names:
                sub = _module_file(f"{node.module}.{alias.name}")
                if sub:  # `from designs.x import module`
                    bound[alias.asname or alias.name] = (sub, None)
                elif _module_file(node.module):
                    bound[alias.asname or alias.name] = (_module_file(node.module), alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("designs") and alias.asname and _module_file(alias.name):
                    bound[alias.asname] = (_module_file(alias.name), None)
    return bound


def _reaches_strict(nodes, bound, seen):
    """The file that makes a strict call, among the calls in *nodes* and the repository code they call."""
    for node in nodes:
        for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
            func = call.func
            if isinstance(func, ast.Name):
                if func.id in STRICT:
                    return True
                target = bound.get(func.id)
            elif isinstance(func, ast.Attribute):
                if func.attr in STRICT:
                    return True
                base = bound.get(func.value.id) if isinstance(func.value, ast.Name) else None
                target = (base[0], func.attr) if base and base[1] is None else None
            else:
                target = None
            hit = _defines_strict(target[0], target[1], seen) if target and target[1] else None
            if hit:
                return hit
    return None


def _defines_strict(path, name, seen):
    """*path* if its function or class *name*, or repository code that one calls, makes a strict call."""
    if (path, name) in seen or path.name == "platform_fixups.py":
        # platform_fixups defines the helpers: calling one of them is caught by name, not by reading it.
        return None
    seen.add((path, name))
    tree = ast.parse(path.read_text())
    bound = _bindings(tree)
    local = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    if name not in local:
        if name in bound and bound[name][1]:  # re-exported from another module
            return _defines_strict(bound[name][0], bound[name][1], seen)
        return None
    # A class: its methods, its bases (a subclass of a strict SoC), and calls to this module's own functions.
    node = local[name]
    nodes = [node]
    if isinstance(node, ast.ClassDef):
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id in local and _defines_strict(path, base.id, seen):
                return path
            imported = bound.get(base.id) if isinstance(base, ast.Name) else None
            if imported and imported[1] and _defines_strict(imported[0], imported[1], seen):
                return path
    for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
        own = isinstance(call.func, ast.Name) and call.func.id in local and call.func.id != name
        if own and _defines_strict(path, call.func.id, seen):
            return path
    return path if _reaches_strict(nodes, bound, seen) else None


def _strict_call(path):
    """The file whose code, called from the build script *path*, makes a strict-timing call; None if none does.

    A call counts only if the script reaches it through what it calls: importing a module that has one does not.
    """
    tree = ast.parse(path.read_text())
    seen = set()
    bound = _bindings(tree)
    local = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    found = _reaches_strict([tree], bound, seen)
    if found is True:
        return path
    if found:
        return found
    for name in local:  # the script's own functions and classes, called from main()
        hit = _defines_strict(path, name, seen)
        if hit:
            return hit
    return None


def _exception_reasons(path):
    reasons = []
    for call in _calls(ast.parse(path.read_text()), {EXCEPTION}):
        args = list(call.args[1:]) + [kw.value for kw in call.keywords if kw.arg == "reason"]
        reasons += [a.value for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return reasons


def test_the_workflows_name_the_build_scripts():
    assert not PROBLEMS, "\n".join(PROBLEMS)
    assert "designs/tt-display/gateware/tt_display.py" in SCRIPTS
    assert any(NOT_COLLECTED in workflows for workflows in SCRIPTS.values())


@pytest.mark.parametrize("script", sorted(SCRIPTS))
def test_each_build_goes_through_require_timing_or_names_its_exception(script):
    if script in KNOWN_NOT_STRICT:
        pytest.skip(f"known not strict: {KNOWN_NOT_STRICT[script]}")
    path = ROOT / script
    strict = _strict_call(path)
    reasons = _exception_reasons(path)
    collected = "collected into a package" if _collected(script) else "not collected"
    workflows = ", ".join(sorted(SCRIPTS[script]))
    assert strict or reasons, (
        f"{script} ({workflows}, {collected}) builds with nextpnr's --timing-allow-fail: call require_timing()"
        f" for its clocks, or {EXCEPTION}(platform, reason) in it with the reason it is not strict"
    )
    assert not (strict and reasons), (
        f"{script} is strict through {strict.relative_to(ROOT)} and also names an exception"
    )
    assert all(reason.strip() for reason in reasons), f"{script}: an empty reason"


@pytest.mark.parametrize("script", sorted(KNOWN_NOT_STRICT))
def test_a_known_non_strict_build_is_one_that_is_not_collected_and_still_not_strict(script):
    """An entry here cannot hide a collected design, and goes once its script is strict or names an exception."""
    assert script in SCRIPTS and not _collected(script), f"{script}: only builds no package carries may be listed"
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
