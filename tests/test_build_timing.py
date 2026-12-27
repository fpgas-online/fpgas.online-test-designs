"""Every design a "Build: " workflow builds either goes through require_timing() or is named, with its reason, by
timing_not_required() in its own build script (#504).

LiteX runs nextpnr with --timing-allow-fail unless told otherwise: a design that misses its clock then prints a
Warning, its job stays green, and its bitstream ships. require_timing() (or require_litex_boards_timing(), or
constrain_openxc7_clocks() on openXC7) makes nextpnr strict; the probe in test-designs PR 503 showed both forms.

The scripts are read from the workflows, as raw text: every line of every step, and of every .sh of ours that a
step runs, comments included, with no shell parsing, so no quoting or comment rule can hide a build (#511). Each
.py named on a line is checked. A line fails the test, rather than leave a design out, when it runs a program
(uv run, python, sh, bash or a ./ script) with no literal .py or .sh of ours before the command ends (a variable,
a matrix value, a path relative to a cd), names a .py or .sh that is no file of ours, or runs a module (-m); so
does a job that calls another workflow, and a "Build: " workflow with no script found (#520). A line that does any
of these but builds nothing (a pytest run, ruff, a comment, a message) is listed by its exact text, with its
reason, in NOT_BUILD_LINES.
The check is static: it follows what each script calls, through this repository's modules (a function, a class
and its bases), to a strict call. Importing a module that has one is not enough. It does not
run the build.
"""

import ast
import importlib.util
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

# Known not to be strict, and in no package: each entry is the issue that records it, not a reason to stay so. The
# PCIe Enumeration builds miss timing on main (#505); the LiteFury diagnostics are somebody's debugging tools (#508).
# An entry goes when its script is strict or names its exception.
KNOWN_NOT_STRICT = {
    "designs/pcie-enumeration/gateware/pcie_soc_acorn.py": "#505",
    "designs/pcie-enumeration/gateware/pcie_soc_netv2.py": "#505",
    "tmp/diag_bram.py": "#508",
    "tmp/diag_pll.py": "#508",
}

# The artifacts the test boards' bitstreams packages carry: build_debs.py stages exactly each board's artifacts().
_spec = importlib.util.spec_from_file_location("build_timing_build_debs", ROOT / "packaging" / "debs" / "build_debs.py")
_build_debs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_build_debs)
PACKAGED = {
    path.split("/")[0]
    for board in _build_debs.BOARDS.values()
    if isinstance(board, _build_debs.TestBoard)
    for _, _, path in board.artifacts()
}


# Python files a "Build: " step runs that build no design; every other one is a build script, under the check.
HELPERS = {
    "designs/_shared/patch_gtp_sitetype.py": "patches the openXC7 chipdb's GTP site type (build_in_container.sh)",
    "scripts/install_toolchains.py": "installs the toolchains",
    "designs/_shared/fasm2frames_wrapper.py": "copied into the openXC7 container as fasm2frames",
}

# Lines of "Build: " steps that name a .py but build nothing, by their exact text (blanks squeezed), each with its
# reason. A listed line is not read; a changed one no longer matches, and is read again.
NOT_BUILD_LINES = {
    "uv run --extra build --with pytest pytest -v -rs tests/test_spram.py tests/test_up5k_spram.py": "runs tests",
    "uv run --extra build --with pytest pytest -v -rs tests/test_pmod_pin_id_turns.py"
    " tests/test_pmod_pin_id_elaborate.py designs/pmod-pin-id/host/test_identify_pmod_pins.py": "runs tests",
    "uv run --extra build --with pytest pytest -v -rs tests/test_tt_display.py": "runs tests",
    "# `docker run` of the image at the digest the workflow pins (tests/test_pcie_enumeration_workflow.py checks"
    " that the": "a comment in build_in_container.sh that names a test",
    "# own lines, as in a workflow, so tests/test_reproducible_builds.py reads them as it reads the workflows'.": (
        "a comment in build_in_container.sh that names a test"
    ),
    "# BOARD netv2 (gateware/pcie_soc_netv2.py) or acorn (gateware/pcie_soc_acorn.py)": (
        "a comment in build_in_container.sh, with paths from its own folder; the builds are on other lines"
    ),
    "#!/usr/bin/env bash": "a shell script's first line",
    "uv run --extra dev ruff check designs/ddr-memory/gateware/": "runs ruff",
    "uv run --extra dev ruff check designs/spi-flash-id/gateware/": "runs ruff",
    "uv run --extra dev ruff check designs/uart/gateware/": "runs ruff",
    "uv run --extra dev ruff check designs/ethernet-test/gateware/ designs/ethernet-test/host/": "runs ruff",
    "uv run --extra dev ruff check designs/pcie-enumeration/gateware/ designs/pcie-enumeration/host/": "runs ruff",
    "curl -LsSf https://astral.sh/uv/install.sh | sh": "installs uv",
    'echo "uv_sync_retry.sh: uv sync succeeded, but writing its log failed (tee exit status ${codes[1]})" >&2': (
        "a message of scripts/uv_sync_retry.sh that names itself"
    ),
    'echo "uv_sync_retry.sh: uv sync failed (exit status $status), and not on a stalled git fetch: not retrying'
    ' (issue #465)" >&2': "a message of scripts/uv_sync_retry.sh that names itself",
}


def _step_text(run):
    """A step's commands, with each shell script of ours it runs appended, and each one those run, and so on (the
    PCIe builds' build_in_container.sh, scripts/uv_sync_retry.sh through $GITHUB_WORKSPACE)."""
    text, seen, todo = run, set(), [run]
    while todo:
        for token in _FILE.findall(_clean(todo.pop())):
            path = _ours(token)
            if path and path.endswith(".sh") and path not in seen:
                seen.add(path)
                todo.append((ROOT / path).read_text())
                text += "\n" + todo[-1]
    return text.replace("\\\n", " ")  # a command continued over lines is one line


_FILE = re.compile(r"[\w./${}+-]+\.(?:py|sh)\b")  # a .py or .sh named in a word
_RUNNER = re.compile(r"(?:[^=\s]*/)?(?:python[\d.]*|bash|sh)")  # a program that runs the file after it


def _clean(text):
    """Quotes and backslashes taken out, as the shell joins `"designs/x".py` and `x\\.py` into one word."""
    return re.sub(r"[\\'\"]", "", text)


def _ours(token):
    """The repository path a .py or .sh names, if it is a file of ours at that literal path, else None."""
    path = token.removeprefix("$GITHUB_WORKSPACE/").removeprefix("${GITHUB_WORKSPACE}/").removeprefix("./")
    return path if "$" not in path and (ROOT / path).is_file() else None


def _check_line(line, workflow, job_id, problems):
    """The .py files of ours a raw line names, with no shell parsing. The line is cut into commands at runs of ;&|
    (so `&&`, `||` and pipes too). In each command, a program that runs a file (uv run, python, sh, bash, a ./
    script) must be followed by a literal .py or .sh of ours before the command ends; runners in a row (`uv run
    --with x python`) share it. Every .py or .sh named must be ours, and no module may be run (-m). Each miss is a
    problem that names the line."""
    named, pending = set(), None
    parts = [part for part in re.split(r"(\s+|[;&|]+|[()<>`]+)", line) if part and not part.isspace()]
    for i, part in enumerate([*parts, ";"]):
        if re.fullmatch(r"[;&|]+", part):
            if pending:
                problems.append(f"{workflow}: job {job_id} runs {pending} with no file of ours: {line.strip()}")
            pending = None
            continue
        word = _clean(part)
        files = _FILE.findall(word)
        for token in files:
            if _ours(token):
                named.add(_ours(token))
            else:
                problems.append(f"{workflow}: job {job_id} names {token}, which is no file of ours: {line.strip()}")
        if files:
            pending = None
        elif word in ("-m", "--module") or word.startswith("--module="):
            problems.append(f"{workflow}: job {job_id} runs a module: {line.strip()}")
        elif _RUNNER.fullmatch(word) or word.startswith("./") or (word == "run" and _clean(parts[i - 1]) == "uv"):
            pending = pending or word
    return {path for path in named if path.endswith(".py")}


def _build_workflows():
    """(path, name, workflow) of every "Build: " workflow."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text())
        if str(workflow.get("name", "")).startswith("Build: "):
            yield path, str(workflow["name"]), workflow


def _job_lines(job):
    """Every raw line of a job's steps, blanks squeezed: comments included, nothing parsed."""
    for step in job.get("steps", []):
        for line in _step_text(step.get("run", "")).splitlines():
            yield " ".join(line.split())


def _build_lines():
    """Every line of every "Build: " step."""
    return {
        line for _, _, workflow in _build_workflows() for job in workflow["jobs"].values() for line in _job_lines(job)
    }


def _build_scripts():
    """({script: {workflow names}}, {script: {artifact names}}, [problems]) for every Python file a "Build: "
    workflow runs to build; the artifacts are those uploaded by the jobs that run it.

    Every raw line of a step (and of the .sh files of ours it runs) is read by _check_line, comments included,
    unless NOT_BUILD_LINES lists it. A program run with no literal file of ours (a variable, a matrix value, a path
    relative to a `cd`), a .py or .sh that is no file of ours, and `-m` are problems, not skips, as is a job that
    calls another workflow.
    """
    scripts, artifacts, problems = {}, {}, []
    for path, name, workflow in _build_workflows():
        found = 0
        for job_id, job in workflow["jobs"].items():
            if "uses" in job:
                problems.append(f"{path.name}: job {job_id} calls another workflow, which this test cannot read")
            uploads = {
                str(step.get("with", {}).get("name", ""))
                for step in job.get("steps", [])
                if str(step.get("uses", "")).startswith("actions/upload-artifact")
            }
            for line in _job_lines(job):
                if line in NOT_BUILD_LINES:
                    continue
                for script in _check_line(line, path.name, job_id, problems) - set(HELPERS):
                    scripts.setdefault(script, set()).add(name)
                    artifacts.setdefault(script, set()).update(uploads)
                    found += 1
        if not found:
            problems.append(f"{path.name} ({name}) builds no script this test can find")
    return scripts, artifacts, problems


SCRIPTS, ARTIFACTS, PROBLEMS = _build_scripts()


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


def _target(func, bound):
    """(file, name) of the repository function or class a call names, or None."""
    if isinstance(func, ast.Name) and func.id in bound and bound[func.id][1]:
        return bound[func.id]
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        base = bound.get(func.value.id)
        if base and base[1] is None:
            return (base[0], func.attr)
    return None


def _reach(path, roots, seen):
    """The file that makes a strict call, among *roots* (nodes of *path*) and the code they go on to call.

    Only what is called counts: a function of the script that nothing calls, or a class nothing makes, is not
    followed. A strict helper counts only as imported from platform_fixups, not a function of the same name.
    """
    tree = ast.parse(path.read_text())
    bound = _bindings(tree)
    local = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    queue, done = list(roots), set()
    while queue:
        node = queue.pop()
        if id(node) in done:
            continue
        done.add(id(node))
        if isinstance(node, ast.ClassDef):  # a class that is made: its bases too
            for base in node.bases:
                if isinstance(base, ast.Name) and base.id in local:
                    queue.append(local[base.id])
                elif _target(base, bound):
                    found = _defines_strict(*_target(base, bound), seen)
                    if found:
                        return found
        for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
            target = _target(call.func, bound)
            if target and target[0].name == "platform_fixups.py" and target[1] in STRICT:
                return path
            if isinstance(call.func, ast.Name) and call.func.id in local:
                queue.append(local[call.func.id])
            elif target:
                found = _defines_strict(*target, seen)
                if found:
                    return found
    return None


def _defines_strict(path, name, seen):
    """The file that makes a strict call when *path*'s function or class *name* is called, or None."""
    if (path, name) in seen or path.name == "platform_fixups.py":
        return None  # platform_fixups defines the helpers: a call to one is caught by name, in _reach
    seen.add((path, name))
    tree = ast.parse(path.read_text())
    local = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    if name in local:
        return _reach(path, [local[name]], seen)
    bound = _bindings(tree)
    if name in bound and bound[name][1]:  # re-exported from another module
        return _defines_strict(*bound[name], seen)
    return None


def _strict_call(path):
    """The file that makes a strict-timing call when the build script *path* runs, or None.

    It starts from what runs: the script's top-level statements (its `if __name__ == "__main__":` block among them),
    and follows the calls they make, through this repository's modules. Importing a module that has a strict call,
    or defining a function that has one and never calling it, is not enough.
    """
    tree = ast.parse(path.read_text())
    roots = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))]
    return _reach(path, roots, set())


def _exception_reasons(path):
    reasons = []
    for call in _calls(ast.parse(path.read_text()), {EXCEPTION}):
        args = list(call.args[1:]) + [kw.value for kw in call.keywords if kw.arg == "reason"]
        reasons += [a.value for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return reasons


def test_the_workflows_name_the_build_scripts():
    assert not PROBLEMS, "\n".join(PROBLEMS)
    assert (
        "tt-display-tt-fpga" in PACKAGED
        and "tt-display-tt-fpga" in ARTIFACTS["designs/tt-display/gateware/tt_display.py"]
    )
    assert "designs/tt-display/gateware/tt_display.py" in SCRIPTS
    assert any(NOT_COLLECTED in workflows for workflows in SCRIPTS.values())


# The listed ones are checked by the test below instead: no test here skips (tests.yml fails on a skip).
@pytest.mark.parametrize("script", sorted(set(SCRIPTS) - set(KNOWN_NOT_STRICT)))
def test_each_build_goes_through_require_timing_or_names_its_exception(script):
    path = ROOT / script
    strict = _strict_call(path)
    reasons = _exception_reasons(path)
    shipped = sorted(ARTIFACTS[script] & PACKAGED)
    collected = f"a package carries {', '.join(shipped)}" if shipped else "in no package"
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
def test_a_known_non_strict_build_is_in_no_package_and_still_not_strict(script):
    """An entry here cannot hide a shipped design, and goes once its script is strict or names an exception."""
    assert script in SCRIPTS, f"{script}: no Build workflow runs it any more: remove it from the list"
    shipped = sorted(ARTIFACTS[script] & PACKAGED)
    unknown = sorted(a for a in ARTIFACTS[script] if not a or "${{" in a)
    assert not shipped, f"{script}: its job uploads {shipped}, which a package carries: it must build strict"
    assert not unknown, f"{script}: an artifact name this test cannot read: {unknown}"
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


@pytest.mark.parametrize(
    "line",
    [
        'echo "#1" && uv run python designs/uart/gateware/uart_soc_tt.py',
        "echo '### Build' >> $GITHUB_STEP_SUMMARY && uv run python designs/uart/gateware/uart_soc_tt.py",
        r"echo \#1 && uv run python designs/uart/gateware/uart_soc_tt.py",
        "echo build-$(date +%s)#1 && uv run python designs/uart/gateware/uart_soc_tt.py",
        r"echo step\ #1 && uv run python designs/uart/gateware/uart_soc_tt.py",
        r"echo $'it\'s #1' && uv run python designs/uart/gateware/uart_soc_tt.py",
        "# the TT bitstream uv run python designs/uart/gateware/uart_soc_tt.py",
        "out=`uv run designs/uart/gateware/uart_soc_tt.py`>build.log",
        r"uv run python designs/uart/gateware/uart_soc_tt\.py",
        'uv run "designs/uart/gateware/uart_soc_tt".py',
        "uv run python -W ignore designs/uart/gateware/uart_soc_tt.py",
        "uv run --with pytest python designs/uart/gateware/uart_soc_tt.py --build | tee build.log",
    ],
)
def test_no_quote_or_comment_hides_a_build(line):
    """#511: the line is read raw, so a build after a quoted or escaped #, inside $'...', after a comment that a
    backslash continued, or in a comment, is still named, and checked."""
    problems = []
    assert _check_line(line, "w.yml", "j", problems) == {"designs/uart/gateware/uart_soc_tt.py"}
    assert not problems


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("uv run python designs/uart/gateware/${SCRIPT}.py", "no file of ours"),
        ('uv run python "$SCRIPT" --build', "with no file of ours"),
        ("uv run python ${{ matrix.script }}", "with no file of ours"),
        ("uv run python -m designs.uart.gateware.uart_soc_tt", "runs a module"),
        ("cd designs/uart/gateware && uv run python uart_soc_tt.py", "no file of ours"),
        ('uv run "$SCRIPT" --build', "runs run with no file of ours"),
        ("uv run ${{ matrix.script }}", "runs run with no file of ours"),
        ('bash "$BUILD"', "runs bash with no file of ours"),
        ('sh -c "$CMD"', "runs sh with no file of ours"),
        ("./$SCRIPT --build", "runs ./$SCRIPT with no file of ours"),
        ('uv run python designs/spram/gateware/spram_soc_tt.py && uv run "$S"', "runs run with no file of ours"),
        ("cd designs/pcie-enumeration && bash ./build_in_container.sh acorn cle-101 build", "no file of ours"),
        ("bash designs/pcie-enumeration/build_in_containr.sh", "no file of ours"),
    ],
)
def test_a_build_this_cannot_read_is_a_problem(line, problem):
    problems = []
    _check_line(line, "w.yml", "j", problems)
    assert any(problem in p for p in problems), problems


@pytest.mark.parametrize(("line", "reason"), sorted(NOT_BUILD_LINES.items()))
def test_a_listed_line_is_in_a_build_step_and_has_a_reason(line, reason):
    """An entry goes when its line does: a stale one cannot wait for a build to be written that matches it."""
    assert reason.strip(), f"{line!r}: an empty reason"
    assert line in _build_lines(), f"{line!r}: no Build step has this line any more"


def test_a_shell_script_of_ours_is_followed_through_github_workspace_and_inside_another():
    """#520: a .sh reached through $GITHUB_WORKSPACE, or run by another .sh, is read too, not skipped."""
    text = _step_text('bash "$GITHUB_WORKSPACE/designs/pcie-enumeration/build_in_container.sh" acorn cle-101 build')
    assert "designs/pcie-enumeration/gateware/pcie_soc_acorn.py" in text
    assert _step_text('"$GITHUB_WORKSPACE/scripts/uv_sync_retry.sh" --extra build').count("\n") > 10
