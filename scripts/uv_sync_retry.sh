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
# "Operation too slow" (or "Operation timed out", the same error), and that is retried. This covers the
# submodule fetches too: uv runs `git submodule update` with the same environment, and git itself tries a failed
# submodule clone once more, so a stalled submodule costs about 2 minutes per attempt.
#
# That limit is not enough. On 28 Dec 2026 the same picolibc fetch stalled three more times, in four jobs, with it
# in place: uv logged "Updating https://github.com/litex-hub/pythondata-software-picolibc.git" and then printed
# nothing, and did not exit, for the rest of the 15 minutes, so the retry never had its turn. Wherever uv or git
# waited then, it was not in a transfer that the low-speed limit governs, and the job logs do not say where. So
# each attempt also has a wall-clock limit, UV_SYNC_ATTEMPT_SECONDS (default 300: a sync that works takes about
# 20 s in CI). An attempt that reaches it is ended (its whole process group: uv and every git it started), after
# the processes still running and their state are printed, so that the next case names where it waited. It
# then counts as a stall and is retried. Two attempts, and the up to 15 s each is given to end (10 s after TERM,
# 5 after KILL), fit in the build workflows' 15-minute step. Anything else that fails, or a second stall, fails
# the step as before, with both logs kept and uv's own exit status (124 for an attempt ended at the limit).
#
# uv runs with stdin from /dev/null and GIT_TERMINAL_PROMPT=0: the attempt's process group is not the terminal's,
# so a read from the terminal (git asking for a user name) would stop the whole attempt without a word. git then
# fails instead, and says why.
set -euo pipefail
me=uv_sync_retry.sh # the name its messages begin with

export GIT_HTTP_LOW_SPEED_LIMIT="${GIT_HTTP_LOW_SPEED_LIMIT:-1000}"
export GIT_HTTP_LOW_SPEED_TIME="${GIT_HTTP_LOW_SPEED_TIME:-60}"
export GIT_TERMINAL_PROMPT="${GIT_TERMINAL_PROMPT:-0}"
limit="${UV_SYNC_ATTEMPT_SECONDS:-300}"
case "$limit" in
  '' | *[!0-9]* | 0)
    echo "$me: UV_SYNC_ATTEMPT_SECONDS must be a whole number of seconds above 0, not '$limit'" >&2
    exit 2
    ;;
esac

log="$(mktemp)"
trap 'rm -f "$log" "$log.tee"' EXIT
# The attempt's process group, while one runs. It is not the terminal's or the step's group, so a Ctrl-C or a
# cancelled step reaches only this script: pass it on, or uv would go on running without it.
group=""
trap 'if [ -n "$group" ]; then kill -TERM -- "-$group" || true; fi; exit 130' INT
trap 'if [ -n "$group" ]; then kill -TERM -- "-$group" || true; fi; exit 143' TERM

# Whether process $1 is still running (a process that has exited but not been waited for is not). Linux: /proc.
running() {
  local s
  s="$(cat "/proc/$1/status" 2>&1)" || return 1 # gone between two reads: not running
  ! grep -q '^State:[[:space:]]*Z' <<< "$s"
}

# The pids of process group $1 that are still running (not zombies), one per line: read from /proc alone, so that
# it needs no ps or pgrep (the PCIe build runs this in a container image that is not ours).
group_pids() {
  local stat p rest
  local -a fields
  for stat in /proc/[0-9]*/stat; do
    p="${stat#/proc/}"
    p="${p%/stat}"
    rest="$(cat "$stat" 2>&1)" || continue
    rest="${rest##*) }" # after the command name, which may hold spaces: state ppid pgrp ...
    read -r -a fields <<< "$rest"
    if [ "${fields[2]:-}" = "$1" ] && [ "${fields[0]}" != Z ]; then
      echo "$p"
    fi
  done
  return 0
}

# Each process of group $1, with its state, what the kernel says it waits in, its command line and its sockets
# and pipes.
show_group() {
  local p rest
  local -a fields
  for p in $(group_pids "$1"); do
    rest="$(cat "/proc/$p/stat" 2>&1)" || continue
    rest="${rest##*) }"
    read -r -a fields <<< "$rest"
    echo "$me: pid $p ppid ${fields[1]} state ${fields[0]} waits in $(cat "/proc/$p/wchan" 2>&1):" \
      "$(tr '\0\n' '  ' < "/proc/$p/cmdline" 2>&1 | cut -c1-300)"
    ls -l "/proc/$p/fd" 2>&1 | grep -E 'socket|pipe' | sed "s/^/$me:   /" || true
  done
}

# Ends process group $1, whose leader is our job $1: TERM to the whole group, up to 10 s for every process of it
# to exit, then KILL to whatever is left. A process can outlive its leader (a git that is slow to stop), so this
# waits on the group, not on the leader alone.
end_group() {
  local left start
  kill -TERM -- "-$1" || true
  start=$SECONDS
  while [ -n "$(group_pids "$1")" ] && ((SECONDS - start < 10)); do
    sleep 1
  done
  left="$(group_pids "$1")"
  if [ -n "$left" ]; then
    echo "$me: still running 10 s after TERM, killing:" $left >&2
    kill -KILL -- "-$1" || true
    start=$SECONDS
    while [ -n "$(group_pids "$1")" ] && ((SECONDS - start < 5)); do
      sleep 1
    done
    left="$(group_pids "$1")"
    if [ -n "$left" ]; then
      echo "$me: still running 5 s after KILL (waiting in the kernel):" $left >&2
    fi
  fi
}

# One attempt: `uv sync` in a process group of its own, its output both shown and kept in $log. Sets $status to
# uv's exit status, or, with $ended set to 1, to 124 if the attempt reached the limit and was ended. If uv
# succeeded but writing its log failed, says so and exits with tee's status, as before.
attempt() {
  : > "$log"
  rm -f "$log.tee"
  set +e
  # Job control (monitor mode), so that the job gets a process group of its own, as setsid would, without needing
  # setsid.
  set -o monitor
  bash -c 'uv sync "$@" 2>&1 | tee "$0"; c=("${PIPESTATUS[@]}")
    if [ "${c[0]}" -eq 0 ] && [ "${c[1]}" -ne 0 ]; then echo "${c[1]}" > "$0.tee"; fi
    exit "${c[0]}"' "$log" "$@" < /dev/null &
  local pid=$! start=$SECONDS
  group="$pid"
  ended=0
  set +o monitor
  while running "$pid"; do
    if ((SECONDS - start >= limit)); then
      echo "$me: uv sync has run for ${limit} s, ending it (issue #465); set UV_SYNC_ATTEMPT_SECONDS to allow" \
        "more." >&2
      echo "$me: the processes still running, and what each waits on:" >&2
      show_group "$pid" >&2
      end_group "$pid"
      wait "$pid"
      set -e
      group=""
      ended=1
      status=124
      return
    fi
    sleep 1
  done
  wait "$pid"
  status=$?
  set -e
  group=""
  if [ -e "$log.tee" ]; then
    local tee_status
    tee_status="$(cat "$log.tee")"
    rm -f "$log.tee"
    echo "$me: uv sync succeeded, but writing its log failed (tee exit status $tee_status)" >&2
    exit "$tee_status"
  fi
}

stalled() {
  [ "$ended" -eq 1 ] && return 0
  # uv 0.12 wrapped its error report at 80 columns, so the words after "Operation" could be on the next line, after
  # spaces or the "│" of uv's margin; uv 0.14, which CI ran on 26 Dec 2026, prints them on one line. grep -z reads
  # the log as one record, in which a newline is a space like any other: harmless with today's uv, needed for one
  # that wraps.
  local gap='([[:space:]]|│)+'
  grep -q -z -E "\bOperation${gap}too${gap}slow\b|\bOperation${gap}timed${gap}out\b" "$log"
}

attempt "$@"
if [ "$status" -eq 0 ]; then
  exit 0
fi
if ! stalled; then
  echo "$me: uv sync failed (exit status $status), and not on a stalled git fetch: not retrying (issue #465)" >&2
  exit "$status"
fi

echo "::warning title=uv sync retried (issue #465)::the first uv sync failed on a stalled git fetch (its log is above); running it once more"
attempt "$@"
if [ "$ended" -eq 1 ]; then
  echo "$me: the second uv sync also reached the ${limit} s limit: giving up (issue #465)" >&2
fi
exit "$status"
