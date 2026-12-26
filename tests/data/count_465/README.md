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
