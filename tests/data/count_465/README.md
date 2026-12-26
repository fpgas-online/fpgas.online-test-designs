# One real GraphQL response for scripts/count_uv_sync_retries.py (issue #465)

`commit-7299dfa.json` is the answer GitHub gave at 2026-12-26 10:20:42Z-10:21:44Z to `query.graphql`, run once with
`gh api graphql` for commit 7299dfa68510a45a50cc04c657b73bac8790c1af of fpgas-online/fpgas.online-test-designs (the
merge of PR #484). Only the formatting is changed (indented, keys sorted).

- It has 18 check suites (17 from GitHub Actions; 1 from Read the Docs, which has no workflow run) and 87 check runs.
- One check run carries the annotation "uv sync retried (issue #465)": "A stalled fetch is retried, and the retry
  installs", the permanent test job of `.github/workflows/uv-sync-retry.yml`, which stalls on purpose.
- The query's own `rateLimit` field reported `cost` 10 and `remaining` 4983.

GitHub's `/rate_limit` (REST; reading it costs nothing), read by hand around the query:

- before, 2026-12-26T10:20:42Z: `{"core":{"limit":5000,"remaining":5000,"reset":1798284042,"used":0},"graphql":{"limit":5000,"remaining":4995,"reset":1798281900,"used":5}}`
- after, 2026-12-26T10:21:44Z: `{"core":{"limit":5000,"remaining":5000,"reset":1798284165,"used":0},"graphql":{"limit":5000,"remaining":4993,"reset":1798281900,"used":7}}`

The two GraphQL figures disagree (4983 in the response, 4993 a minute later from `/rate_limit`);
both are as read.

`job-160462546654.txt` is the log of that check run's job ("A stalled fetch is retried, and the retry installs",
run on 26 Dec 2026 at 05:04Z), as `gh api repos/fpgas-online/fpgas.online-test-designs/actions/jobs/160462546654/logs`
returned it on 26 Dec 2026 at 21:04 ACDT, unchanged (sha256
856fef80051e4d84febae958e46425f400b3b8dd1d87b263a465a87db421eaf7). It shows how the runner writes
uv_sync_retry.sh's `::warning title=uv sync retried (issue #465)::...` into a job's log: as
`##[warning]the first uv sync failed on a stalled git fetch (its log is above); running it once more`, without the
title. The title is in this log only because this job's own script, echoed at the start of its step, greps for it.

The script's query now asks for 40 check suites a page, not the 20 of `query.graphql`; the tests hold it to this
file with only that change. Its cost with 40 has not been measured.
