"""scripts/uv_sync_retry.sh: a stalled git fetch fails fast and is retried once; nothing else is (issue #465)."""

import os
import pathlib
import re
import shutil
import socket
import subprocess
import threading
import time

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "uv_sync_retry.sh"
WORKFLOWS = REPO / ".github" / "workflows"
# uv's own reports of a stalled git fetch, captured on 26 Dec 2026 against scripts/stalling_git_server.py (stall
# once, GIT_HTTP_LOW_SPEED_TIME=5, UV_CACHE_DIR=cache): uv-0.12.10-*.txt printed by uv 0.12.10, which wraps its
# report at 80 columns, so "Operation too slow" is split for the 34-character URL .../stallpkg.git (wrapped) and
# not for .../stallpkg-long.git (one-line); uv-0.14.0.txt printed by uv 0.14.0, the uv CI ran that day, which
# prints the git error on one line under "cause:".
REPORTS = REPO / "tests" / "data" / "uv_reports"

# A fake `uv`: each call takes the next outcome from $FAKE_UV_OUTCOMES (one per line) and logs its arguments and
# the low-speed settings it was given. "git" runs a real `git ls-remote` against $FAKE_UV_URL, as uv's own
# `git fetch` would, so the settings must reach a grandchild of the script.
FAKE_UV = """#!/usr/bin/env bash
n=$(( $(wc -l < "$FAKE_UV_CALLS") + 1 ))
echo "$* limit=$GIT_HTTP_LOW_SPEED_LIMIT time=$GIT_HTTP_LOW_SPEED_TIME" >> "$FAKE_UV_CALLS"
outcome=$(sed -n "${n}p" "$FAKE_UV_OUTCOMES")
case "$outcome" in
  report:*) cat "$FAKE_UV_REPORTS/${outcome#report:}" >&2; exit 1 ;;
  ok) echo "Resolved 36 packages"; exit 0 ;;
  stall) echo "error: Git operation failed"; echo "  stderr: fatal: unable to access 'https://github.com/x.git/': \
Operation too slow. Less than 1000 bytes/sec transferred the last 60 seconds" >&2; exit 2 ;;
  wrapped_box) printf '%s\n' "  ├─▶ fatal: unable to access 'https://github.com/m-labs/migen.git/': Operation" \
      "  │   timed out after 60000 milliseconds" >&2; exit 1 ;;
  eperm) printf '%s\n' "  ╰─▶ failed to create directory \\`/home/runner/.cache/uv/git-v0\\`: Operation" \
      "      not permitted (os error 1)" >&2; exit 2 ;;
  slowish) printf '%s\n' "  ╰─▶ Operation" "      too slowly completed: a build backend took 900 s" >&2; exit 2 ;;
  other) echo "error: Failed to build \\`litex\\`" >&2; exit 2 ;;
  connect) echo "fatal: unable to access 'https://github.com/x.git/': Failed to connect to github.com port 443 \
after 133000 ms: Connection timed out" >&2; exit 2 ;;
  git) git ls-remote "$FAKE_UV_URL" >&2; exit $? ;;
  exit124) echo "error: something else" >&2; exit 124 ;;
  hang) echo "   Updating https://github.com/litex-hub/pythondata-software-picolibc.git (HEAD)"
      sleep 1000 & echo $! >> "$FAKE_UV_CALLS.children"; wait ;;
  hang-stubborn) echo "   Updating https://github.com/litex-hub/pythondata-software-picolibc.git (HEAD)"
      (trap '' TERM; exec sleep 1000) & echo $! >> "$FAKE_UV_CALLS.children"; wait ;;
  prompt) echo "GIT_TERMINAL_PROMPT=${GIT_TERMINAL_PROMPT-unset}"; read -r line || echo "stdin is empty" ;;
  *) echo "fake uv: no outcome for call $n" >&2; exit 99 ;;
esac
"""


def _run(tmp_path, outcomes, env=None, url=""):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    uv = bin_dir / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    calls = tmp_path / "calls"
    calls.write_text("")
    (tmp_path / "outcomes").write_text("\n".join(outcomes) + "\n")
    full_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_HTTP_LOW_SPEED")}
    full_env.update(
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_UV_CALLS=str(calls),
        FAKE_UV_OUTCOMES=str(tmp_path / "outcomes"),
        FAKE_UV_URL=url,
        FAKE_UV_REPORTS=str(REPORTS),
        **{"GIT_TERMINAL_PROMPT": "0", **(env or {})},
    )
    full_env = {k: v for k, v in full_env.items() if v is not None}  # None in env: unset it
    started = time.monotonic()
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--extra", "build"], env=full_env, capture_output=True, text=True, timeout=120
    )
    return proc, calls.read_text().splitlines(), time.monotonic() - started


def test_a_good_sync_runs_once_with_the_low_speed_limit_set(tmp_path):
    proc, calls, _ = _run(tmp_path, ["ok"])
    assert proc.returncode == 0, proc.stderr
    assert calls == ["sync --extra build limit=1000 time=60"]
    assert "::warning" not in proc.stdout


def test_a_stalled_fetch_is_retried_once_and_the_first_log_is_kept(tmp_path):
    proc, calls, _ = _run(tmp_path, ["stall", "ok"])
    assert proc.returncode == 0, proc.stderr
    assert calls == ["sync --extra build limit=1000 time=60"] * 2
    assert "Operation too slow" in proc.stdout  # the first attempt's error stays in the log
    assert "::warning title=uv sync retried (issue #465)::" in proc.stdout


# wrapped_box is constructed, not captured: the same split under a cause that is not the last, where uv 0.12.10
# puts its "│" margin before the continuation.
@pytest.mark.parametrize(
    "outcome",
    ["report:uv-0.12.10-wrapped.txt", "report:uv-0.12.10-one-line.txt", "report:uv-0.14.0.txt", "wrapped_box"],
)
def test_uvs_own_report_of_a_stall_is_a_stall_however_it_is_wrapped(tmp_path, outcome):
    proc, calls, _ = _run(tmp_path, [outcome, "ok"])
    assert proc.returncode == 0, proc.stderr
    assert len(calls) == 2
    assert "uv sync retried (issue #465)" in proc.stdout


def test_a_second_stall_fails_the_step(tmp_path):
    proc, calls, _ = _run(tmp_path, ["stall", "stall"])
    assert proc.returncode != 0
    assert len(calls) == 2


# "eperm" and "slowish" contain "Operation" wrapped the same way, followed by other words: the match is curl's
# error 28 texts only ("Operation too slow", "Operation timed out"), whole words, not a prefix of them.
@pytest.mark.parametrize("outcomes", [["other"], ["other", "ok"], ["eperm", "ok"], ["slowish", "ok"]])
def test_any_other_failure_is_not_retried_and_keeps_uvs_exit_status(tmp_path, outcomes):
    proc, calls, _ = _run(tmp_path, outcomes)
    assert proc.returncode == 2  # the fake uv's own exit status, passed on
    assert len(calls) == 1
    assert "not on a stalled git fetch: not retrying" in proc.stderr


def test_a_connect_failure_is_not_taken_for_a_stall(tmp_path):
    """curl error 7 ("Failed to connect ... Connection timed out") is not a stalled transfer, and uv's own downloads
    can print "Connection timed out" too: neither is retried."""
    proc, calls, _ = _run(tmp_path, ["connect", "ok"])
    assert proc.returncode == 2
    assert len(calls) == 1


class _StallingServer:
    """Accepts each connection, reads the request, and then sends nothing: a fetch that makes no progress."""

    def __init__(self):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/litex-hub/pythondata-software-picolibc.git"
        self.held = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            conn.recv(65536)
            self.held.append(conn)

    def close(self):
        for conn in self.held:
            conn.close()
        self.sock.close()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command line")
def test_a_real_git_fetch_that_stalls_fails_fast_and_is_retried(tmp_path):
    """The real mechanism: git (as uv runs it) gives up a stalled transfer on its own, with the message matched."""
    server = _StallingServer()
    try:
        proc, calls, took = _run(tmp_path, ["git", "ok"], env={"GIT_HTTP_LOW_SPEED_TIME": "3"}, url=server.url)
    finally:
        server.close()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert calls == ["sync --extra build limit=1000 time=3", "sync --extra build limit=1000 time=3"]
    assert re.search(r"Operation too slow|Operation timed out|Connection timed out", proc.stdout)
    assert took < 30  # git gave up after about 3 s, not the step's 15 minutes


def test_every_workflow_installs_through_the_retry_except_the_driver_packages():
    """acorn-litepcie.yml is one of the driver's VERSION_INPUTS: changing it would move the driver version."""
    bare = {}
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        for n, line in enumerate(wf.read_text().splitlines(), 1):
            if re.search(r"(^|[\s:])uv sync\b", line) and "uv_sync_retry.sh" not in line:
                bare.setdefault(wf.name, []).append(n)
    assert set(bare) == {"acorn-litepcie.yml"}, bare


def _alive(pid):
    try:
        status = pathlib.Path(f"/proc/{pid}/status").read_text()
    except FileNotFoundError:
        return False
    return not re.search(r"^State:\s*Z", status, re.MULTILINE)


def test_an_attempt_that_hangs_silently_is_ended_at_the_limit_and_retried(tmp_path):
    """28 Dec 2026: uv logged "Updating ...picolibc.git" and then printed nothing and did not exit, three times,
    with the low-speed limit set. The attempt is ended at UV_SYNC_ATTEMPT_SECONDS, with what was running, and
    retried; nothing it started is left behind."""
    proc, calls, took = _run(tmp_path, ["hang", "ok"], env={"UV_SYNC_ATTEMPT_SECONDS": "2"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(calls) == 2
    assert "ending it (issue #465)" in proc.stderr
    assert "the processes still running" in proc.stderr
    assert "uv sync retried (issue #465)" in proc.stdout
    assert took < 30
    children = (tmp_path / "calls.children").read_text().split()
    assert children and not any(_alive(int(c)) for c in children)


def test_a_second_silent_hang_fails_the_step_with_124(tmp_path):
    proc, calls, _ = _run(tmp_path, ["hang", "hang", "ok"], env={"UV_SYNC_ATTEMPT_SECONDS": "2"})
    assert proc.returncode == 124
    assert len(calls) == 2
    assert "the second uv sync also reached the 2 s limit" in proc.stderr


@pytest.mark.parametrize("value", ["abc", "0", "-5", "1.5"])
def test_the_attempt_limit_must_be_whole_seconds_above_zero(tmp_path, value):
    proc, calls, _ = _run(tmp_path, ["ok"], env={"UV_SYNC_ATTEMPT_SECONDS": value})
    assert proc.returncode == 2
    assert calls == []
    assert "UV_SYNC_ATTEMPT_SECONDS" in proc.stderr


def test_every_install_step_has_time_for_both_attempts():
    """Two attempts at the step's limit, each with up to 15 s to end, must fit in the step's own timeout-minutes (or,
    if it sets none, its job's), or the step is cut off before the retry has its turn. Every step that runs the
    script is read, a block `run: |` too, with UV_SYNC_ATTEMPT_SECONDS from the step's or the job's env."""
    default = int(re.search(r"UV_SYNC_ATTEMPT_SECONDS:-([0-9]+)", SCRIPT.read_text()).group(1))
    checked = []
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(wf.read_text())["jobs"].items():
            for step in job.get("steps", []):
                run = step.get("run", "")
                # The PCIe build's container runs the script in its deps stage (build_in_container.sh).
                if "uv_sync_retry.sh" not in run and not re.search(r"build_in_container\.sh .* deps\b", run):
                    continue
                env = {**job.get("env", {}), **step.get("env", {})}
                limit = int(env.get("UV_SYNC_ATTEMPT_SECONDS", default))
                minutes = step.get("timeout-minutes", job.get("timeout-minutes"))
                where = f"{wf.name}: job {name}, step {step.get('name')!r}"
                assert minutes is not None, f"{where}: no timeout-minutes on the step or the job"
                assert minutes * 60 >= 2 * (limit + 15) + 60, f"{where}: {minutes} min for {limit} s attempts"
                checked.append(where)
    assert len(checked) > 40
    assert any(w.startswith("uv-sync-retry.yml") for w in checked)


def test_uv_exiting_124_by_itself_is_not_taken_for_an_ended_attempt(tmp_path):
    """124 is only the wrapper's word for an attempt it ended; uv's own 124 is an ordinary failure."""
    proc, calls, _ = _run(tmp_path, ["exit124", "ok"])
    assert proc.returncode == 124
    assert len(calls) == 1
    assert "not on a stalled git fetch" in proc.stderr


def test_a_terminated_wrapper_ends_the_attempt_it_runs(tmp_path):
    """The attempt runs in a process group of its own, so a Ctrl-C or a cancelled step reaches only the wrapper: it
    must end the attempt, not leave uv running."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(FAKE_UV)
    (bin_dir / "uv").chmod(0o755)
    (tmp_path / "calls").write_text("")
    (tmp_path / "outcomes").write_text("hang\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_HTTP_LOW_SPEED")}
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_UV_CALLS=str(tmp_path / "calls"),
        FAKE_UV_OUTCOMES=str(tmp_path / "outcomes"),
        FAKE_UV_REPORTS=str(REPORTS),
    )
    proc = subprocess.Popen(
        ["bash", str(SCRIPT), "--extra", "build"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    children = tmp_path / "calls.children"
    deadline = time.monotonic() + 20
    while not (children.exists() and children.read_text().strip()) and time.monotonic() < deadline:
        time.sleep(0.1)
    proc.terminate()
    proc.communicate(timeout=20)
    assert proc.returncode == 143
    time.sleep(1)
    assert not any(_alive(int(c)) for c in children.read_text().split())


def test_a_process_that_outlives_term_is_killed_before_the_retry(tmp_path):
    """TERM goes to the whole group; whatever is still running 10 s later (a git slow to stop) gets KILL, so that
    nothing of the first attempt holds uv's cache or a git lock during the retry."""
    proc, calls, _ = _run(tmp_path, ["hang-stubborn", "ok"], env={"UV_SYNC_ATTEMPT_SECONDS": "2"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "still running 10 s after TERM, killing:" in proc.stderr
    assert len(calls) == 2
    children = (tmp_path / "calls.children").read_text().split()
    assert children and not any(_alive(int(c)) for c in children)


def test_uv_gets_no_terminal_to_wait_on(tmp_path):
    """The attempt's process group is not the terminal's, so a read from the terminal would stop it silently: uv
    runs with stdin from /dev/null, and git is told not to prompt."""
    proc, calls, _ = _run(tmp_path, ["prompt"], env={"GIT_TERMINAL_PROMPT": None})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(calls) == 1
    assert "GIT_TERMINAL_PROMPT=0" in proc.stdout
    assert "stdin is empty" in proc.stdout
