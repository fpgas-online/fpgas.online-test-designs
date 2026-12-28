#!/usr/bin/env bash
# One `gh api` call, tried again when it fails, then failing loudly (issue #546).
#
# Usage: [GH_API_WHAT="what the call fetches"] gh_api_retry.sh ENDPOINT [gh api options...] > OUTPUT
#
# On main c674a14 one HTTP 503 from GitHub's API, on the sixth of six artifact downloads, stopped the publish:
# Collect Bitstreams called `gh api` once per artifact under `bash -e`. This runs the call up to
# $GH_API_ATTEMPTS times (default 4), $GH_API_PAUSE seconds apart (default 15). Each attempt's output goes to a
# file of its own, and only a successful attempt's output is written to stdout, so a half-written download is
# never passed on. After the last failed attempt it prints a ::error line naming the endpoint, $GH_API_WHAT if set
# (the artifact and its run), the attempts and gh's last message, and exits with gh's last status. A caller that has
# its own fallback (a polling loop that asks again) sets GH_API_LEVEL=warning, so a failed poll is not shown as an
# error on a job that goes on to succeed.
#
# Every failure is tried again, not only a 5xx: gh's exit status does not say which HTTP status it got (`gh help
# exit-codes`), and a call that fails for good (a 404, a bad token) fails the same way on every attempt, so it
# still fails, only later. tests/test_gh_api_retry.py runs this with a fake `gh`.
set -u

me=gh_api_retry.sh # the name its messages begin with
if [ $# -lt 1 ]; then
  echo "$me: usage: $me ENDPOINT [gh api options...]" >&2
  exit 2
fi
attempts=${GH_API_ATTEMPTS:-4}
pause=${GH_API_PAUSE:-15}
# Plain decimal only: bash reads a leading 0 as octal, so "08" would make the loop below run no attempt at all.
case "$attempts" in '' | *[!0-9]* | 0*) echo "$me: GH_API_ATTEMPTS must be a whole number above 0 with no leading 0, not '$attempts'" >&2; exit 2 ;; esac
case "$pause" in '' | *[!0-9]* | 0?*) echo "$me: GH_API_PAUSE must be a whole number of seconds with no leading 0, not '$pause'" >&2; exit 2 ;; esac
what=${GH_API_WHAT:+ ($GH_API_WHAT)}
level=${GH_API_LEVEL:-error}
case "$level" in error | warning) ;; *) echo "$me: GH_API_LEVEL must be error or warning, not '$level'" >&2; exit 2 ;; esac

work=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/gh_api_retry.XXXXXX") || {
  echo "$me: cannot make a working directory under ${RUNNER_TEMP:-${TMPDIR:-/tmp}}" >&2
  exit 2
}
trap 'rm -rf "$work"' EXIT

rc=1
last=
for ((n = 1; n <= attempts; n++)); do
  rc=0
  gh api "$@" > "$work/out" 2> "$work/err" || rc=$?
  if [ "$rc" -eq 0 ]; then
    cat "$work/err" >&2
    cat "$work/out" || exit $? # a failed write of the good output is a failure too
    exit 0
  fi
  last=$(grep -v '^[[:space:]]*$' "$work/err" | tail -n 1)
  if [ "$n" -lt "$attempts" ]; then
    echo "$me: attempt $n of $attempts of 'gh api $1'$what failed (exit $rc): ${last:-no message}; trying again in ${pause} s" >&2
    sleep "$pause"
  fi
done
cat "$work/err" >&2
echo "::$level title=gh api failed $attempts times::'gh api $1'$what failed on all $attempts attempts, ${pause} s apart; the last exit status was $rc and gh's last message: ${last:-none}" >&2
exit "$rc"
