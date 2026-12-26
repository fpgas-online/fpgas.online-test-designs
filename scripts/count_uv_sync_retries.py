#!/usr/bin/env python3
"""Count the stalled git fetches scripts/uv_sync_retry.sh rescued, and those it did not, per week (#465).

    uv run --no-project scripts/count_uv_sync_retries.py --since 2026-12-26 [--until 2027-01-02] [--branch main]
        [--max-points 1000] [--max-rest 50] [--pause 2]

Read-only: it reads the GitHub API through the gh command line, and prints a Markdown table for the issue.

What it reads, one call at a time with PAUSE seconds between calls:

1. the commits on BRANCH whose committer date is from SINCE to UNTIL (UTC; UNTIL defaults to a week after SINCE):
   one REST call per 100 commits;
2. for each commit, one GraphQL query (QUERY): its check suites, their check runs and each run's annotation titles.
   GitHub reported a cost of 10 points for it, with 20 check suites a page, on a commit with 18 suites and 87 runs
   (tests/data/count_465). The page is now 40 suites, so that a few more workflows do not stop it; its cost with
   40 has not been measured, and the script adds up the cost GitHub reports for each query;
3. for each check run with the annotation "uv sync retried (issue #465)", its job's log (one REST call), for the
   repository that stalled and whether the retry stalled again.

The permanent test job of .github/workflows/uv-sync-retry.yml stalls on purpose in every run, so that workflow is
left out; so are check suites that are not GitHub Actions workflow runs. A table row's "jobs" is the number of
check runs it looked at, the denominator for any decision about a cache.

Budgets, so that it cannot exhaust the account's API limit (issue #465, follow-up B):

- before anything else it reads /rate_limit (which costs nothing) and refuses to start unless GraphQL has twice
  MAX_POINTS left and REST twice MAX_REST;
- it adds up each query's reported cost, and stops before a query would pass MAX_POINTS (taking the next query to
  cost as much as the dearest so far, so it can pass MAX_POINTS by at most one query's cost, that of the first
  query, which it cannot know before it is made); it stops before a REST call would pass MAX_REST;
- on a 403, or any answer that mentions a rate limit, it stops at once.

When it stops early, the table it prints is marked INCOMPLETE and it exits with status 2. Any other error (a gh
failure, an answer it cannot read, a page of check suites, runs or annotations longer than it fetched, a retried
job whose log does not show the retry warning) exits 1 with no table. SINCE and UNTIL are UTC: a time with a
timezone is refused.
The last line gives the points and calls spent.
"""

import argparse
import collections
import datetime
import json
import re
import subprocess
import sys
import time

REPO = "fpgas-online/fpgas.online-test-designs"
TITLE = "uv sync retried (issue #465)"
# .github/workflows/uv-sync-retry.yml's name: (a test holds the two together).
TEST_WORKFLOW = "uv sync retry: real uv against a stalling git server"
STALL = re.compile(r"Operation too slow|Operation timed out")
URL = re.compile(r"unable to access '([^']+)'")
# The runner shows a `::warning title=...::message` command in the job's log as `##[warning]message`, without its
# title, so the log is searched for the message of uv_sync_retry.sh's warning (a test holds the two together).
WARNING = re.compile(r"^(?:\S+ )?##\[warning\]the first uv sync failed on a stalled git fetch", re.MULTILINE)
# Where the step that printed the warning ends: the next step, or the job's cleanup.
STEP_END = re.compile(r"^(?:\S+ )?(?:##\[group\]Run |Post job cleanup\.)", re.MULTILINE)
QUERY = """query($owner: String!, $name: String!, $oid: GitObjectID!) {
  rateLimit { cost remaining resetAt }
  repository(owner: $owner, name: $name) {
    object(oid: $oid) {
      ... on Commit {
        oid
        checkSuites(first: 40) {
          totalCount
          nodes {
            app { slug }
            workflowRun { databaseId event workflow { name } }
            checkRuns(first: 50) {
              totalCount
              nodes {
                databaseId
                name
                conclusion
                annotations(first: 10) { totalCount nodes { title } }
              }
            }
          }
        }
      }
    }
  }
}
"""


class Stop(Exception):
    """A budget or a rate limit: stop, and print what was counted so far, marked incomplete."""


class Failed(Exception):
    """An error: stop with no table."""


def run_gh(args):
    """Run gh; return its stdout. A 403 or a rate-limit message raises Stop, any other failure Failed."""
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        if re.search(r"\b403\b|rate limit", proc.stderr + proc.stdout, re.IGNORECASE):
            raise Stop(f"gh {args[0]} {args[1]}: {proc.stderr.strip()}")
        raise Failed(f"gh {' '.join(args[:2])} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


class Api:
    """The three kinds of call, each counted against its budget, one at a time with PAUSE seconds between."""

    def __init__(self, gh=run_gh, max_points=1000, max_rest=50, pause=2.0, sleep=time.sleep):
        self.gh, self.max_points, self.max_rest, self.pause, self.sleep = gh, max_points, max_rest, pause, sleep
        self.points = self.rest = self.queries = 0
        self.dearest = 0
        self.calls = 0

    def _call(self, args):
        if self.calls:
            self.sleep(self.pause)
        self.calls += 1
        return self.gh(args)

    def check_limits(self):
        limits = json.loads(self._call(["api", "rate_limit"]))["resources"]
        graphql, core = limits["graphql"]["remaining"], limits["core"]["remaining"]
        if graphql < 2 * self.max_points or core < 2 * self.max_rest:
            raise Failed(
                f"refusing to start: GraphQL has {graphql} points left and REST {core} calls; this run needs twice "
                f"its budget of {self.max_points} points and {self.max_rest} calls"
            )
        return graphql, core

    def rest_get(self, path, raw=False):
        if self.rest + 1 > self.max_rest:
            raise Stop(f"the REST budget of {self.max_rest} calls is spent")
        out = self._call(["api", path])
        self.rest += 1
        if raw:
            return out
        try:
            return json.loads(out)
        except json.JSONDecodeError as e:
            raise Failed(f"gh api {path}: not JSON: {e}") from None

    def commit_checks(self, oid):
        if self.points + max(self.dearest, 1) > self.max_points:
            raise Stop(f"the GraphQL budget of {self.max_points} points would be passed by the next query")
        owner, name = REPO.split("/")
        out = self._call(["api", "graphql", "-F", f"owner={owner}", "-F", f"name={name}", "-F", f"oid={oid}",
                          "-f", f"query={QUERY}"])  # fmt: skip
        try:
            answer = json.loads(out)
            if answer.get("errors"):
                raise Failed(f"GraphQL errors for {oid}: {answer['errors']}")
            cost = answer["data"]["rateLimit"]["cost"]
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
            raise Failed(f"the GraphQL answer for {oid} cannot be read: {e!r}") from None
        self.points += cost
        self.dearest = max(self.dearest, cost)
        self.queries += 1
        return answer["data"]


def commits(api, branch, since, until):
    """[(oid, committer date)] on branch, oldest first."""
    found, page = [], 1
    while True:
        batch = api.rest_get(
            f"repos/{REPO}/commits?sha={branch}&since={since.isoformat()}Z&until={until.isoformat()}Z"
            f"&per_page=100&page={page}"
        )
        found += [(c["sha"], c["commit"]["committer"]["date"]) for c in batch]
        if len(batch) < 100:
            return sorted(found, key=lambda c: c[1])
        page += 1


def retried_runs(data):
    """(the number of jobs looked at, [(job id, job name, conclusion)] that carry the retry annotation)."""
    suites = data["repository"]["object"]["checkSuites"]
    if suites["totalCount"] > len(suites["nodes"]):
        raise Failed(f"{suites['totalCount']} check suites, but only {len(suites['nodes'])} were fetched")
    jobs, retried = 0, []
    for suite in suites["nodes"]:
        runs = suite["checkRuns"]
        if runs["totalCount"] > len(runs["nodes"]):
            raise Failed(f"{runs['totalCount']} check runs in one suite, but only {len(runs['nodes'])} were fetched")
        run = suite["workflowRun"]
        if suite["app"]["slug"] != "github-actions" or run is None or run["workflow"]["name"] == TEST_WORKFLOW:
            continue
        for check in runs["nodes"]:
            jobs += 1
            notes = check["annotations"]
            if notes["totalCount"] > len(notes["nodes"]):
                raise Failed(f"{check['name']}: {notes['totalCount']} annotations, only {len(notes['nodes'])} fetched")
            if any(note["title"] == TITLE for note in notes["nodes"]):
                retried.append((check["databaseId"], check["name"], check["conclusion"]))
    return jobs, retried


def read_log(log):
    """(the repository that stalled, or "unknown", whether the retry stalled again).

    The repository is the last one curl could not reach before the warning; the retry stalled again if curl's
    words come after the warning in the same step (a later step's output is not the retry's).
    """
    warning = WARNING.search(log)
    if warning is None:
        raise Failed("a job with the retry annotation has no retry warning in its log")
    urls = URL.findall(log, 0, warning.start())
    end = STEP_END.search(log, warning.end())
    retry = log[warning.end() : end.start() if end else len(log)]
    return (urls[-1] if urls else "unknown"), bool(STALL.search(retry))


def week_of(date):
    day = datetime.date.fromisoformat(date[:10])
    return (day - datetime.timedelta(days=day.weekday())).isoformat()


def count(api, branch, since, until):
    """{week: Counter}, the stalled repositories, and the reason it stopped early ("" when complete)."""
    weeks = collections.defaultdict(collections.Counter)
    repos = collections.Counter()
    try:
        for oid, date in commits(api, branch, since, until):
            week = weeks[week_of(date)]
            jobs, retried = retried_runs(api.commit_checks(oid))
            week["commits"] += 1
            week["jobs"] += jobs
            for job_id, _, conclusion in retried:
                repo, again = read_log(api.rest_get(f"repos/{REPO}/actions/jobs/{job_id}/logs", raw=True))
                repos[repo] += 1
                if conclusion == "SUCCESS":
                    week["rescued"] += 1
                elif again:
                    week["not rescued"] += 1
                else:
                    week["retried, then failed otherwise"] += 1
    except Stop as e:
        return weeks, repos, str(e)
    return weeks, repos, ""


def table(weeks, repos, stopped, api, branch, since, until):
    head = f"Stalled git fetches in `uv sync` on {branch}, commits from {since:%Y-%m-%d} to {until:%Y-%m-%d} (UTC)"
    lines = [f"**INCOMPLETE: stopped early: {stopped}**", ""] if stopped else []
    lines += [head, ""]
    lines += [
        "| Week of | Commits | Jobs | Rescued | Not rescued | Retried, then failed otherwise |",
        "|---|---|---|---|---|---|",
    ]
    for week in sorted(weeks):
        c = weeks[week]
        lines.append(f"| {week} | {c['commits']} | {c['jobs']} | {c['rescued']} | {c['not rescued']} | "
                     f"{c['retried, then failed otherwise']} |")  # fmt: skip
    lines.append("")
    lines.append("Repositories that stalled: " + (", ".join(f"`{r}` ({n})" for r, n in repos.most_common()) or "none"))
    lines.append(f"Spent: {api.points} GraphQL points in {api.queries} queries, {api.rest} REST calls.")
    return "\n".join(lines)


def main(argv=None, api=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--since", required=True, type=datetime.datetime.fromisoformat)
    parser.add_argument("--until", type=datetime.datetime.fromisoformat)
    parser.add_argument("--branch", default="main")
    parser.add_argument("--max-points", type=int, default=1000)
    parser.add_argument("--max-rest", type=int, default=50)
    parser.add_argument("--pause", type=float, default=2.0)
    args = parser.parse_args(argv)
    if any(t is not None and t.tzinfo is not None for t in (args.since, args.until)):
        parser.error("--since and --until are UTC: give them without a timezone")
    until = args.until or args.since + datetime.timedelta(days=7)
    api = api or Api(max_points=args.max_points, max_rest=args.max_rest, pause=args.pause)
    try:
        api.check_limits()
        weeks, repos, stopped = count(api, args.branch, args.since, until)
    except Stop as e:
        print(f"count_uv_sync_retries.py: stopped before counting anything: {e}", file=sys.stderr)
        return 2
    except Failed as e:
        print(f"count_uv_sync_retries.py: {e}", file=sys.stderr)
        return 1
    print(table(weeks, repos, stopped, api, args.branch, args.since, until))
    return 2 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
