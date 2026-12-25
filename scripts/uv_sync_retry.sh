#!/usr/bin/env bash
# Run `uv sync` with this script's arguments, and once more only if the first run failed because a git fetch
# stalled (issue #465).
#
# uv fetches its git dependencies with the git command line (`git fetch`, crates/uv-git/src/git.rs in uv), which
# inherits this environment, and uv itself never retries a fetch. Twice on 25 Dec 2026 one fetch from GitHub
# (pythondata-software-picolibc both times) made no progress, and the build job waited out its 15-minute step
# limit, which failed that night's publish. git has no limit of its own on a fetch that makes no progress:
# GIT_HTTP_LOW_SPEED_LIMIT and GIT_HTTP_LOW_SPEED_TIME (git-config http.lowSpeedLimit and http.lowSpeedTime)
# make git give up a transfer that has moved less than 1000 bytes/s for 60 s. curl then reports error 28,
# "Operation too slow" (or "Operation timed out", the same error), and only that is retried. This covers the
# submodule fetches too: uv runs `git submodule update` with the same environment, and git itself tries a failed
# submodule clone once more, so a stalled submodule costs about 2 minutes per attempt. Anything else that fails,
# or a second stall, fails the step as before, with both logs kept and uv's own exit status.
set -euo pipefail

export GIT_HTTP_LOW_SPEED_LIMIT="${GIT_HTTP_LOW_SPEED_LIMIT:-1000}"
export GIT_HTTP_LOW_SPEED_TIME="${GIT_HTTP_LOW_SPEED_TIME:-60}"

log="$(mktemp)"
trap 'rm -f "$log"' EXIT

status=0
uv sync "$@" 2>&1 | tee "$log" || {
  codes=("${PIPESTATUS[@]}")
  status="${codes[0]}"
  if [ "$status" -eq 0 ]; then
    echo "uv_sync_retry.sh: uv sync succeeded, but writing its log failed (tee exit status ${codes[1]})" >&2
    exit "${codes[1]}"
  fi
}
if [ "$status" -eq 0 ]; then
  exit 0
fi

# uv 0.12 wrapped its error report at 80 columns, so the words after "Operation" could be on the next line, after
# spaces or the "│" of uv's margin; uv 0.14, which CI ran on 26 Dec 2026, prints them on one line. grep -z reads the
# log as one record, in which a newline is a space like any other: harmless with today's uv, needed for one that wraps.
gap='([[:space:]]|│)+'
if ! grep -q -z -E "\bOperation${gap}too${gap}slow\b|\bOperation${gap}timed${gap}out\b" "$log"; then
  echo "uv_sync_retry.sh: uv sync failed (exit status $status), and not on a stalled git fetch: not retrying (issue #465)" >&2
  exit "$status"
fi

echo "::warning title=uv sync retried (issue #465)::the first uv sync failed on a stalled git fetch (its log is above); running it once more"
uv sync "$@"
