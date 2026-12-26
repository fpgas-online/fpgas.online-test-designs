"""scripts/count_uv_sync_retries.py: what it counts, and that its budgets and stops hold (issue #465).

The GraphQL answer is real (tests/data/count_465/README.md says where it came from). Answers marked "constructed"
are that answer changed as each test says; the job log is the real uv 0.14.0 report of tests/data/uv_reports.
No test calls GitHub: gh is replaced by a function.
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
UV_REPORT = (REPO / "tests" / "data" / "uv_reports" / "uv-0.14.0.txt").read_text()
WARNING = f"::warning title={count_uv.TITLE}::the first uv sync failed on a stalled git fetch; running it once more\n"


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


def test_the_query_is_the_one_the_real_answer_came_from():
    assert (DATA / "query.graphql").read_text() == count_uv.QUERY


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
    gh = FakeGh([answer], logs={job: UV_REPORT + WARNING + "Resolved 12 packages\n"})
    status, api = _run(gh)
    out = capsys.readouterr().out
    assert status == 0
    assert "| 2026-12-21 | 1 |" in out
    assert out.count("| 1 | 0 | 0 |") == 1
    assert "`http://127.0.0.1:8765/stallpkg.git/` (1)" in out
    assert (api.queries, api.points, api.rest) == (1, 10, 2)  # the commit list and one log


def test_a_retried_job_that_stalled_again_is_not_rescued(capsys):
    answer, job = _with_retry_on("Every test, none skipped", "FAILURE")
    gh = FakeGh([answer], logs={job: UV_REPORT + WARNING + UV_REPORT})
    status, _ = _run(gh)
    assert status == 0
    assert "| 0 | 1 | 0 |" in capsys.readouterr().out


def test_a_retried_job_that_failed_later_for_another_reason_is_counted_apart(capsys):
    answer, job = _with_retry_on("Every test, none skipped", "FAILURE")
    gh = FakeGh([answer], logs={job: UV_REPORT + WARNING + "FAILED tests/test_x.py::test_y\n"})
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
    gh = FakeGh([answer], logs={job: UV_REPORT + WARNING})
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
    answer, job = _with_retry_on("Every test, none skipped")
    with pytest.raises(count_uv.Failed):
        count_uv.count(_api(FakeGh([answer], logs={job: UV_REPORT})), "main", *_window())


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
