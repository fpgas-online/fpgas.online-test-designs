#!/usr/bin/env bash
# One `gh api` call, tried again when it fails, then failing loudly (issue #546).
#
# Usage: gh_api_retry.sh ENDPOINT [gh api options...] > OUTPUT
#
# On main c674a14 one HTTP 503 from GitHub's API, on the sixth of six artifact downloads, stopped the publish:
# Collect Bitstreams called `gh api` once per artifact under `bash -e`. This runs the call up to
# $GH_API_ATTEMPTS times (default 4), $GH_API_PAUSE seconds apart (default 15). Each attempt's output goes to a
# file of its own, and only a successful attempt's output is written to stdout, so a half-written download is
# never passed on. After the last failed attempt it prints a ::error line naming the endpoint, the attempts and
# gh's last message, and exits with gh's last status.
#
# Every failure is tried again, not only a 5xx: gh's exit status does not say which HTTP status it got, and a
# call that fails for good (a 404, a bad token) fails the same way on every attempt, so it still fails, only
# later. tests/test_gh_api_retry.py runs this with a fake `gh`.
set -u

me=gh_api_retry.sh # the name its messages begin with
if [ $# -lt 1 ]; then
  echo "$me: usage: $me ENDPOINT [gh api options...]" >&2
  exit 2
fi
attempts=${GH_API_ATTEMPTS:-4}
pause=${GH_API_PAUSE:-15}
case "$attempts" in '' | *[!0-9]* | 0) echo "$me: GH_API_ATTEMPTS must be a whole number above 0, not '$attempts'" >&2; exit 2 ;; esac
case "$pause" in '' | *[!0-9]*) echo "$me: GH_API_PAUSE must be a whole number of seconds, not '$pause'" >&2; exit 2 ;; esac

work=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/gh_api_retry.XXXXXX")
trap 'rm -rf "$work"' EXIT

rc=0
for ((n = 1; n <= attempts; n++)); do
  rc=0
  gh api "$@" > "$work/out" 2> "$work/err" || rc=$?
  if [ "$rc" -eq 0 ]; then
    cat "$work/err" >&2
    cat "$work/out"
    exit 0
  fi
  last=$(grep -v '^[[:space:]]*$' "$work/err" | tail -n 1)
  if [ "$n" -lt "$attempts" ]; then
    echo "$me: attempt $n of $attempts of 'gh api $1' failed (exit $rc): ${last:-no message}; trying again in ${pause} s" >&2
    sleep "$pause"
  fi
done
cat "$work/err" >&2
echo "::error title=gh api failed $attempts times::'gh api $1' failed on all $attempts attempts, ${pause} s apart; the last exit status was $rc and gh's last message: ${last:-none}" >&2
exit "$rc"
