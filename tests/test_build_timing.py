"""Every design a "Build: " workflow builds either goes through require_timing() or is named, with its reason, by
timing_not_required() in its own build script (#504).

LiteX runs nextpnr with --timing-allow-fail unless told otherwise: a design that misses its clock then prints a
Warning, its job stays green, and its bitstream ships. require_timing() (or require_litex_boards_timing(), or
constrain_openxc7_clocks() on openXC7) makes nextpnr strict; the probe in test-designs PR 503 showed both forms.

The property: in a "Build: " workflow step, or a .sh of ours that a step reaches by a literal path, every .py or
.sh named must be a file of ours, every .py named is checked to build strict (or is a helper, or listed in
KNOWN_NOT_STRICT), and a program that runs a file (uv run, uv tool run, uvx, python, pypy, sh, bash, a ./ script)
must be given a literal .py or .sh of ours as its first operand, and no command's program may be a variable or a
matrix value (`"$PY" x.py`, `"$S"`, `${{ matrix.script }}`); anything else fails the test, unless its line is
listed, by exact text and with its reason, in NOT_BUILD_LINES (a pytest run, ruff, a comment, a message) (#520).

How: the lines (of each step, and of each step of a local composite action a step uses) are read as raw text,
comments included, with no shell parsing, so no quoting or comment rule can hide a build (#511). Each line is cut
into commands at runs of ;&|; quotes and backslashes are taken out of a word, as the shell joins them. A job that
calls another workflow, and a "Build: " workflow with no script found, fail.

What it does NOT see:
- an interpreter or script held in a variable and run through a program not in the list: `exec "$S"`,
  `sudo "$S"`, `env "$S"`, `timeout 600 "$S"`, `nohup "$S"`;
- a program not in the list above: `exec`, `eval`, `source` or `.` of a file, `make`, a Python script of ours
  that runs another script, and any other runner;
- a script reached through a file that is not a .sh of ours at a literal path: a Makefile, or a .sh named through
  a variable;
- inline code under `shell: python`, and an action from another repository (a local composite action, `uses: ./…`,
  is read: its steps' lines count as the calling step's, as .github/actions/install-toolchains's do);
- a .py with a suffix after it: `x.py.bak` and `x.py:main` check x.py;
- whether a Vivado build meets timing: they are not nextpnr (#507).

The check is static: it follows what each script calls, through this repository's modules (a function, a class
and its bases), to a strict call. Importing a module that has one is not enough. It does not run the build.
"""

import ast
import functools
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
    "scripts/apt_deb_cache.py": "restores, checks and downloads the toolchains' .deb files (install-toolchains action)",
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
    "me=uv_sync_retry.sh # the name its messages begin with": (
        "scripts/uv_sync_retry.sh names itself once, for its messages"
    ),
    """bash -c 'uv sync "$@" 2>&1 | tee "$0"; c=("${PIPESTATUS[@]}")""": (
        "scripts/uv_sync_retry.sh runs uv sync in a process group of its own: no design is built"
    ),
}


_FILE = re.compile(r"[\w./${}+-]+\.(?:py|sh)\b")  # a .py or .sh named in a word
# Runs the file it is given. A Python by any versioned name: python3.12, python3.13t, python3.12-dbg, pypy3.
_PY_NAME = r"(?:python|pypy)(?:\d[\d.]*)?(?:t|d|m|td)?(?:-dbg)?"  # not pythondata-software-picolibc, a package
_RUNNER = re.compile(rf"(?:[^=\s]*/)?(?:{_PY_NAME}|bash|sh|uvx)")
# Options that take the next word as their value, by the program that owns them (#520): uv's (before `run` and
# after it, and uvx's), and python's -W and -X. bash takes no value for -p, so `bash -p "$S"` runs $S.
_UV_VALUE_OPTIONS = {
    "--with",
    "--extra",
    "--python",
    "-p",
    "--group",
    "--env-file",
    "--directory",
    "--project",
    "--with-requirements",
    "--index",
    "--index-url",
    "--package",
    "--only-group",
    "--cache-dir",
    "--config-file",
}
_PYTHON_VALUE_OPTIONS = {"-W", "-X"}
_PYTHON = re.compile(rf"(?:[^=\s]*/)?{_PY_NAME}")  # a Python runner, as in _RUNNER
_UNLISTED = "; if the line builds nothing, list its exact text in NOT_BUILD_LINES with its reason"
# Reserved words a command's program follows: `if "$S"`, `then "$S"`, `! "$S"`, `time "$S"`.
_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "time"}


def _value_options(state):
    """The options that take a value for the program a command is in: uv's for uv and uvx, python's for python."""
    if state in ("uv", "uv tool", "uv run", "uv tool run") or (state or "").rsplit("/", 1)[-1] == "uvx":
        return _UV_VALUE_OPTIONS
    return _PYTHON_VALUE_OPTIONS if state and _PYTHON.fullmatch(state) else set()


def _clean(text):
    """Quotes and backslashes taken out, as the shell joins `"designs/x".py` and `x\\.py` into one word."""
    return re.sub(r"[\\'\"]", "", text)


def _ours(token):
    """The repository path a .py or .sh names, if it is a file of ours at that literal path, else None."""
    path = token.removeprefix("$GITHUB_WORKSPACE/").removeprefix("${GITHUB_WORKSPACE}/").removeprefix("./")
    return path if "$" not in path and (ROOT / path).is_file() else None


@functools.cache
def _read(path):
    """A file of ours, read once per run (#520: the mutations read the same .sh files again and again)."""
    return (ROOT / path).read_text()


def _step_text(run):
    """A step's commands, with each shell script of ours it runs appended, and each one those run, and so on (the
    PCIe builds' build_in_container.sh, scripts/uv_sync_retry.sh through $GITHUB_WORKSPACE)."""
    text, seen, todo = run, set(), [run]
    while todo:
        for token in _FILE.findall(_clean(todo.pop())):
            path = _ours(token)
            if path and path.endswith(".sh") and path not in seen:
                seen.add(path)
                todo.append(_read(path))
                text += "\n" + todo[-1]
    return text.replace("\\\n", " ")  # a command continued over lines is one line


def _check_line(line, workflow, job_id, problems):
    """The .py files of ours a raw line names, with no shell parsing. The line is cut into commands at runs of ;&|
    (so `&&`, `||` and pipes too). In each command, the first operand of a program that runs a file (uv run, uv
    tool run, uvx, python, pypy, sh, bash, a ./ script) must be a literal .py or .sh of ours, or another such
    program (`uv run --with x python a.py`); options are passed over, with the next word too where the option takes
    a value for that program (_value_options). Every .py or .sh named anywhere must be ours, and python or uv run
    may run no module (-m, --module); a -m given to another program (`gcc -march`, `git commit -m`) is no module.
    A command begins at the start of the line, after any ;&|, and after any (, ) or backtick; nothing earlier on the
    line carries past one of these. Its program (its first word after any NAME=value and any reserved word: if,
    then, do, !, time, {) may not be a variable or a matrix value, or a path with a segment that is one: what it
    runs cannot be read. The words of an array assignment, `stages=("$@")`, are data. This fails closed on some
    lines that run no variable: `[[ -n $X && $Y ]]`, `(( $n > 3 ))`, `echo $(date) $X`, a ) or a backtick pair in
    a string before a variable (`echo "built `date` $V"`), and each line of an array written over several lines whose
    value starts with a variable: write them otherwise, or list them in NOT_BUILD_LINES.
    Each miss is a problem that names the line."""
    named, state, skip = set(), None, False
    start, array, previous = True, False, ""

    def miss(what):
        problems.append(f"{workflow}: job {job_id} {what}: {line.strip()}")

    for part in [*(p for p in re.split(r"(\s+|[;&|]+|[()`]+)", line) if p and not p.isspace()), ";"]:
        if re.fullmatch(r"[()`]+", part):  # a subshell, $( ), backticks, a case pattern's ): the words count
            if part == "(" and re.fullmatch(r"[A-Za-z_]\w*\+?=", previous):
                array = True  # NAME=( … ): an array's values, until its ) or the end of the command
            else:  # no state is kept across these: a command may begin after any of them
                array, start = False, True
            previous = ""
            continue
        if re.fullmatch(r"[;&|]+", part):  # every ;&| ends the command: nothing earlier carries past it
            if state not in (None, "uv", "uv tool"):
                miss(f"runs {state} with no file of ours{_UNLISTED}")
            state, skip, start, array, previous = None, False, True, False, ""
            continue
        word = _clean(part)
        if not word:  # a lone quote, left by the split
            continue
        previous = word
        if word == "{":  # a group or a function's body: a command begins, whatever came before
            start = True
        elif start and not array and (re.match(r"[A-Za-z_]\w*\+?=", word) or word in _KEYWORDS):
            pass  # an assignment, or a reserved word before the command: the program is still to come
        elif start and not array:
            start = False
            # a variable, or a path with a segment that is one (~/$S, bin/$S): a $ inside a segment may be in a
            # quoted pattern, which this reading cuts at its | (grep -E "a${gap}b|c")
            if re.match(r"(?:[\w.~-]*/)*\$", word) and not _FILE.findall(word):
                miss(
                    f"runs {word}, a variable, as the program: write the program out; if the line builds"
                    " nothing, list its exact text in NOT_BUILD_LINES with its reason"
                )
                continue
        files = _FILE.findall(word)
        for token in files:
            if _ours(token):
                named.add(_ours(token))
            else:
                miss(f"names {token}, which is no file of ours")
        module_runner = state == "uv run" or bool(state and _PYTHON.fullmatch(state))
        if not skip and module_runner and re.fullmatch(r"-m\S*|--module(=.*)?", word):
            miss("runs a module")
        if skip:
            skip = False
        elif state is None:
            if word == "uv":
                state = "uv"
            elif not files and (_RUNNER.fullmatch(word) or word.startswith("./")):
                state = word
        elif state in ("uv", "uv tool"):  # uv's options, then its command
            if word.startswith("-"):
                skip = word in _value_options(state)
            elif (state, word) in (("uv", "run"), ("uv tool", "run")):
                state += " run"
            else:
                state = "uv tool" if (state, word) == ("uv", "tool") else None
        elif word.startswith("-"):  # a runner's option, before its first operand
            skip = word in _value_options(state)
        elif files:
            state = None
        elif _RUNNER.fullmatch(word):
            state = word
        else:
            miss(f"runs {state} with no file of ours{_UNLISTED}")
            state = None
    return {path for path in named if path.endswith(".py")}


@functools.cache
def _load(text):
    """A workflow's text, parsed once per run: the mutations change one workflow and read the others again. The
    dict is shared by every caller: read it, never change it."""
    return yaml.safe_load(text)


def _build_workflows(texts=None):
    """(path, name, workflow) of every "Build: " workflow; texts may give a workflow file's text in place of the
    file's own, by its name (test_a_mutation_of_a_build_step_is_caught_or_checked)."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = _load((texts or {}).get(path.name) or _read(path.relative_to(ROOT)))
        if str(workflow.get("name", "")).startswith("Build: "):
            yield path, str(workflow["name"]), workflow


def _step_runs(step):
    """A step's run text, or for a step that uses a local composite action (`./…`), each of its steps' run texts,
    through any local action those use. A local action with no action.yml fails: it would be a step not read."""
    uses = str(step.get("uses", ""))
    if uses.startswith("./"):
        path = ROOT / uses.removeprefix("./") / "action.yml"
        assert path.is_file(), f"{uses}: no {path.relative_to(ROOT)}, so its steps cannot be read"
        action = yaml.safe_load(path.read_text())
        assert action["runs"]["using"] == "composite", f"{uses}: not a composite action, which this test cannot read"
        for inner in action["runs"]["steps"]:
            yield from _step_runs(inner)
    yield step.get("run", "")


def _job_lines(job):
    """Every raw line of a job's steps (and of the local composite actions they use), blanks squeezed: comments
    included, nothing parsed."""
    for step in job.get("steps", []):
        for run in _step_runs(step):
            for line in _step_text(run).splitlines():
                yield " ".join(line.split())


@functools.cache
def _build_lines():
    """Every line of every "Build: " step."""
    return {
        line for _, _, workflow in _build_workflows() for job in workflow["jobs"].values() for line in _job_lines(job)
    }


def _build_scripts(texts=None):
    """({script: {workflow names}}, {script: {artifact names}}, [problems]) for every Python file a "Build: "
    workflow runs to build; the artifacts are those uploaded by the jobs that run it.

    Every raw line of a step (and of the .sh files of ours it runs) is read by _check_line, comments included,
    unless NOT_BUILD_LINES lists it. A program run with no literal file of ours (a variable, a matrix value, a path
    relative to a `cd`), a .py or .sh that is no file of ours, and `-m` are problems, not skips, as is a job that
    calls another workflow.
    """
    scripts, artifacts, problems = {}, {}, []
    for path, name, _workflow in _build_workflows(texts):
        text = (texts or {}).get(path.name) or _read(path.relative_to(ROOT))
        found, found_problems = _workflow_scripts(path.name, text)
        for script, uploads in found:
            scripts.setdefault(script, set()).add(name)
            artifacts.setdefault(script, set()).update(uploads)
        problems += found_problems
    return scripts, artifacts, problems


def _is_test(path):
    """A file of tests: under tests/, or named test_*.py (designs/pmod-pin-id/host/test_identify_pmod_pins.py)."""
    return path.startswith("tests/") or pathlib.PurePath(path).name.startswith("test_")


@functools.cache
def _workflow_scripts(filename, text):
    """(((script, frozenset of artifact names), ...), (problems, ...)) of one "Build: " workflow, by its file name
    and text: cached, so a mutation reads only the workflow it changes again (#520). A test file named on a line is
    a problem that points to NOT_BUILD_LINES, not a design built without strict timing (#520)."""
    workflow = _load(text)
    name = str(workflow["name"])
    found, problems = [], []
    for job_id, job in workflow["jobs"].items():
        if "uses" in job:
            problems.append(f"{filename}: job {job_id} calls another workflow, which this test cannot read")
        uploads = frozenset(
            str(step.get("with", {}).get("name", ""))
            for step in job.get("steps", [])
            if str(step.get("uses", "")).startswith("actions/upload-artifact")
        )
        for line in _job_lines(job):
            if line in NOT_BUILD_LINES:
                continue
            for script in sorted(_check_line(line, filename, job_id, problems) - set(HELPERS)):
                if _is_test(script):
                    problems.append(
                        f"{filename}: job {job_id} names the test file {script}: a line that runs tests builds"
                        f" nothing; list its exact text in NOT_BUILD_LINES with that reason: {line}"
                    )
                else:
                    found.append((script, uploads))
    if not found:
        problems.append(f"{filename} ({name}) builds no script this test can find")
    return tuple(found), tuple(problems)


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
        ('uv run "$SCRIPT" --build', "runs uv run with no file of ours"),
        ("uv run ${{ matrix.script }}", "runs uv run with no file of ours"),
        ('bash "$BUILD"', "runs bash with no file of ours"),
        ('sh -c "$CMD"', "runs sh with no file of ours"),
        ("./$SCRIPT --build", "runs ./$SCRIPT"),
        ('uv run python designs/spram/gateware/spram_soc_tt.py && uv run "$S"', "runs uv run with no file of ours"),
        ("cd designs/pcie-enumeration && bash ./build_in_container.sh acorn cle-101 build", "no file of ours"),
        ("bash designs/pcie-enumeration/build_in_containr.sh", "no file of ours"),
        ('uv run python "$X" designs/uart/gateware/uart_soc_tt.py --build', "runs python with no file of ours"),
        ('uv run "$TOOL" designs/uart/gateware/uart_soc_tt.py', "runs uv run with no file of ours"),
        ('uv -q run "$SCRIPT"', "runs uv run with no file of ours"),
        ('uv --directory designs/uart run "$S"', "runs uv run with no file of ours"),
        ('uvx "$SCRIPT"', "runs uvx with no file of ours"),
        ('uv tool run "$S"', "runs uv tool run with no file of ours"),
        ('pypy3 "$S"', "runs pypy3 with no file of ours"),
        ("python3 <<'PY'", "runs python3 with no file of ours"),
        ('(uv run "$S")', "runs uv run with no file of ours"),
        ('out=`uv run "$S"`', "runs uv run with no file of ours"),
        ('python < "$S"', "runs python with no file of ours"),
        ('bash -p "$S" designs/pcie-enumeration/build_in_container.sh', "runs bash with no file of ours"),
        ('sh -X "$S" designs/pcie-enumeration/build_in_container.sh', "runs sh with no file of ours"),
        ('python -p "$S" designs/uart/gateware/uart_soc_tt.py', "runs python with no file of ours"),
        ("uv run --with x -m designs.uart.gateware.uart_soc_tt", "runs a module"),
        ("python3 -mpytest tests/test_spram.py", "runs a module"),
        ("/usr/bin/python3 --module=pytest", "runs a module"),
        ('"$PY" -m designs.uart.gateware.uart_soc_tt', "runs $PY, a variable, as the program"),
        ("A=1 B=2 $PYTHON designs/uart/gateware/uart_soc_tt.py", "runs $PYTHON, a variable, as the program"),
        ('echo x && (cd d; "$S")', "runs $S, a variable, as the program"),
        ("out=`$PY x`", "runs $PY, a variable, as the program"),
        ('echo $("$PY" x)', "runs $PY, a variable, as the program"),
        ("echo `$PY x`", "runs $PY, a variable, as the program"),
        ("${{ matrix.script }}", "write the program out"),
        ('if true; then "$S"; fi', "runs $S, a variable"),
        ('for s in a b; do "$s"; done', "runs $s, a variable"),
        ('true || ! "$S"', "runs $S, a variable"),
        ('{ "$S"; }', "runs $S, a variable"),
        ('time "$S"', "runs $S, a variable"),
        ('while "$S"; do true; done', "runs $S, a variable"),
        ('case x in x) "$S" ;; esac', "runs $S, a variable"),
        ('build() { "$PY" x; }', "runs $PY, a variable"),
        ("~/$S --build", "runs ~/$S, a variable"),
        ("bin/$S --build", "runs bin/$S, a variable"),
        ("../$S --build", "runs ../$S, a variable"),
        ('echo [[ ; uv run "$S"', "runs uv run with no file of ours"),
        ("echo [[ ; cat f | python3", "runs python3 with no file of ours"),
        ('echo "((" ; "$S"', "runs $S, a variable"),
        ('echo "a`b" ; out=`"$S"`', "runs $S, a variable"),
        ('case x in (a) "$S" ;; esac', "runs $S, a variable"),
        ('echo $((a+(b))); case x in y) "$S" ;; esac', "runs $S, a variable"),
        ('[[ -n "$X" && $Y == 1 ]]', "runs $Y, a variable"),
        ("(( $n > 3 ))", "runs $n, a variable"),
        ('x=(a ; "$S"', "runs $S, a variable"),
        ('x= ; ( "$S" )', "runs $S, a variable"),
        ('FOO= && ("$S")', "runs $S, a variable"),
        ("python3.13t -m designs.uart.gateware.uart_soc_tt", "runs a module"),
        ("python3.12-dbg -m designs.uart.gateware.uart_soc_tt", "runs a module"),
        ("python3.13td -m designs.uart.gateware.uart_soc_tt", "runs a module"),
        ("python3.13t-dbg -m designs.uart.gateware.uart_soc_tt", "runs a module"),
        ('python3.13t "$S"', "runs python3.13t with no file of ours"),
        ('uv run "$S"', "list its exact text in NOT_BUILD_LINES"),
    ],
)
def test_a_build_this_cannot_read_is_a_problem(line, problem):
    problems = []
    _check_line(line, "w.yml", "j", problems)
    assert any(problem in p for p in problems), problems


@pytest.mark.parametrize(
    "line",
    [
        "gcc -march=rv32i -mabi=ilp32 -c x.c && uv run python designs/uart/gateware/uart_soc_tt.py",
        'git commit -m "a build" && uv run python designs/uart/gateware/uart_soc_tt.py',
        "uv run python designs/uart/gateware/uart_soc_tt.py -m 1",
        "uvx -p 3.12 designs/uart/gateware/uart_soc_tt.py && echo -m",
        "uv run python -X dev -W ignore designs/uart/gateware/uart_soc_tt.py",
        "uv run --with -mx python designs/uart/gateware/uart_soc_tt.py",
    ],
)
def test_a_dash_m_that_runs_no_module_is_no_problem(line):
    """#520: -m is a module only for python or uv run, before their operand: `gcc -march`, `git commit -m` and an
    argument of the script are not; and an option takes a value only for the program that owns it."""
    problems = []
    assert _check_line(line, "w.yml", "j", problems) == {"designs/uart/gateware/uart_soc_tt.py"}
    assert not problems


@pytest.mark.parametrize(
    "line",
    [
        'stages=("$@") && uv run python designs/uart/gateware/uart_soc_tt.py',
        'GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_tt.py',
        '"$GITHUB_WORKSPACE/scripts/uv_sync_retry.sh" && uv run python designs/uart/gateware/uart_soc_tt.py',
        'echo "$PY" && uv run python designs/uart/gateware/uart_soc_tt.py',
        "for s in a b; do uv run python designs/uart/gateware/uart_soc_tt.py; done",
        "n=$((n + 1)) && grep -E 'a${gap}b|c' f && uv run python designs/uart/gateware/uart_soc_tt.py",
        '[ ! "$X" ] && uv run python designs/uart/gateware/uart_soc_tt.py',
        'case "$X" in a|b) uv run python designs/uart/gateware/uart_soc_tt.py ;; esac',
    ],
)
def test_a_variable_that_is_not_the_program_is_no_problem(line):
    """#520: a variable in an array's values, an assignment, a path to a script of ours or an argument is not a
    command's program."""
    problems = []
    assert _check_line(line, "w.yml", "j", problems) == {"designs/uart/gateware/uart_soc_tt.py"}
    assert not problems


def test_a_test_file_on_a_new_line_points_to_the_list_and_is_no_design():
    """#520: a new line that runs tests is a problem that names the line and NOT_BUILD_LINES, and its test files are
    not reported as designs built without strict timing."""
    line = "uv run --extra build --with pytest pytest -v -rs tests/test_spram.py tests/test_build_timing.py"
    text = (WORKFLOWS / _UART).read_text().replace(_U, line + " && " + _U)
    scripts, _, problems = _build_scripts({_UART: text})
    assert not {s for s in scripts if _is_test(s)}, sorted(scripts)
    named = [p for p in problems if "names the test file" in p]
    assert len(named) == 2 and all("NOT_BUILD_LINES" in p and line in p for p in named), problems
    assert "designs/uart/gateware/uart_soc_tt.py" in scripts


def test_a_mutation_leaves_the_workflows_as_they_are_read():
    """#520: the workflows are parsed and checked once and cached; a mutation must neither be served the cached
    result of the file it changes nor change what the next reading of the real files gives."""
    text = (WORKFLOWS / _UART).read_text().replace(_U, 'uv run "$SCRIPT"')
    assert any("runs uv run with no file of ours" in p for p in _build_scripts({_UART: text})[2])
    assert _build_scripts() == (SCRIPTS, ARTIFACTS, PROBLEMS)


@pytest.mark.parametrize(("line", "reason"), sorted(NOT_BUILD_LINES.items()))
def test_a_listed_line_is_in_a_build_step_and_has_a_reason(line, reason):
    """An entry goes when its line does: a stale one cannot wait for a build to be written that matches it."""
    assert reason.strip(), f"{line!r}: an empty reason"
    assert line in _build_lines(), f"{line!r}: no Build step has this line any more"


def test_a_local_composite_action_is_read_as_its_steps():
    """#453: the toolchain install moved into .github/actions/install-toolchains; its lines are still read, so a
    build there would be checked, and its scripts are the listed helpers, not builds."""
    job = {"steps": [{"uses": "actions/checkout@v4"}, {"uses": "./.github/actions/install-toolchains"}]}
    lines = list(_job_lines(job))
    assert 'python3 "$GITHUB_WORKSPACE/scripts/apt_deb_cache.py" check "$RUNNER_TEMP/apt-debs" "$CACHE_HIT"' in lines
    install = 'python3 "$GITHUB_WORKSPACE/scripts/install_toolchains.py" --apt-archives "$RUNNER_TEMP/apt-debs" $KINDS'
    assert install in lines and install in _build_lines()
    problems = []
    assert (
        {s for line in lines for s in _check_line(line, "w.yml", "j", problems)}
        == {
            "scripts/apt_deb_cache.py",
            "scripts/install_toolchains.py",
        }
        <= set(HELPERS)
    )
    assert not problems
    with pytest.raises(AssertionError, match=r"no \.github/actions/missing/action\.yml"):
        list(_job_lines({"steps": [{"uses": "./.github/actions/missing"}]}))


def test_a_shell_script_of_ours_is_followed_through_github_workspace_and_inside_another():
    """#520: a .sh reached through $GITHUB_WORKSPACE, or run by another .sh, is read too, not skipped."""
    text = _step_text('bash "$GITHUB_WORKSPACE/designs/pcie-enumeration/build_in_container.sh" acorn cle-101 build')
    assert "designs/pcie-enumeration/gateware/pcie_soc_acorn.py" in text
    assert _step_text('"$GITHUB_WORKSPACE/scripts/uv_sync_retry.sh" --extra build').count("\n") > 10


# Mutations of the Build workflows, each with what the test must make of it: "caught" (a problem), "checked" (the
# design is still named, and so checked strict) or "unseen" (neither: one of the module docstring's NOT-seen forms,
# kept here so that list stays true). PR 506's, #511's (M51-M56) and #520's (M57-M62, X1-X10, L2-L9, Y1-Y5, V1-V9).
_U = "uv run python designs/uart/gateware/uart_soc_tt.py"
_B = 'GIT_CEILING_DIRECTORIES="$PWD" ' + _U
_UART, _PCIE, _TTD = "build-uart-test.yml", "pcie-enumeration-build.yml", "tt-display-build.yml"
_SH = "bash designs/pcie-enumeration/build_in_container.sh"
MUTATIONS = [
    ("M3 ${SCRIPT}.py", _UART, "designs/uart/gateware/uart_soc_tt.py", "designs/uart/gateware/${SCRIPT}.py", "caught"),
    (
        "M3b python -m",
        _UART,
        "python designs/uart/gateware/uart_soc_tt.py",
        "python -m designs.uart.gateware.uart_soc_tt",
        "caught",
    ),
    (
        "M3c sh for the PCIe script",
        _PCIE,
        "run: " + _SH,
        "run: sh designs/pcie-enumeration/build_in_container.sh",
        "checked",
    ),
    (
        "M7 a job that calls a workflow",
        _TTD,
        "\njobs:\n",
        "\njobs:\n  reused:\n    uses: ./.github/workflows/lint.yml\n",
        "caught",
    ),
    ("M11 python $SCRIPT", _UART, _U, 'uv run python "$SCRIPT"', "caught"),
    ("M12 python matrix value", _UART, _U, "uv run python ${{ matrix.script }}", "caught"),
    ("M13 cd, then python x.py", _UART, _U, "cd designs/uart/gateware && uv run python uart_soc_tt.py", "caught"),
    ("M16 uv run x.py", _UART, _U, "uv run designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("M17 /usr/bin/python3", _UART, _U, "/usr/bin/python3 designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("M18 .venv/bin/python", _UART, _U, ".venv/bin/python designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("M19 python3.12", _UART, _U, "uv run python3.12 designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("M20 ./x.py", _UART, _U, "./designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("M20b python3.12 $S", _UART, _U, 'uv run python3.12 "$S"', "caught"),
    ("M26 --with pytest", _UART, _U, "uv run --with pytest python designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("M27 uv run -m", _UART, _U, "uv run -m designs.uart.gateware.uart_soc_tt", "caught"),
    ("M28 echo step #1 &&", _UART, _U, 'echo "step #1" && ' + _U, "checked"),
    ("M29 pytest && build", _UART, _U, "uv run pytest tests/test_spram.py && " + _U, "caught"),
    ("M30 uv run --module", _UART, _U, "uv run --module designs.uart.gateware.uart_soc_tt", "caught"),
    (
        "M35 --with pytest>=8",
        _UART,
        _U,
        'uv run --with "pytest>=8" python designs/uart/gateware/uart_soc_tt.py',
        "checked",
    ),
    (
        "M36 --with pytest==8.3",
        _UART,
        _U,
        "uv run --with pytest==8.3 python designs/uart/gateware/uart_soc_tt.py",
        "checked",
    ),
    ("M39 python3 -m pytest &&", _UART, _U, "python3 -m pytest tests/test_spram.py && " + _U, "caught"),
    (
        "M42 a trailing comment",
        _UART,
        _U + " \\",
        _U + " --build  # tested by pytest later\n          true \\",
        "checked",
    ),
    ("M42b echo 'step#1' &&", _UART, _U, "echo 'step#1' && " + _U, "checked"),
    (
        "M43 (uv run x.py)",
        _UART,
        _B + " \\",
        "(uv run designs/uart/gateware/uart_soc_tt.py --build)\n          true \\",
        "checked",
    ),
    (
        "M44 x.py>build.log",
        _UART,
        _B + " \\",
        "uv run designs/uart/gateware/uart_soc_tt.py>build.log\n          true \\",
        "checked",
    ),
    ("M45 ${#a[@]}", _UART, _B, "[ ${#a[@]} -ge 0 ] && " + _U, "checked"),
    ("M46 echo step#1 &&", _UART, _U, "echo step#1 && " + _U, "checked"),
    (
        "M48 backticks",
        _UART,
        _B + " \\",
        "out=`uv run designs/uart/gateware/uart_soc_tt.py`\n          true \\",
        "checked",
    ),
    ("M49 $#", _UART, _B, "[ $# -ge 0 ] && " + _U, "checked"),
    ('M51 echo "#1" &&', _UART, _B, 'echo "#1" && ' + _U, "checked"),
    ("M52 echo '### Build' >>", _UART, _B, "echo '### Build' >> $GITHUB_STEP_SUMMARY && " + _U, "checked"),
    ("M53 $(date)#1", _UART, _B, "echo build-$(date +%s)#1 && " + _U, "checked"),
    ("M54 step\\ #1", _UART, _B, "echo step\\ #1 && " + _U, "checked"),
    ("M55 $'it\\'s #1'", _UART, _B, "echo $'it\\'s #1' && " + _U, "checked"),
    ("M56 a comment continued by a backslash", _UART, _B, "# the TT bitstream \\\n          " + _U, "checked"),
    ("M57 uv run $SCRIPT", _UART, _U, 'uv run "$SCRIPT"', "caught"),
    ("M58 uv run matrix value", _UART, _U, "uv run ${{ matrix.script }}", "caught"),
    (
        "M59 $GITHUB_WORKSPACE/....sh",
        _PCIE,
        _SH,
        'bash "$GITHUB_WORKSPACE/designs/pcie-enumeration/build_in_container.sh"',
        "checked",
    ),
    ("M60 cd, then ./....sh", _PCIE, _SH, "cd designs/pcie-enumeration && bash ./build_in_container.sh", "caught"),
    ("M61 x\\.py", _UART, _U, "uv run python designs/uart/gateware/uart_soc_tt\\.py", "checked"),
    ('M62 "x".py', _UART, _U, 'uv run "designs/uart/gateware/uart_soc_tt".py', "checked"),
    ("X1 python $X x.py", _UART, _U, 'uv run python "$X" designs/uart/gateware/uart_soc_tt.py', "caught"),
    ("X2 uv run $TOOL x.py", _UART, _U, 'uv run "$TOOL" designs/uart/gateware/uart_soc_tt.py', "caught"),
    ("X3 python -W ignore x.py", _UART, _U, "uv run python -W ignore designs/uart/gateware/uart_soc_tt.py", "checked"),
    ("X4 uv -q run $S", _UART, _U, 'uv -q run "$SCRIPT"', "caught"),
    ("X5 uv --directory d run $S", _UART, _U, 'uv --directory designs/uart run "$S"', "caught"),
    ("X6 uvx $S", _UART, _U, 'uvx "$SCRIPT"', "caught"),
    ("X7 uv tool run $S", _UART, _U, 'uv tool run "$S"', "caught"),
    ("X8 pypy3 $S", _UART, _U, 'pypy3 "$S"', "caught"),
    ("X9 python3 here-doc", _UART, _U, "python3 <<'PY'", "caught"),
    ("X10 (uv run $S)", _UART, _B + " \\", '(uv run "$S" --build)\n          true \\', "caught"),
    ("Y1 bash -p $S x.sh", _PCIE, _SH, 'bash -p "$S" designs/pcie-enumeration/build_in_container.sh', "caught"),
    ("Y2 sh -X $S x.sh", _PCIE, _SH, 'sh -X "$S" designs/pcie-enumeration/build_in_container.sh', "caught"),
    ("Y3 a new pytest line", _UART, _U, "uv run --with pytest pytest tests/test_spram.py", "caught"),
    ("Y4 gcc -march, then the build", _UART, _U, "gcc -march=rv32i -c x.c && " + _U, "checked"),
    ("V1 $PY $SCRIPT", _UART, _U, '"$PY" "$SCRIPT"', "caught"),
    ("L2 exec $S", _UART, _U, 'exec "$S"', "unseen"),
    ("L3 source $S", _UART, _U, 'source "$S"', "unseen"),
    ("V2 a bare $S", _UART, _U, '"$S"', "caught"),
    ("L5 make", _UART, _U, "make build", "unseen"),
    ("L8 sudo $S", _UART, _U, 'sudo "$S"', "unseen"),
    ("L9 timeout 600 $S", _UART, _U, 'timeout 600 "$S"', "unseen"),
    ("V3 $PY -m", _UART, _U, '"$PY" -m designs.uart.gateware.uart_soc_tt', "caught"),
    ("V4 $PYTHON -m", _UART, _U, "$PYTHON -m designs.uart.gateware.uart_soc_tt", "caught"),
    ("V5 a matrix value as the program", _UART, _U, "${{ matrix.script }} --build", "caught"),
    ("V6 $PY x.py", _UART, _U, '"$PY" designs/uart/gateware/uart_soc_tt.py', "caught"),
    ("V7 X=1 $PY, then the build", _UART, _U, 'X=1 "$PY" x && ' + _U, "caught"),
    ("V8 if true; then $S", _UART, _U, 'if true; then "$S"; fi', "caught"),
    ("V9 a function's body", _UART, _U, 'build() { "$PY" x; } && build', "caught"),
    ("Y5 python3.13t -m", _UART, _U, "python3.13t -m designs.uart.gateware.uart_soc_tt", "caught"),
]
_TARGET = {
    _UART: "designs/uart/gateware/uart_soc_tt.py",
    _PCIE: "designs/pcie-enumeration/gateware/pcie_soc_acorn.py",
    _TTD: "designs/tt-display/gateware/tt_display.py",
}


@pytest.mark.parametrize(("label", "workflow", "old", "new", "expected"), MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_a_mutation_of_a_build_step_is_caught_or_checked(label, workflow, old, new, expected):
    """#520: a build step changed so as to hide its design either fails the test or still names the design. Only
    the module docstring's NOT-seen forms may go unseen, and they are named here."""
    text = (WORKFLOWS / workflow).read_text()
    assert old in text, f"{label}: {old!r} is no longer in {workflow}: update the mutation"
    scripts, _, problems = _build_scripts({workflow: text.replace(old, new)})
    seen = "caught" if problems else "checked" if _TARGET[workflow] in scripts else "unseen"
    assert seen == expected, f"{label}: {seen}, not {expected}; problems: {problems[:3]}"
