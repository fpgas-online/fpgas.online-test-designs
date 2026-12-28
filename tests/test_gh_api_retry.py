"""scripts/gh_api_retry.sh: a failed `gh api` call is tried again, then fails loudly (issue #546)."""

import os
import pathlib
import re
import subprocess

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "gh_api_retry.sh"
WORKFLOW = REPO / ".github" / "workflows" / "collect-bitstreams.yml"
# The message gh printed for the HTTP 503 that stopped the publish of c674a14 (run 52377382440, 28 Dec 2026).
GH_503 = (
    "gh: No server is currently available to service your request. Sorry about that. Please try resubmitting "
    "your request and contact us if the problem persists. (HTTP 503)"
)

# A fake `gh`: each call logs its arguments and takes the next outcome from $FAKE_GH_OUTCOMES (one per line).
FAKE_GH = """#!/usr/bin/env bash
n=$(( $(wc -l < "$FAKE_GH_CALLS") + 1 ))
printf '%s\\n' "$*" >> "$FAKE_GH_CALLS"
outcome=$(sed -n "${n}p" "$FAKE_GH_OUTCOMES")
case "$outcome" in
  ok) printf 'GOOD-%s' "$n"; exit 0 ;;
  ok-warn) echo "a warning on stderr" >&2; printf 'GOOD-%s' "$n"; exit 0 ;;
  503) printf 'HALF-WRITTEN'; echo "$FAKE_GH_503" >&2; exit 1 ;;
  404) echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;;
  silent) exit 4 ;;
  *) echo "fake gh: no outcome for call $n" >&2; exit 99 ;;
esac
"""


def _run(tmp_path, outcomes, *args, env=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    calls = tmp_path / "calls"
    calls.write_text("")
    (tmp_path / "outcomes").write_text("\n".join(outcomes) + "\n")
    run_env = dict(os.environ)
    run_env.update(
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_GH_CALLS=str(calls),
        FAKE_GH_OUTCOMES=str(tmp_path / "outcomes"),
        FAKE_GH_503=GH_503,
        RUNNER_TEMP=str(tmp_path),
        GH_API_PAUSE="0",
    )
    run_env.update(env or {})
    for key in [k for k, v in run_env.items() if v is None]:
        del run_env[key]
    p = subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=run_env, timeout=60, check=False
    )
    return p, calls.read_text().splitlines()


def test_a_call_that_fails_once_is_tried_again_and_its_good_output_is_all_that_is_written(tmp_path):
    p, calls = _run(tmp_path, ["503", "ok"], "repos/o/r/actions/artifacts/7/zip")
    assert p.returncode == 0, p.stderr
    assert p.stdout == "GOOD-2"  # the first attempt's half-written output is not passed on
    assert calls == ["api repos/o/r/actions/artifacts/7/zip"] * 2
    assert "attempt 1 of 4 of 'gh api repos/o/r/actions/artifacts/7/zip' failed (exit 1)" in p.stderr
    assert "(HTTP 503); trying again in 0 s" in p.stderr
    assert "::error" not in p.stderr


def test_a_call_that_fails_every_time_fails_loudly_after_the_last_attempt(tmp_path):
    p, calls = _run(tmp_path, ["503"] * 4, "repos/o/r/actions/artifacts/7/zip")
    assert p.returncode == 1
    assert p.stdout == ""  # nothing half-written reaches the caller's file
    assert len(calls) == 4
    errors = [line for line in p.stderr.splitlines() if line.startswith("::error")]
    assert errors == [
        "::error title=gh api failed 4 times::'gh api repos/o/r/actions/artifacts/7/zip' failed on all 4 "
        f"attempts, 0 s apart; the last exit status was 1 and gh's last message: {GH_503}"
    ]


def test_the_number_of_attempts_is_bounded_by_its_setting(tmp_path):
    p, calls = _run(tmp_path, ["503"] * 5, "x", env={"GH_API_ATTEMPTS": "2"})
    assert p.returncode == 1
    assert len(calls) == 2
    assert "failed on all 2 attempts" in p.stderr


def test_a_failure_that_lasts_still_fails_with_ghs_own_status(tmp_path):
    p, calls = _run(tmp_path, ["silent"] * 4, "x")
    assert p.returncode == 4
    assert len(calls) == 4
    assert "the last exit status was 4 and gh's last message: none" in p.stderr


def test_a_404_is_tried_again_too_since_gh_gives_no_http_status_to_tell_them_apart(tmp_path):
    p, calls = _run(tmp_path, ["404", "404", "404", "404"], "x")
    assert p.returncode == 1
    assert len(calls) == 4
    assert "gh's last message: gh: Not Found (HTTP 404)" in p.stderr


def test_options_reach_gh_unchanged_and_a_good_calls_stderr_is_kept(tmp_path):
    jq = '.artifacts[] | "\\(.id) \\(.name)"'
    p, calls = _run(tmp_path, ["ok-warn"], "repos/o/r/actions/runs/5/artifacts", "--jq", jq)
    assert p.returncode == 0
    assert p.stdout == "GOOD-1"
    assert calls == [f"api repos/o/r/actions/runs/5/artifacts --jq {jq}"]
    assert "a warning on stderr" in p.stderr


def test_bad_settings_and_a_missing_endpoint_stop_before_any_call(tmp_path):
    for env, args in (
        ({"GH_API_ATTEMPTS": "0"}, ["x"]),
        ({"GH_API_ATTEMPTS": "two"}, ["x"]),
        ({"GH_API_PAUSE": "-1"}, ["x"]),
        # A leading 0 is octal to bash: "08" would make the loop run no attempt and succeed with no output.
        ({"GH_API_ATTEMPTS": "08"}, ["x"]),
        ({"GH_API_ATTEMPTS": "010"}, ["x"]),
        ({"GH_API_PAUSE": "015"}, ["x"]),
        ({}, []),
    ):
        p, calls = _run(tmp_path, ["ok"], *args, env=env)
        assert p.returncode == 2, (env, args, p.stderr)
        assert calls == [], (env, args)


def test_no_working_files_are_left_behind(tmp_path):
    _run(tmp_path, ["503", "ok"], "x")
    assert not list(tmp_path.glob("gh_api_retry.*"))


def test_a_caller_with_its_own_fallback_gets_a_warning_not_an_error(tmp_path):
    p, calls = _run(tmp_path, ["503"], "x", env={"GH_API_ATTEMPTS": "1", "GH_API_LEVEL": "warning"})
    assert p.returncode == 1
    assert len(calls) == 1
    assert "::warning title=gh api failed 1 times::'gh api x' failed on all 1 attempts" in p.stderr
    assert "::error" not in p.stderr
    p, calls = _run(tmp_path, ["ok"], "x", env={"GH_API_LEVEL": "notice"})
    assert p.returncode == 2
    assert calls == []


def test_the_wait_steps_poll_once_per_round_with_a_warning_and_keep_their_fallback():
    # Their loops are the retry: one attempt per poll keeps the hour of polls an hour, a failed poll is a warning
    # since the loop asks again, and the `|| echo` fallback still gives the loop its "unknown" value.
    import re

    text = WORKFLOW.read_text()
    polls = [m.start() for m in re.finditer(r'="\$\(GH_API_ATTEMPTS=1 GH_API_LEVEL=warning GH_API_WHAT=', text)]
    assert len(polls) == 3
    for start in polls:
        # Each poll is two lines: the call, then its --jq, which ends with the fallback.
        line_end = text.index("\n", text.index("\n", start) + 1)
        call = text[start:line_end].split("  #")[0].rstrip()
        assert call.endswith(')"'), call[-80:]
        call = call[:-2]
        assert "scripts/gh_api_retry.sh" in call
        assert re.search(r"\|\| echo (0|1|\"\?\")$", call), call[-80:]


def test_a_working_directory_that_cannot_be_made_stops_before_any_call(tmp_path):
    p, calls = _run(tmp_path, ["ok"], "x", env={"RUNNER_TEMP": str(tmp_path / "missing")})
    assert p.returncode == 2
    assert calls == []
    assert "cannot make a working directory" in p.stderr


def test_a_good_call_whose_output_cannot_be_written_fails(tmp_path):
    bin_dir = tmp_path / "bin"
    _run(tmp_path, ["ok"], "x")  # writes the fake gh into bin/
    (tmp_path / "calls").write_text("")
    env = dict(
        os.environ,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_GH_CALLS=str(tmp_path / "calls"),
        FAKE_GH_OUTCOMES=str(tmp_path / "outcomes"),
        RUNNER_TEMP=str(tmp_path),
        GH_API_PAUSE="0",
    )
    with open("/dev/full", "w") as full:
        p = subprocess.run(
            ["bash", str(SCRIPT), "x"], stdout=full, stderr=subprocess.PIPE, text=True, env=env, timeout=60, check=False
        )
    assert p.returncode != 0, p.stderr


def test_the_error_names_what_the_call_fetches_when_told(tmp_path):
    p, _ = _run(
        tmp_path, ["503"] * 4, "repos/o/r/actions/artifacts/7/zip", env={"GH_API_WHAT": "uart-arty from run 52"}
    )
    assert "'gh api repos/o/r/actions/artifacts/7/zip' (uart-arty from run 52) failed on all 4 attempts" in p.stderr
    assert "attempt 1 of 4 of 'gh api repos/o/r/actions/artifacts/7/zip' (uart-arty from run 52) failed" in p.stderr


def _collect_steps():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["collect"]["steps"]


def test_every_artifact_call_in_the_download_step_goes_through_the_script():
    steps = _collect_steps()
    run = next(s["run"] for s in steps if s.get("name") == "Download artifacts from all build workflows")
    body = run[run.index("download_run() {") :]  # the block scalar is dedented: the function ends at a "}" line
    body = body[: body.index("\n}\n") + 2]
    assert (
        'GH_API_WHAT="the artifact list of run $1" bash "$GITHUB_WORKSPACE/scripts/gh_api_retry.sh" '
        '"repos/${{ github.repository }}/actions/runs/$1/artifacts"' in body
    )
    assert (
        'GH_API_WHAT="${artifact_name} from run $1" bash "$GITHUB_WORKSPACE/scripts/gh_api_retry.sh" '
        '"repos/${{ github.repository }}/actions/artifacts/${artifact_id}/zip"' in body
    )
    assert not re.search(r"(?<![\w/.-])gh api\b", body), "a bare `gh api` call is left in download_run"


def test_the_collect_job_checks_out_the_script_before_it_downloads():
    steps = _collect_steps()
    names = [s.get("name") or s.get("uses") for s in steps]
    checkout = next(i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/checkout@"))
    download = names.index("Download artifacts from all build workflows")
    assert checkout < download
    with_ = steps[checkout]["with"]
    assert "scripts/gh_api_retry.sh" in with_["sparse-checkout"].split()
    assert with_["persist-credentials"] is False
