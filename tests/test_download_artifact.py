"""Every artifact download in CI is .github/actions/download-artifact, which tries once more after a failure (#553).

- No workflow or action of the repository runs actions/download-artifact except that action, so a new download
  step cannot be added without the second attempt.
- Every download step runs the action after actions/checkout (a local action is read from the checkout), with
  exactly one of name and pattern, and a path.
- The action's second attempt runs only after the first failed, into a new, empty directory, and the first
  attempt's directory is removed before it; a second failure fails the step and names the artifact.
- Its shell steps are run here: the check of name and pattern, the clearing, and the copy into place.
"""

import os
import pathlib
import subprocess

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
GITHUB = REPO / ".github"
ACTION = "./.github/actions/download-artifact"
ACTION_FILE = GITHUB / "actions" / "download-artifact" / "action.yml"
INPUTS = {"name", "pattern", "merge-multiple", "path"}


def _load(path):
    return yaml.safe_load(path.read_text())


def _workflows():
    return {p.name: _load(p) for p in sorted((GITHUB / "workflows").glob("*.yml"))}


def _steps():
    return {s.get("id") or s["name"]: s for s in _load(ACTION_FILE)["runs"]["steps"]}


def test_no_workflow_or_action_downloads_an_artifact_outside_the_action():
    """Read as text, so a step written in any form is found, in every workflow and every action of the repository."""
    found = {}
    for path in sorted(GITHUB.rglob("*.y*ml")):
        n = path.read_text().count("actions/download-artifact@")
        if n:
            found[str(path.relative_to(REPO))] = n
    assert found == {".github/actions/download-artifact/action.yml": 2}


def test_every_download_step_is_the_action_after_checkout():
    offenders, found = [], 0
    for name, workflow in _workflows().items():
        for job_id, job in workflow["jobs"].items():
            checked_out = False
            for step in job.get("steps", []):
                uses = str(step.get("uses", ""))
                if uses.startswith("actions/checkout"):
                    checked_out = True
                if uses != ACTION:
                    continue
                found += 1
                given = step.get("with", {})
                if (
                    not checked_out
                    or not set(given) <= INPUTS
                    or ("name" in given) == ("pattern" in given)
                    or "path" not in given
                    or set(step) - {"uses", "with", "name", "timeout-minutes"}
                ):
                    offenders.append(f"{name} {job_id}: {step} (after checkout: {checked_out})")
    assert offenders == []
    assert found >= 14  # 14 on 30 Dec 2026: 12 in acorn-litepcie.yml, 2 in collect-bitstreams.yml


def test_the_second_attempt_runs_only_after_a_failure_into_an_empty_directory():
    steps = _steps()
    assert list(steps) == [
        "dir",
        "first",
        "Clear the first attempt",
        "second",
        "Name the artifact that failed",
        "Put the files in place",
    ]
    first, second = steps["first"], steps["second"]
    assert first["continue-on-error"] is True and "if" not in first
    assert second["if"] == "steps.first.outcome == 'failure'" and "continue-on-error" not in second
    assert first["uses"] == second["uses"] == "actions/download-artifact@v4"
    forwarded = {k: f"${{{{ inputs.{k} }}}}" for k in ("name", "pattern", "merge-multiple")}
    assert first["with"] == {**forwarded, "path": "${{ steps.dir.outputs.dir }}/1"}
    assert second["with"] == {**forwarded, "path": "${{ steps.dir.outputs.dir }}/2"}
    clear = steps["Clear the first attempt"]
    assert clear["if"] == "steps.first.outcome == 'failure'"
    assert 'rm -rf -- "$DIR/1"' in clear["run"] and "::warning" in clear["run"]
    named = steps["Name the artifact that failed"]
    assert named["if"] == "failure() && steps.second.outcome == 'failure'" and "::error" in named["run"]
    place = steps["Put the files in place"]
    assert "if" not in place  # after a failed second attempt it does not run: the step has already failed
    assert place["env"]["ATTEMPT"] == "${{ steps.first.outcome == 'success' && '1' || '2' }}"


def _run(step, env, tmp_path):
    """Run one of the action's shell steps with bash, as a composite step runs it."""
    script = tmp_path / "step.sh"
    script.write_text(step["run"])
    out = tmp_path / "github_output"
    out.touch()
    full = {
        "PATH": os.environ["PATH"],
        "RUNNER_TEMP": str(tmp_path / "runner_temp"),
        "GITHUB_OUTPUT": str(out),
        "GITHUB_WORKSPACE": str(tmp_path / "workspace"),
        **env,
    }
    (tmp_path / "runner_temp").mkdir(exist_ok=True)
    (tmp_path / "workspace").mkdir(exist_ok=True)
    return subprocess.run(["bash", "-e", str(script)], env=full, capture_output=True, text=True), out


@pytest.mark.parametrize("name, pattern", [("", ""), ("a", "b*"), (" ", ""), ("", " \t"), (" ", " ")])
def test_a_download_with_both_or_neither_of_name_and_pattern_stops(name, pattern, tmp_path):
    result, out = _run(_steps()["dir"], {"NAME": name, "PATTERN": pattern, "DEST": "dist"}, tmp_path)
    assert result.returncode != 0
    assert "give exactly one of name and pattern" in result.stdout
    assert out.read_text() == "" and not list((tmp_path / "runner_temp").iterdir())


def test_each_step_gets_a_new_empty_directory(tmp_path):
    dirs = []
    for _ in range(2):
        result, out = _run(_steps()["dir"], {"NAME": "a", "PATTERN": "", "DEST": "dist"}, tmp_path)
        assert result.returncode == 0, result.stderr
        dirs.append(pathlib.Path(out.read_text().strip().splitlines()[-1].removeprefix("dir=")))
    assert dirs[0] != dirs[1]
    assert all(d.parent == tmp_path / "runner_temp" and d.is_dir() and not list(d.iterdir()) for d in dirs)


def test_clearing_removes_the_half_written_first_attempt(tmp_path):
    d = tmp_path / "runner_temp" / "download-artifact.x"
    (d / "1" / "sub").mkdir(parents=True)
    (d / "1" / "sub" / "half.deb").write_bytes(b"half")
    result, _ = _run(_steps()["Clear the first attempt"], {"DIR": str(d), "WHAT": "the artifact a"}, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "::warning title=download-artifact::downloading the artifact a failed once" in result.stdout
    assert not (d / "1").exists() and d.is_dir()


@pytest.mark.parametrize("attempt", ["1", "2"])
@pytest.mark.parametrize("dest", ["dist/built", "ABSOLUTE"])
def test_the_files_of_the_attempt_that_succeeded_go_into_path_beside_what_is_there(attempt, dest, tmp_path):
    d = tmp_path / "runner_temp" / "download-artifact.x"
    other = "2" if attempt == "1" else "1"
    for n, content in ((attempt, b"good"), (other, b"bad")):
        (d / n / "sub").mkdir(parents=True)
        (d / n / "sub" / "x.deb").write_bytes(content)
    target = tmp_path / "elsewhere" if dest == "ABSOLUTE" else tmp_path / "workspace" / dest
    target.mkdir(parents=True)
    (target / "earlier.deb").write_bytes(b"an earlier step's file")
    env = {"DIR": str(d), "ATTEMPT": attempt, "DEST": str(target) if dest == "ABSOLUTE" else dest}
    result, _ = _run(_steps()["Put the files in place"], env, tmp_path)
    assert result.returncode == 0, result.stderr
    assert (target / "sub" / "x.deb").read_bytes() == b"good"
    assert (target / "earlier.deb").read_bytes() == b"an earlier step's file"
    assert not d.exists()


def test_a_pattern_that_matched_nothing_puts_nothing_in_place_and_does_not_fail(tmp_path):
    d = tmp_path / "runner_temp" / "download-artifact.x"
    d.mkdir(parents=True)
    result, _ = _run(_steps()["Put the files in place"], {"DIR": str(d), "ATTEMPT": "1", "DEST": "dist"}, tmp_path)
    assert result.returncode == 0, result.stderr
    assert list((tmp_path / "workspace" / "dist").iterdir()) == [] and not d.exists()


@pytest.mark.parametrize("dest", ["~/dist", "~", "", "  "])
def test_a_path_the_action_would_read_differently_stops(dest, tmp_path):
    """The action expands a leading ~ and this action does not; an empty path would be the workspace itself."""
    result, out = _run(_steps()["dir"], {"NAME": "a", "PATTERN": "", "DEST": dest}, tmp_path)
    assert result.returncode != 0
    assert "must be relative to the workspace or absolute" in result.stdout
    assert out.read_text() == "" and not list((tmp_path / "runner_temp").iterdir())


@pytest.mark.parametrize("what", ["the artifact built-all", "the artifacts built-*"])
def test_a_second_failure_is_named(what, tmp_path):
    result, _ = _run(_steps()["Name the artifact that failed"], {"WHAT": what}, tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"::error title=download-artifact::downloading {what} failed twice" in result.stdout
