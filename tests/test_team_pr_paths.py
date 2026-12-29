"""team_pr: the project branch and PR on the paths the main project test doesn't take."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice import prwatch, team_pr
from alice.tools import github as gh
from alice.tools.base import ToolError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="no git")


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    work.mkdir()
    git(work, "init", "-b", "main")
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    git(work, "add", "a.txt")
    git(work, "commit", "-m", "first")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "-u", "origin", "main")
    monkeypatch.setattr(gh, "origin_repo", lambda cwd: "o/r")
    return SimpleNamespace(work=work, remote=remote)


def make_team(work: Path, tid: str = "t1", cwd: Path | None = None) -> Any:
    return SimpleNamespace(id=tid, title="Feature", goal="goal", summary="", members={"a": 1, "b": 2},
                           cwd=cwd or work, parent_ctx=SimpleNamespace(config=None, state={"session_id": "s1"}),
                           _repo_top=lambda: work)


class API:
    def __init__(self, fail_bases=(), default="main"):
        self.posted: list[tuple[str, dict]] = []
        self.fail_bases, self.default = set(fail_bases), default

    def __call__(self, token=None):
        return self

    def post(self, path, body):
        self.posted.append((path, body))
        if body["base"] in self.fail_bases:
            raise ToolError(f"base {body['base']} not found")
        return {"html_url": "https://github.com/o/r/pull/9", "number": 9}

    def get(self, path):
        return {"default_branch": self.default}


@pytest.fixture
def api(monkeypatch):
    a = API()
    monkeypatch.setattr(gh, "GitHubAPI", a)
    return a


@pytest.fixture
def watched(monkeypatch):
    seen: list[tuple] = []
    monkeypatch.setattr(prwatch, "watch", lambda repo, n, path="", session="", **k: seen.append((repo, n, session)))
    return seen


# ------------------------------------------------------------------------------------- prepare
def test_prepare_needs_a_github_origin(repo, monkeypatch):
    monkeypatch.setattr(gh, "origin_repo", lambda cwd: "")
    with pytest.raises(ToolError, match="connected to GitHub"):
        team_pr.prepare(make_team(repo.work))


def test_prepare_reports_a_failed_worktree(repo):
    git(repo.work, "branch", "alice/proje-t1")  # the branch name is taken, so `worktree add -b` fails
    with pytest.raises(ToolError, match="could not create the project branch"):
        team_pr.prepare(make_team(repo.work))


def test_prepare_keeps_the_subfolder_and_a_clean_note(repo):
    sub = repo.work / "pkg"
    sub.mkdir()
    (sub / "m.py").write_text("x = 1\n", encoding="utf-8")
    git(repo.work, "add", ".")
    git(repo.work, "commit", "-m", "pkg")
    team = make_team(repo.work, cwd=sub)
    note = team_pr.prepare(team)
    assert "uncommitted" not in note and team.cwd.name == "pkg" and (team.cwd / "m.py").exists()
    assert (team.pr_repo, team.pr_base, team.pr_branch, team.pr_session) == ("o/r", "main", "alice/proje-t1", "s1")
    assert team.pr_sha == git(repo.work, "rev-parse", "HEAD").strip()


def test_prepare_reuses_an_existing_worktree(repo):
    first = make_team(repo.work)
    team_pr.prepare(first)
    again = make_team(repo.work)
    team_pr.prepare(again)
    assert again.cwd == first.cwd and again.pr_branch == first.pr_branch


# ------------------------------------------------------------------------------------- open_pr
def test_open_pr_reports_a_failed_commit(repo, api, monkeypatch):
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    real = team_pr._git

    def fake(cwd, *args, **kw):
        if "commit" in args:
            return SimpleNamespace(returncode=1, stdout="", stderr="hook said no")
        return real(cwd, *args, **kw)

    monkeypatch.setattr(team_pr, "_git", fake)
    assert team_pr.open_pr(team) == "could not open the PR: commit failed (hook said no)"
    assert api.posted == []


def test_open_pr_falls_back_to_the_default_branch(repo, monkeypatch, watched):
    a = API(fail_bases={"main"}, default="trunk")
    monkeypatch.setattr(gh, "GitHubAPI", a)
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    out = team_pr.open_pr(team)
    assert out.startswith("PR #9 opened") and [b["base"] for _p, b in a.posted] == ["main", "trunk"]
    assert team.pr_base == "trunk" and watched == [("o/r", 9, "s1")]
    body = a.posted[0][1]["body"]
    assert body.startswith("goal\n\n---") and "(2 agents)" in body


def test_open_pr_gives_up_when_the_default_branch_also_fails(repo, monkeypatch, watched):
    a = API(fail_bases={"main"}, default="main")
    monkeypatch.setattr(gh, "GitHubAPI", a)
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    assert team_pr.open_pr(team) == "could not open the PR: base main not found"
    assert watched == []


def test_open_pr_reports_a_failed_push(repo, api, monkeypatch, watched):
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")

    def push(*a, **kw):
        raise ToolError("push rejected")

    monkeypatch.setattr(gh, "run_git", push)
    assert team_pr.open_pr(team) == "could not open the PR: push rejected"
    assert api.posted == [] and watched == []


def test_open_pr_uses_the_session_from_the_start(repo, api, watched):
    team = make_team(repo.work)
    team_pr.prepare(team)
    team.parent_ctx.state["session_id"] = "later"
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    team_pr.open_pr(team)
    assert watched == [("o/r", 9, "s1")]
    assert (team.pr_url, team.pr_number) == ("https://github.com/o/r/pull/9", 9)


def test_open_pr_with_agent_commits_and_a_clean_tree(repo, api, watched):
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    git(team.cwd, "add", "b.txt")
    git(team.cwd, "commit", "-m", "agent work")  # an agent already committed; nothing is left to commit
    assert team_pr.open_pr(team).startswith("PR #9 opened")
    assert "agent work" in git(repo.remote, "log", "--oneline", "alice/proje-t1")


def test_a_failed_git_add_stops_the_pull_request(repo, api, watched):
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    Path(git(team.cwd, "rev-parse", "--absolute-git-dir").strip(), "index.lock").write_text("", encoding="utf-8")
    out = team_pr.open_pr(team)
    assert out.startswith("could not open the PR: git add failed") and "index.lock" in out
    assert not api.posted


def test_an_ignored_agents_folder_is_no_failure_of_git_add(repo, api, watched):
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / ".gitignore").write_text(".alice-team/\n", encoding="utf-8")
    (team.cwd / ".alice-team").mkdir()
    (team.cwd / ".alice-team" / "f.txt").write_text("copy\n", encoding="utf-8")
    assert team_pr.open_pr(team).startswith("PR #9 opened")
