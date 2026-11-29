"""Tests for the diff-building half of alice/review.py (#507): local_diff, pr_diff and _diff_rows."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from alice import review
from alice.tools.base import ToolError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Tester")
    git(repo, "config", "user.email", "tester@example.com")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "base")
    return repo


def test_local_diff_shows_committed_and_untracked_changes(tmp_path):
    repo = make_repo(tmp_path)
    git(repo, "checkout", "-qb", "feature")
    (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    (repo / "new.txt").write_text("brand new\n", encoding="utf-8")
    title, diff = review.local_diff(repo, base="main")
    assert "branch feature" in title and "main" in title
    assert "+two" in diff and "+++ b/new.txt" in diff and "+brand new" in diff


def test_local_diff_no_changes_raises(tmp_path):
    repo = make_repo(tmp_path)
    with pytest.raises(ToolError, match="no changes"):
        review.local_diff(repo, base="HEAD")


class _DiffResponse:
    status_code = 200
    text = "diff --git a/x.py b/x.py\n@@ -0,0 +1 @@\n+hi\n"


class _Client:
    def __init__(self, response=None, error=None):
        self.response, self.error = response, error

    def get(self, url, headers=None):
        if self.error:
            raise self.error
        return self.response or _DiffResponse()


class _Api:
    def __init__(self, client):
        self.client = client

    def get(self, url):
        return {"title": "Fix x", "head": {"sha": "abc1234"}}


def test_pr_diff_returns_title_diff_and_head_sha():
    title, diff, sha = review.pr_diff(_Api(_Client()), "o/r", 7)
    assert title == "PR #7: Fix x"
    assert diff == _DiffResponse.text and sha == "abc1234"


def test_pr_diff_reports_http_and_transport_errors():
    class _Bad:
        status_code = 500

    with pytest.raises(ToolError, match="HTTP 500"):
        review.pr_diff(_Api(_Client(_Bad())), "o/r", 7)
    with pytest.raises(ToolError, match="could not get the PR diff"):
        review.pr_diff(_Api(_Client(error=OSError("offline"))), "o/r", 7)


def test_diff_rows_tracks_hunk_counts_so_added_plus_line_is_not_a_header():
    diff = (
        "diff --git a/a.py b/a.py\n"
        "--- a/a.py\n"
        "+++ b/a.py\n"
        "@@ -1,2 +1,3 @@\n"
        " context\n"
        "-removed\n"
        "+++ x\n"
        "+second\n"
        "diff --git a/b.py b/b.py\n"
        "--- a/b.py\n"
        "+++ b/b.py\n"
        "@@ -0,0 +1 @@\n"
        "+new file line\n"
    )
    rows = review._diff_rows(diff)
    assert [(n, kind, text) for n, kind, text in rows["a.py"]] == [
        (1, " ", "context"),
        (2, "+", "++ x"),
        (3, "+", "second"),
    ]
    assert rows["b.py"] == [(1, "+", "new file line")]
