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
import importlib.util
import pathlib
import re
import shlex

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


def _step_text(run):
    """A step's commands, with each shell script of ours it runs appended (the PCIe builds' build_in_container.sh)."""
    for shell in sorted(set(re.findall(r"[\w./-]+\.sh\b", run))):
        if (ROOT / shell.removeprefix("./")).is_file():
            run += "\n" + (ROOT / shell.removeprefix("./")).read_text()
    joined = []
    for line in run.split("\n"):
        if joined and _continues(joined[-1]):
            joined[-1] = joined[-1][:-1] + " " + line  # a command continued over lines is one line
        else:
            joined.append(line)
    return "\n".join(joined)


def _continues(line):
    """Whether a line goes on in the next one: it ends in an unescaped backslash that no comment holds. In bash a
    comment ends at the newline even after a backslash, so `# build the bitstream \\` does not swallow the build
    on the next line. A line this cannot read is joined, and _commands then says so."""
    if (len(line) - len(line.rstrip("\\"))) % 2 == 0:
        return False
    try:
        return _comment_start(line[:-1]) is None
    except ValueError:  # a quote open across lines: bash goes on too
        return True


# uv run options that take a value as the next word.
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
}


def _comment_start(line):
    """Where bash's comment starts in a line, or None. Read from the raw text, before shlex takes the quotes away
    (#511): a comment starts only at an unquoted, unescaped # at the start of a word, and a word starts only after
    the line's start or an unquoted, unescaped blank or one of ;&|<>(). So `"#1"`, `'### x'`, `$'it\\'s #1'`, `\\#1`,
    `a\\ #b`, `$#`, `${#x}`, `a#b`, `$(date)#1` and `$((1+1))#x` are words, while `(cmd)#c` is a comment, as in
    bash. Raises ValueError for a quote, `$(`, `${` or backtick left open, so the caller reports the line.
    """
    stack = []  # what is open: ' " $' (quotes), $( ( (substitution, parentheses inside it), ` and ${
    at_start, i = True, 0
    while i < len(line):
        c, top = line[i], stack[-1] if stack else None
        if top == "'":
            if c == "'":
                stack.pop()
            i += 1
            continue
        if c == "\\":  # escapes the next character everywhere but in '...'; an escaped character is part of a word
            at_start, i = False, i + 2
            continue
        if top == "$'":
            if c == "'":
                stack.pop()
        elif top == '"':
            if c == '"':
                stack.pop()
            elif line.startswith(("$(", "${"), i):
                stack.append(line[i : i + 2])
                i += 1
            elif c == "`":
                stack.append(c)
        elif c == "#" and at_start and not stack:
            return i
        elif line.startswith(("$'", "$(", "${"), i):
            stack.append(line[i : i + 2])
            at_start, i = False, i + 1
        elif c in "'\"" or (c == "`" and top != "`"):
            stack.append(c)
            at_start = False
        elif (c == "`" and top == "`") or (c == "}" and top == "${"):
            stack.pop()
            at_start = False
        elif c == "(" and top in ("$(", "("):
            stack.append(c)
        elif c == ")" and top in ("$(", "("):
            at_start = stack.pop() == "("  # the end of $(...) is inside a word; a ( ... ) inside it is not
        else:
            at_start = c in " \t;&|<>()"
        i += 1
    if stack:
        raise ValueError(f"no closing for {stack[-1]!r}")
    return None


def _commands(line):
    """The commands of one shell line, each a list of words: split at &&, ||, ;, | outside quotes, with bash's
    comment (_comment_start) cut off first."""
    cut = _comment_start(line)
    lexer = shlex.shlex(line if cut is None else line[:cut], posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands, words = [], []
    for word in lexer:
        if word and set(word) <= set(";&|"):
            commands.append(words)
            words = []
        else:
            words.append(word)
    return [c for c in [*commands, words] if c]


def _program(words):
    """The program a command runs: past VAR=value, `uv run` and its options, and `python -m`."""
    words = [w for w in words]
    while words and re.match(r"^\w+=", words[0]):
        words.pop(0)
    if words[:2] == ["uv", "run"]:
        words = words[2:]
        while words and words[0].startswith("-"):
            option = words.pop(0)
            if option in _UV_VALUE_OPTIONS and words:
                words.pop(0)
    if words and re.fullmatch(r"(?:[^=\s]*/)?python[\d.]*", words[0]) and words[1:2] == ["-m"] and len(words) > 2:
        return words[2]
    return words[0].rsplit("/", 1)[-1] if words else None


def _check_command(words, workflow, job_id, problems):
    """The .py files of ours a command names; each interpreter must be given one, and each .py must be ours."""
    named = set()
    for i, word in enumerate(words):
        if re.fullmatch(r"(?:[^=\s]*/)?python[\d.]*", word):
            rest = [w for w in words[i + 1 :] if not w.startswith("-")]
            if not rest or not rest[0].endswith(".py"):
                problems.append(f"{workflow}: job {job_id} runs {word} with no file of ours: {' '.join(words)}")
        # A .py anywhere in a word: `(uv run x.py)`, `x.py>log`, `` `uv run x.py` ``.
        for token in re.findall(r"[\w./${}-]+\.py\b", word):
            script = token.removeprefix("$GITHUB_WORKSPACE/").removeprefix("${GITHUB_WORKSPACE}/").removeprefix("./")
            if "$" in script or not (ROOT / script).is_file():
                problems.append(f"{workflow}: job {job_id} names {token}, which is no file of ours")
            else:
                named.add(script)
    return named


def _build_scripts():
    """({script: {workflow names}}, {script: {artifact names}}, [problems]) for every Python file a "Build: "
    workflow runs to build; the artifacts are those uploaded by the jobs that run it.

    Every .py a step names (outside a comment and the files a pytest there runs) must be a file of this repository
    at that literal path, and every python interpreter it runs must be given one: anything else (a variable, a matrix
    value, `-m`, a path relative to a `cd`) is a problem, not a skip, as is a job that calls another workflow.
    """
    scripts, artifacts, problems = {}, {}, []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text())
        name = str(workflow.get("name", ""))
        if not name.startswith("Build: "):
            continue
        found = 0
        for job_id, job in workflow["jobs"].items():
            if "uses" in job:
                problems.append(f"{path.name}: job {job_id} calls another workflow, which this test cannot read")
            uploads = {
                str(step.get("with", {}).get("name", ""))
                for step in job.get("steps", [])
                if str(step.get("uses", "")).startswith("actions/upload-artifact")
            }
            for step in job.get("steps", []):
                for line in _step_text(step.get("run", "")).splitlines():
                    try:
                        commands = _commands(line)
                    except ValueError as e:  # a quote this test cannot pair: it cannot say what runs
                        problems.append(f"{path.name}: job {job_id}: cannot read {line.strip()!r} ({e})")
                        continue
                    for words in commands:
                        if _program(words) == "pytest":  # runs tests, not builds
                            continue
                        if {"-m", "--module"} & set(words) or any(w.startswith("--module=") for w in words):
                            problems.append(
                                f"{path.name}: job {job_id} runs a module ({' '.join(words)}): no file of ours"
                            )
                        self_named = _check_command(words, path.name, job_id, problems)
                        for script in self_named - set(HELPERS):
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
    ("line", "commands"),
    [
        ('echo "#1" && uv run python x.py', [["echo", "#1"], ["uv", "run", "python", "x.py"]]),
        ("echo '### Build' >> $GITHUB_STEP_SUMMARY && python x.py",
         [["echo", "### Build", ">>", "$GITHUB_STEP_SUMMARY"], ["python", "x.py"]]),
        (r"echo \#1 && python x.py", [["echo", "#1"], ["python", "x.py"]]),
        ("[ $# -ge 0 ] && python x.py", [["[", "$#", "-ge", "0", "]"], ["python", "x.py"]]),
        ("echo ${#a[@]} step#1 && python x.py", [["echo", "${#a[@]}", "step#1"], ["python", "x.py"]]),
        ("python x.py  # tested by pytest later", [["python", "x.py"]]),
        ("python x.py;# a comment after a separator", [["python", "x.py"]]),
        ("# a whole-line comment && python x.py", []),
        ("echo build-$(date +%s)#1 && python x.py", [["echo", "build-$(date", "+%s)#1"], ["python", "x.py"]]),
        ("echo $((1+1))#x `echo y`#z ${x}#y {a,#b} && python x.py",
         [["echo", "$((1+1))#x", "`echo", "y`#z", "${x}#y", "{a,#b}"], ["python", "x.py"]]),
        (r"echo step\ #1 && python x.py", [["echo", "step #1"], ["python", "x.py"]]),
        (r"echo a\;#b && python x.py", [["echo", "a;#b"], ["python", "x.py"]]),
        ("echo \"$(echo \"#\")\" && python x.py", [["echo", "$(echo #)"], ["python", "x.py"]]),
        ("(cd build)#a comment && python x.py", [["(cd", "build)"]]),
    ],
)  # fmt: skip
def test_a_hash_starts_a_comment_only_where_bash_starts_one(line, commands):
    """#511: a quoted or escaped # is a word, as in bash; so are $#, ${#x} and a#b. Only an unquoted # that begins
    a word starts a comment, so nothing after a quoted "#1" goes unchecked."""
    assert _commands(line) == commands


def test_ansi_c_quotes_and_open_substitutions_are_read_or_refused():
    """$'...' is a quote in which a backslash escapes, so `$'it\\'s #1'` holds no comment; a $( left open on its
    line cannot be read, and says so rather than hiding what follows (#511 review)."""
    assert _comment_start("echo $'it\\'s #1' && python x.py") is None
    with pytest.raises(ValueError):
        _comment_start("echo $(date && python x.py")


@pytest.mark.parametrize(
    ("run", "lines"),
    [
        ("# build the bitstream \\\npython x.py", ["# build the bitstream \\", "python x.py"]),
        ("python x.py \\\n  --build", ["python x.py    --build"]),
        ("echo a\\\\\npython x.py", ["echo a\\\\", "python x.py"]),
    ],
)
def test_a_backslash_ends_a_comment_line_not_continues_it(run, lines):
    """In bash a comment ends at the newline, even after a backslash: the next line runs, so it is read."""
    assert _step_text(run).splitlines() == lines
