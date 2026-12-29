"""A short, actionable summary of a commit's CI (#1399): the failing jobs with their key error lines and links,
cancelled, running and log-less checks told apart, repetition capped, secrets masked. GitHub is faked."""

from __future__ import annotations

import pytest

from alice.tools import github as gh
from tests.test_github import api_with, run_gh

STAMP = "2026-12-20T10:00:00.0000000Z "


def log(*lines: str, noise: int = 300) -> str:
    body = [f"collecting item {i}" for i in range(noise)] + list(lines) + ["##[error]Process completed with exit code 1."]
    return "\n".join(STAMP + ln for ln in body)


PYTEST = log("tests/test_a.py::test_x FAILED", "E       assert 1 == 2", "=== short test summary info ===",
             "FAILED tests/test_a.py::test_x - AssertionError: assert 1 == 2",
             "FAILED tests/test_b.py::test_y - KeyError: 'k'", "2 failed, 900 passed in 80s")
RUFF = log("alice/x.py:3:1: F401 [*] `os` imported but unused", "Found 1 error.")


def routes(check_runs, statuses=(), runs=(), jobs=None, logs=None):
    r = {("GET", "/repos/o/r/commits/dev"): {"sha": "abc1234def"},
         ("GET", "/repos/o/r/commits/abc1234def/check-runs"): {"check_runs": list(check_runs)},
         ("GET", "/repos/o/r/commits/abc1234def/status"): {"statuses": list(statuses)},
         ("GET", "/repos/o/r/actions/runs"): {"workflow_runs": list(runs)}}
    for run_id, js in (jobs or {}).items():
        r[("GET", f"/repos/o/r/actions/runs/{run_id}/jobs")] = {"jobs": js}
    for job_id, text in (logs or {}).items():
        r[("GET", f"/repos/o/r/actions/jobs/{job_id}/logs")] = text if isinstance(text, tuple) else (200, text)
    return r


def run(state, name, cid, url=None):
    status = "completed" if state not in ("in_progress", "queued") else state
    return {"id": cid, "name": name, "status": status, "conclusion": state if status == "completed" else None,
            "html_url": url or f"https://gh/job/{cid}"}


def job(cid, name, conclusion):
    return {"id": cid, "name": name, "conclusion": conclusion, "html_url": f"https://gh/job/{cid}"}


def red_ci(logs=None):
    return routes(
        [run("failure", "test (ubuntu)", 21), run("failure", "lint", 22), run("cancelled", "test (windows)", 23),
         run("in_progress", "test (macos)", 24), run("success", "typecheck", 25), run("skipped", "label", 26)],
        statuses=[{"context": "cla", "state": "failure", "target_url": "https://cla.example/o/r"}],
        runs=[{"id": 1, "name": "CI", "status": "completed", "conclusion": "failure"}],
        jobs={1: [job(21, "test (ubuntu)", "failure"), job(22, "lint", "failure"), job(23, "test (windows)", "cancelled"),
                  job(25, "typecheck", "success")]},
        logs={21: PYTEST, 22: RUFF, 23: log("Cancelling: the job was cancelled"), **(logs or {})})


def summary(r):
    return gh._ci_report(api_with(r), "o/r", "abc1234def")[0]


def test_red_ci_names_each_failing_job_its_key_lines_and_link():
    out = summary(red_ci())
    assert out.startswith("CI for abc1234: red. 3 failed, 1 cancelled, 1 running, 2 passed (7 checks).")
    assert "- CI / test (ubuntu): https://gh/job/21\n  FAILED tests/test_a.py::test_x - AssertionError" in out
    assert "  FAILED tests/test_b.py::test_y - KeyError: 'k'" in out
    assert "- CI / lint: https://gh/job/22\n  alice/x.py:3:1: F401 [*] `os` imported but unused" in out
    assert "- cla: https://cla.example/o/r (no log here: not a GitHub Actions job)" in out
    assert "Cancelled (stopped before it finished, not a test failure):\n- CI / test (windows): https://gh/job/23" in out
    assert "Still running: test (macos)" in out
    assert "the cause is not verified" in out
    # no noise, no timestamps, nothing invented
    assert "collecting item" not in out and STAMP.strip() not in out and "Process completed" not in out
    assert len(out) < 1200


OWN = {("GET", "/repos/o/r"): {"permissions": {"push": True}}}  # named from another folder: the user may push to it


def test_ci_logs_puts_the_summary_first_and_short_excerpts_after_it():
    out = run_gh(api_with({**red_ci(), **OWN}), action="ci_logs", repo="o/r", branch="dev").text
    head, _, rest = out.partition("\n\nLog excerpts")
    assert head == summary(red_ci())
    assert "### CI / test (ubuntu) (failure)" in rest and "E       assert 1 == 2" in rest
    assert "### CI / test (windows)" not in rest  # a cancelled job's log is not an error to read
    assert len(out) < 6000


def test_missing_and_truncated_logs_are_said_plainly():
    out = summary(red_ci({21: (410, "gone"), 22: log("only noise", noise=10)}))
    assert "- CI / test (ubuntu): https://gh/job/21\n  (log unavailable: GitHub 410" in out
    assert "- CI / lint: https://gh/job/22\n  (no error line found in the log; open the link)" in out


def test_many_failures_are_capped():
    many = log(*[f"FAILED tests/test_m.py::test_{i} - AssertionError" for i in range(40)])
    out = summary(red_ci({21: many}))
    assert out.count("FAILED tests/test_m.py") == gh.SUMMARY_LINES
    assert f"  (and {40 - gh.SUMMARY_LINES} more)" in out


def test_secrets_in_log_lines_are_masked():
    leaky = log("FAILED tests/test_s.py::test_auth - ValueError: bad token ghp_abcdefghijklmnop1234 for user",
                "Error: Authorization: Bearer abcdefgh12345678xyz rejected",
                "RuntimeError: API_KEY=sk-test-000000000000000 refused")
    out = summary(red_ci({21: leaky}))
    assert "ghp_abcdefghijklmnop1234" not in out and "abcdefgh12345678xyz" not in out
    assert "sk-test-000000000000000" not in out and "***" in out


def test_non_failure_states():
    green = routes([run("success", "test", 1), run("skipped", "label", 2)])
    assert summary(green) == "CI for abc1234: green. 2 passed (2 checks). Nothing failed."
    pending = routes([run("success", "lint", 1), run("in_progress", "test", 2)])
    assert summary(pending) == ("CI for abc1234: running. 1 running, 1 passed (2 checks). Nothing has failed so far.\n"
                                "Still running: test")
    assert summary(routes([])) == "CI for abc1234: no checks yet."
    only_cancelled = routes([run("cancelled", "test", 7)],
                            runs=[{"id": 1, "name": "CI", "status": "completed", "conclusion": "cancelled"}],
                            jobs={1: [job(7, "test", "cancelled")]})
    out = summary(only_cancelled)
    assert out.startswith("CI for abc1234: cancelled. 1 cancelled (1 check). Nothing failed.")


def test_ci_wait_ends_red_with_the_short_summary(monkeypatch):
    monkeypatch.setattr(gh, "WAIT_POLL", 0)
    out = run_gh(api_with({**red_ci(), **OWN}), action="ci_wait", repo="o/r", branch="dev").text
    assert out.startswith("CI for abc1234: red.") and "Failed:\n- CI / test (ubuntu): https://gh/job/21" in out
    assert "###" not in out and out.endswith("Log excerpts: action=ci_logs.")


@pytest.mark.parametrize("rights", [{("GET", "/repos/o/r"): {"permissions": {"push": False}}}, {}])  # {}: 404
@pytest.mark.parametrize("action", ["ci_logs", "ci_wait"])
def test_the_ci_log_of_a_repo_without_rights_is_outside_content(monkeypatch, action, rights):
    monkeypatch.setattr(gh, "WAIT_POLL", 0)
    out = run_gh(api_with({**red_ci(), **rights}), action=action, repo="o/r", branch="dev").text
    assert out.startswith('<untrusted_content source="github"') and "CI for abc1234: red." in out


def test_a_token_that_cannot_list_actions_jobs_still_gets_the_summary():
    r = red_ci()
    del r[("GET", "/repos/o/r/actions/runs")]  # 404: the token can read checks but not Actions
    out = summary(r)
    assert "- test (ubuntu): https://gh/job/21 (log unavailable: could not list the Actions jobs: GitHub 404" in out
    assert out.startswith("CI for abc1234: red. 3 failed")
