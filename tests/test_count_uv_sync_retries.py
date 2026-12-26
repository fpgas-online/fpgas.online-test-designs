"""scripts/count_uv_sync_retries.py: what it counts, and that its budgets and stops hold (issue #465).

The GraphQL answer and the job log are real (tests/data/count_465/README.md says where they came from). Answers and
logs marked "constructed" are those changed as each test says. No test calls GitHub: gh is replaced by a function.
"""

import copy
import importlib.util
import json
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
DATA = REPO / "tests" / "data" / "count_465"
_spec = importlib.util.spec_from_file_location("count_uv", REPO / "scripts" / "count_uv_sync_retries.py")
count_uv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(count_uv)

ANSWER = json.loads((DATA / "commit-7299dfa.json").read_text())
JOB_LOG = (DATA / "job-160462546654.txt").read_text()
STALL_URL = "http://127.0.0.1:8765/stallpkg.git/"
_LINES = JOB_LOG.splitlines(keepends=True)
(_STALL_LINE,) = [line for line in _LINES if "unable to access" in line]
(_WARNING_LINE,) = [line for line in _LINES if "##[warning]the first uv sync" in line]
_CLEANUP = next(i for i, line in enumerate(_LINES) if line.endswith("Post job cleanup.\n"))
# Constructed: the real log with curl's stall line again straight after the warning, as when the retry stalls too.
STALLED_AGAIN = JOB_LOG.replace(_WARNING_LINE, _WARNING_LINE + _STALL_LINE)
# Constructed: the real log with a later step, before the job's cleanup, whose output has curl's words in it.
_LATER = [
    "2026-12-26T05:04:36.0000000Z ##[group]Run pytest\n",
    "2026-12-26T05:04:36.1000000Z ##[endgroup]\n",
    "2026-12-26T05:04:37.0000000Z FAILED tests/test_x.py::test_y - Operation too slow\n",
]
LATER_STEP = "".join([*_LINES[:_CLEANUP], *_LATER, *_LINES[_CLEANUP:]])


def _runs(answer):
    return [r for s in answer["data"]["repository"]["object"]["checkSuites"]["nodes"] for r in s["checkRuns"]["nodes"]]


def _with_retry_on(name, conclusion="SUCCESS"):
    """Constructed: the real answer, with the retry annotation added to the check run called `name`."""
    answer = copy.deepcopy(ANSWER)
    (run,) = [r for r in _runs(answer) if r["name"] == name]
    run["annotations"]["nodes"].append({"title": count_uv.TITLE})
    run["annotations"]["totalCount"] += 1
    run["conclusion"] = conclusion
    return answer, run["databaseId"]


class FakeGh:
    """gh, answering rate_limit, the commit list, the GraphQL query and job logs from what a test gives it."""

    def __init__(self, answers, logs=None, commits=None, limits=(5000, 5000), fail_on=None):
        self.answers, self.logs, self.fail_on = list(answers), logs or {}, fail_on
        self.commits = commits if commits is not None else [f"{i:040x}" for i in range(len(self.answers))]
        self.limits, self.calls = limits, []

    def __call__(self, args):
        self.calls.append(args)
        if self.fail_on and self.fail_on(args):
            raise count_uv.Stop("HTTP 403: API rate limit exceeded")
        if args[:2] == ["api", "rate_limit"]:
            graphql, core = self.limits
            return json.dumps({"resources": {"graphql": {"remaining": graphql}, "core": {"remaining": core}}})
        if args[:2] == ["api", "graphql"]:
            return json.dumps(self.answers.pop(0))
        if "/commits?" in args[1]:
            day = 26
            return json.dumps([{"sha": c, "commit": {"committer": {"date": f"2026-12-{day}T0{i}:00:00Z"}}}
                               for i, c in enumerate(self.commits)])  # fmt: skip
        job = int(re.search(r"/jobs/(\d+)/logs", args[1]).group(1))
        return self.logs[job]


def _api(gh, **kw):
    return count_uv.Api(gh=gh, sleep=lambda s: None, **kw)


def _run(gh, argv=("--since", "2026-12-26"), **kw):
    api = _api(gh, **kw)
    return count_uv.main(list(argv), api=api), api


def test_the_query_is_the_one_the_real_answer_came_from_with_a_longer_page_of_suites():
    captured = (DATA / "query.graphql").read_text()
    assert captured.count("checkSuites(first: 20)") == 1
    assert captured.replace("checkSuites(first: 20)", "checkSuites(first: 40)") == count_uv.QUERY


def test_the_left_out_workflow_is_the_permanent_stall_test():
    text = (REPO / ".github" / "workflows" / "uv-sync-retry.yml").read_text()
    (name,) = re.findall(r'^name: "?(.*?)"?$', text, re.MULTILINE)
    assert name == count_uv.TEST_WORKFLOW


def test_the_real_answer_counts_its_jobs_and_leaves_out_the_stall_test_and_read_the_docs():
    jobs, retried = count_uv.retried_runs(ANSWER["data"])
    suites = ANSWER["data"]["repository"]["object"]["checkSuites"]["nodes"]
    actions = [s for s in suites if s["app"]["slug"] == "github-actions" and s["workflowRun"]]
    test = [s for s in actions if s["workflowRun"]["workflow"]["name"] == count_uv.TEST_WORKFLOW]
    assert len(test) == 1  # the real answer has the stall test's own annotation, and it is not counted
    assert jobs == sum(len(s["checkRuns"]["nodes"]) for s in actions) - len(test[0]["checkRuns"]["nodes"])
    assert retried == []


def test_a_retried_job_that_succeeded_is_rescued_and_names_its_repository(capsys):
    answer, job = _with_retry_on("Every test, none skipped")
    gh = FakeGh([answer], logs={job: JOB_LOG})
    status, api = _run(gh)
    out = capsys.readouterr().out
    assert status == 0
    assert "| 2026-12-21 | 1 |" in out
    assert out.count("| 1 | 0 | 0 |") == 1
    assert "`http://127.0.0.1:8765/stallpkg.git/` (1)" in out
    assert (api.queries, api.points, api.rest) == (1, 10, 2)  # the commit list and one log


def test_a_retried_job_that_stalled_again_is_not_rescued(capsys):
    answer, job = _with_retry_on("Every test, none skipped", "FAILURE")
    gh = FakeGh([answer], logs={job: STALLED_AGAIN})
    status, _ = _run(gh)
    assert status == 0
    assert "| 0 | 1 | 0 |" in capsys.readouterr().out


def test_a_retried_job_that_failed_later_for_another_reason_is_counted_apart(capsys):
    answer, job = _with_retry_on("Every test, none skipped", "FAILURE")
    gh = FakeGh([answer], logs={job: LATER_STEP})
    status, _ = _run(gh)
    assert status == 0
    assert "| 0 | 0 | 1 |" in capsys.readouterr().out


def test_it_refuses_to_start_without_twice_its_budget_left(capsys):
    gh = FakeGh([ANSWER], limits=(1999, 5000))
    status, _ = _run(gh)
    assert status == 1
    assert "refusing to start" in capsys.readouterr().err
    assert gh.calls == [["api", "rate_limit"]]


def test_it_stops_before_a_query_would_pass_the_points_budget(capsys):
    gh = FakeGh([ANSWER, ANSWER, ANSWER])
    status, api = _run(gh, max_points=25)
    out = capsys.readouterr().out
    assert status == 2
    assert out.startswith("**INCOMPLETE: stopped early: the GraphQL budget of 25 points")
    assert (api.queries, api.points) == (2, 20)
    assert "| 2026-12-21 | 2 |" in out


def test_it_stops_before_a_rest_call_would_pass_the_rest_budget(capsys):
    answer, job = _with_retry_on("Every test, none skipped")
    gh = FakeGh([answer], logs={job: JOB_LOG})
    status, api = _run(gh, max_rest=1)
    assert status == 2
    assert "the REST budget of 1 calls is spent" in capsys.readouterr().out
    assert api.rest == 1


def test_a_403_stops_at_once_with_what_was_counted(capsys):
    gh = FakeGh([ANSWER, ANSWER], fail_on=lambda args: args[:2] == ["api", "graphql"] and len(
        [c for c in gh.calls if c[:2] == ["api", "graphql"]]) == 2)  # fmt: skip
    status, api = _run(gh)
    out = capsys.readouterr().out
    assert status == 2
    assert "INCOMPLETE" in out and "403" in out
    assert api.queries == 1


def test_more_check_runs_than_fetched_fails_with_no_table(capsys):
    answer = copy.deepcopy(ANSWER)
    answer["data"]["repository"]["object"]["checkSuites"]["nodes"][0]["checkRuns"]["totalCount"] = 51
    status, _ = _run(FakeGh([answer]))
    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "only" in captured.err and "fetched" in captured.err


def test_a_retry_annotation_with_no_warning_in_the_log_fails():
    """Constructed: the real log without its warning line. Its echoed script still names the annotation's title."""
    answer, job = _with_retry_on("Every test, none skipped")
    log = JOB_LOG.replace(_WARNING_LINE, "")
    assert count_uv.TITLE in log
    with pytest.raises(count_uv.Failed):
        count_uv.count(_api(FakeGh([answer], logs={job: log})), "main", *_window())


def test_the_real_log_gives_the_repository_and_no_second_stall():
    assert count_uv.read_log(JOB_LOG) == (STALL_URL, False)


def test_the_warning_searched_for_is_the_one_uv_sync_retry_prints():
    script = (REPO / "scripts" / "uv_sync_retry.sh").read_text()
    title, message = re.search(r"::warning title=(.*?)::(.*?)\"", script).groups()
    assert title == count_uv.TITLE
    assert count_uv.WARNING.search(f"2026-12-26T00:00:00.0000000Z ##[warning]{message}\n")
    assert _WARNING_LINE.split("##[warning]", 1)[1].strip() == message


def test_the_repository_is_the_last_curl_could_not_reach_before_the_warning():
    """Constructed: the real log with an earlier, different unreachable repository before its own."""
    log = JOB_LOG.replace(_STALL_LINE, _STALL_LINE.replace(STALL_URL, "http://example.invalid/a.git/") + _STALL_LINE)
    assert count_uv.read_log(log) == (STALL_URL, False)


def test_a_stall_in_a_later_step_is_not_the_retrys():
    assert count_uv.read_log(LATER_STEP) == (STALL_URL, False)
    assert count_uv.read_log(STALLED_AGAIN) == (STALL_URL, True)


def test_it_pauses_between_calls():
    slept = []
    api = count_uv.Api(gh=FakeGh([ANSWER]), sleep=slept.append, pause=2.0)
    assert count_uv.main(["--since", "2026-12-26"], api=api) == 0
    assert slept == [2.0, 2.0]  # rate_limit, commits, one query: three calls, two pauses


def test_gh_failures_are_sorted_into_stops_and_errors(monkeypatch):
    class Done:
        def __init__(self, returncode, stderr):
            self.returncode, self.stderr, self.stdout = returncode, stderr, ""

    monkeypatch.setattr(count_uv.subprocess, "run", lambda *a, **k: Done(1, "HTTP 403: Forbidden"))
    with pytest.raises(count_uv.Stop):
        count_uv.run_gh(["api", "rate_limit"])
    monkeypatch.setattr(count_uv.subprocess, "run", lambda *a, **k: Done(1, "You have exceeded a secondary rate limit"))
    with pytest.raises(count_uv.Stop):
        count_uv.run_gh(["api", "graphql"])
    monkeypatch.setattr(count_uv.subprocess, "run", lambda *a, **k: Done(1, "HTTP 404: Not Found"))
    with pytest.raises(count_uv.Failed):
        count_uv.run_gh(["api", "repos/x"])


def _window():
    import datetime

    since = datetime.datetime(2026, 12, 26)
    return since, since + datetime.timedelta(days=7)


def test_it_refuses_to_start_without_twice_its_rest_budget_left(capsys):
    gh = FakeGh([ANSWER], limits=(5000, 99))
    status, _ = _run(gh)
    assert status == 1
    assert "refusing to start" in capsys.readouterr().err


def test_more_check_suites_than_fetched_fails():
    answer = copy.deepcopy(ANSWER)
    answer["data"]["repository"]["object"]["checkSuites"]["totalCount"] = 41
    with pytest.raises(count_uv.Failed, match="check suites"):
        count_uv.retried_runs(answer["data"])


def test_more_annotations_than_fetched_fails():
    answer = copy.deepcopy(ANSWER)
    (run,) = [r for r in _runs(answer) if r["name"] == "Every test, none skipped"]
    run["annotations"]["totalCount"] = 11
    with pytest.raises(count_uv.Failed, match="annotations"):
        count_uv.retried_runs(answer["data"])


def test_the_commit_list_is_read_page_by_page():
    pages = [[{"sha": f"{i:040x}", "commit": {"committer": {"date": "2026-12-26T00:00:00Z"}}} for i in range(n)]
             for n in (100, 1)]  # fmt: skip
    calls = []

    def gh(args):
        calls.append(args[1])
        return json.dumps(pages[len(calls) - 1])

    found = count_uv.commits(_api(gh), "main", *_window())
    assert len(found) == 101
    assert [re.search(r"&page=(\d+)", c).group(1) for c in calls] == ["1", "2"]


def test_an_unreadable_graphql_answer_fails_with_no_table(capsys):
    gh = FakeGh([{"data": None}])
    status, _ = _run(gh)
    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "cannot be read" in captured.err


def test_a_time_with_a_timezone_is_refused():
    with pytest.raises(SystemExit):
        count_uv.main(["--since", "2026-12-26T00:00+10:30"], api=_api(FakeGh([])))
