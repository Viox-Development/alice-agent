"""team_pr: agents' worktrees in `.alice-team` alone must not stop the PR."""

from __future__ import annotations

import shutil

import pytest

from alice import team_pr
from tests.test_team_pr_paths import api, git, make_team, repo, watched  # noqa: F401 - fixtures

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="no git")


def agent_work_with_team_folder(setup):
    team = make_team(setup.work)
    team_pr.prepare(team)
    (team.cwd / "b.txt").write_text("b\n", encoding="utf-8")
    git(team.cwd, "add", "b.txt")
    git(team.cwd, "commit", "-m", "agent work")
    (team.cwd / ".alice-team" / "agent-a").mkdir(parents=True)
    (team.cwd / ".alice-team" / "agent-a" / "notes.txt").write_text("scratch\n", encoding="utf-8")
    return team


def test_only_the_team_folder_is_dirty_and_the_pr_still_opens(repo, api, watched):  # noqa: F811
    team = agent_work_with_team_folder(repo)
    assert team_pr.open_pr(team).startswith("PR #9 opened")
    assert "agent work" in git(repo.remote, "log", "--oneline", "alice/proje-t1")
    assert watched == [("o/r", 9, "s1")]


def test_the_team_folder_stays_out_of_the_pr(repo, api, watched):  # noqa: F811
    team = agent_work_with_team_folder(repo)
    team_pr.open_pr(team)
    files = git(repo.remote, "ls-tree", "-r", "--name-only", "alice/proje-t1").split()
    assert ".alice-team/agent-a/notes.txt" not in files and "b.txt" in files


def test_team_folder_only_and_no_agent_commits_is_no_change(repo, api, watched):  # noqa: F811
    team = make_team(repo.work)
    team_pr.prepare(team)
    (team.cwd / ".alice-team").mkdir()
    (team.cwd / ".alice-team" / "x").write_text("x\n", encoding="utf-8")
    assert team_pr.open_pr(team) == "PR not opened: no changes in the project"
    assert api.posted == []


def test_real_changes_next_to_the_team_folder_are_committed(repo, api, watched):  # noqa: F811
    team = agent_work_with_team_folder(repo)
    (team.cwd / "c.txt").write_text("c\n", encoding="utf-8")
    assert team_pr.open_pr(team).startswith("PR #9 opened")
    files = git(repo.remote, "ls-tree", "-r", "--name-only", "alice/proje-t1").split()
    assert "c.txt" in files and ".alice-team/agent-a/notes.txt" not in files
