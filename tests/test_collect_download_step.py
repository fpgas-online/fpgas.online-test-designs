"""The Collect Bitstreams download step, run as written under `bash -e` with a fake `gh` (issue #546).

Each of the step's `gh api` calls goes through scripts/gh_api_retry.sh: a call that fails once is tried again and the
step goes on; a call that fails every time stops the step with an ::error naming the call. The workflow list on a
pull request is read into a variable before its loop, so its failure stops the step instead of skipping the loop.
"""

import json
import os
import pathlib
import re
import subprocess
import zipfile

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "collect-bitstreams.yml"
STEP = "Download artifacts from all build workflows"
GH_503 = "gh: No server is currently available to service your request. (HTTP 503)"

# A fake `gh`: the first rule whose key is in its arguments answers, with that rule's next outcome (the last one
# repeats). "fail" is gh's 503; "zip" is the test's zip file; anything else is printed as the call's output.
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
argv = " ".join(sys.argv[1:])
rules = json.load(open(os.environ["FAKE_GH_RULES"]))
state_path = os.environ["FAKE_GH_STATE"]
state = json.load(open(state_path)) if os.path.exists(state_path) else {}
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(argv + "\\n")
for key, outcomes in rules:
    if key in argv:
        n = state.get(key, 0)
        state[key] = n + 1
        json.dump(state, open(state_path, "w"))
        outcome = outcomes[min(n, len(outcomes) - 1)]
        if outcome in ("fail", "fail-empty"):
            if outcome == "fail":
                sys.stdout.write("HALF")
            sys.stderr.write(os.environ["FAKE_GH_503"] + "\\n")
            sys.exit(1)
        if outcome == "zip":
            sys.stdout.buffer.write(open(os.environ["FAKE_GH_ZIP"], "rb").read())
        else:
            sys.stdout.write(outcome + "\\n")
        sys.exit(0)
sys.stderr.write("fake gh: no rule for: " + argv + "\\n")
sys.exit(99)
"""

# The calls, by a key found only in each one's arguments, with what each answers when it works. Order matters: the
# first matching key answers ("workflow_id" is in the `ran` call's filter, which shares the runs endpoint).
CALLS = {
    "ran": ("workflow_id", "1"),
    "runs": ("actions/runs?head_sha=abc", "11"),
    "build_workflows": ("actions/workflows?per_page", "1\n2"),
    "wf_runs": ("actions/workflows/2/runs", "21 def completed success main push Build: X"),
    "list11": ("actions/runs/11/artifacts", "101 uart-arty"),
    "list21": ("actions/runs/21/artifacts", "201 x-board"),
    "zip": ("/zip", "zip"),
}
# What each call's ::error names (its GH_API_WHAT and its endpoint).
NAMED = {
    "runs": "'gh api repos/o/r/actions/runs?head_sha=abc&per_page=100' (this commit's build runs)",
    "ran": "'gh api repos/o/r/actions/runs?head_sha=abc&per_page=100' (the workflows that ran on this commit)",
    "build_workflows": "'gh api repos/o/r/actions/workflows?per_page=100' (the active build workflows)",
    "wf_runs": "'gh api repos/o/r/actions/workflows/2/runs?per_page=100' (the newest runs of workflow 2)",
    "list11": "'gh api repos/o/r/actions/runs/11/artifacts' (the artifact list of run 11)",
    "zip": "'gh api repos/o/r/actions/artifacts/101/zip' (uart-arty from run 11)",
}


def _step_script(tmp_path):
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["collect"]["steps"]
    run = next(s["run"] for s in steps if s.get("name") == STEP)
    zips = tmp_path / "zips"
    zips.mkdir()
    # The repository name GitHub fills in, and the runner's temp dir where the step puts each zip.
    run = run.replace("${{ github.repository }}", "o/r").replace("/" + "tmp/", f"{zips}/")
    assert "${{" not in run
    script = tmp_path / "step.sh"
    script.write_text(run)
    return script


def _run_step(tmp_path, event, overrides=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    rules = [[key, [ok]] for key, ok in CALLS.values()]
    for name, outcomes in (overrides or {}).items():
        key, ok = CALLS[name]
        rules[[r[0] for r in rules].index(key)] = [key, [ok if o == "ok" else o for o in outcomes]]
    (tmp_path / "rules.json").write_text(json.dumps(rules))
    with zipfile.ZipFile(tmp_path / "artifact.zip", "w") as z:
        z.writestr("design.bit", b"bits")
    work = tmp_path / "work"
    work.mkdir()
    env = dict(
        os.environ,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_GH_RULES=str(tmp_path / "rules.json"),
        FAKE_GH_STATE=str(tmp_path / "state.json"),
        FAKE_GH_LOG=str(tmp_path / "gh.log"),
        FAKE_GH_ZIP=str(tmp_path / "artifact.zip"),
        FAKE_GH_503=GH_503,
        GITHUB_WORKSPACE=str(REPO),
        RUNNER_TEMP=str(tmp_path),
        HEAD_SHA="abc",
        EVENT=event,
        GH_TOKEN="not-a-token",
        GH_API_PAUSE="0",
    )
    p = subprocess.run(
        ["bash", "-e", str(_step_script(tmp_path))],  # GitHub runs a step's script with `bash -e {0}`
        cwd=work,
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    return p, work


def _downloaded(work):
    return sorted(str(f.relative_to(work)) for f in work.glob("bitstreams/*/*"))


@pytest.mark.parametrize(
    "event, expected",
    [
        ("push", ["bitstreams/uart-arty/design.bit"]),
        ("pull_request", ["bitstreams/uart-arty/design.bit", "bitstreams/x-board/design.bit"]),
    ],
)
def test_with_every_call_working_the_step_downloads_what_it_should(tmp_path, event, expected):
    p, work = _run_step(tmp_path, event)
    assert p.returncode == 0, p.stderr
    assert _downloaded(work) == expected


@pytest.mark.parametrize("call", ["runs", "ran", "build_workflows", "wf_runs", "list11", "zip"])
def test_a_call_that_fails_once_is_tried_again_and_the_step_goes_on(tmp_path, call):
    p, work = _run_step(tmp_path, "pull_request", {call: ["fail", "ok"]})
    assert p.returncode == 0, p.stderr
    assert _downloaded(work) == ["bitstreams/uart-arty/design.bit", "bitstreams/x-board/design.bit"]
    assert "attempt 1 of 4 of " + NAMED[call] + " failed (exit 1)" in p.stderr


@pytest.mark.parametrize("call", ["runs", "ran", "build_workflows", "wf_runs", "list11", "zip"])
def test_a_call_that_fails_every_time_stops_the_step_naming_the_call(tmp_path, call):
    p, work = _run_step(tmp_path, "pull_request", {call: ["fail"]})
    assert p.returncode != 0, f"the step went on past a failed {call} call"
    assert "::error title=gh api failed 4 times::" + NAMED[call] + " failed on all 4 attempts" in p.stderr
    assert "bitstreams/x-board/design.bit" not in _downloaded(work)


def test_a_failed_workflow_list_fails_the_step_rather_than_skipping_the_loop(tmp_path):
    # Before #546 the list was a `for` word list: `for wf in $(gh api ...)` under bash -e ignores the failure, the loop
    # does not run, no artifact is taken from main and the step succeeds. Now it must fail, on that call. The failure
    # here prints nothing on stdout, so an old-style loop would get an empty list and skip, not trip over the output.
    p, work = _run_step(tmp_path, "pull_request", {"build_workflows": ["fail-empty"]})
    assert p.returncode != 0, "the step skipped the loop and succeeded"
    assert "::error title=gh api failed 4 times::" + NAMED["build_workflows"] in p.stderr
    assert "actions/workflows/2/runs" not in (tmp_path / "gh.log").read_text()
    assert "bitstreams/x-board/design.bit" not in _downloaded(work)


def test_no_bare_gh_call_is_left_in_the_workflow():
    text = WORKFLOW.read_text()
    bare = [
        line.strip()
        for line in text.splitlines()
        if re.search(r"(^|[^-_./A-Za-z])gh (api|run|release)\b", line) and not line.strip().startswith("#")
    ]
    assert bare == []
