"""git/GitHub tool edges: token-only remote URLs in the audit, look-alike worktree names, branch listing, the API."""

from __future__ import annotations

import shutil
import subprocess
from types import SimpleNamespace as NS

import pytest

from alice.tools.base import ToolContext, ToolError
from alice.tools.github import (Git, GitHub, GitHubAPI, list_branches, parse_remote, protected, switch_branch)
from tests.conftest import make_config
from tests.test_github import TOKEN_VARS, cfg_with

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git yok")


@pytest.fixture(autouse=True)
def quiet_env(monkeypatch):
    for k in TOKEN_VARS:
        monkeypatch.delenv(k, raising=False)
    which = shutil.which
    monkeypatch.setattr("alice.tools.github.shutil.which", lambda name: None if name == "gh" else which(name))
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def work(tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    w = tmp_path / "work"
    w.mkdir()
    git(w, "init", "-b", "main")
    (w / "a.txt").write_text("a\n", encoding="utf-8")
    git(w, "add", "a.txt")
    git(w, "commit", "-m", "ilk")
    git(w, "remote", "add", "origin", str(remote))
    git(w, "push", "-u", "origin", "main")
    return w


def ctx_for(cwd):
    return ToolContext(cwd=cwd, config=make_config({"brain": ["a:m"]}))


# ---------------------------------------------------------------------------------------------- audit
@needs_git
def test_audit_masks_and_flags_a_token_alone_in_the_remote_url(work):
    secret = "ghp_" + "K" * 36
    git(work, "remote", "add", "leaky", f"https://{secret}@github.com/o/r.git")
    out = Git().run(ctx_for(work), action="audit").text
    assert secret not in out and "https://***@github.com/o/r.git" in out
    assert "user:token is embedded" in out


@needs_git
def test_audit_does_not_flag_a_plain_user_name_in_the_url(work):
    git(work, "remote", "add", "named", "https://hayat@github.com/o/r.git")
    out = Git().run(ctx_for(work), action="audit").text
    assert "user:token is embedded" not in out and "https://***@github.com/o/r.git" in out


# ------------------------------------------------------------------------------------------- worktrees
@needs_git
def test_worktree_never_hands_back_a_look_alike_branch(work):
    git(work, "branch", "feat/x")
    git(work, "branch", "feat-x")
    first = ctx_for(work)
    Git().run(first, action="worktree", branch="feat/x")
    second = ctx_for(work)
    Git().run(second, action="worktree", branch="feat-x")
    assert first.cwd != second.cwd
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=second.cwd, capture_output=True, text=True)
    assert branch.stdout.strip() == "feat-x"
    again = ctx_for(work)
    Git().run(again, action="worktree", branch="feat-x")  # the second time: the same copy again
    assert again.cwd == second.cwd


@needs_git
def test_worktree_tracks_a_branch_that_is_only_on_origin(work, tmp_path):
    other = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "remote.git"), str(other))
    git(other, "switch", "-c", "uzak")
    git(other, "commit", "--allow-empty", "-m", "uzakta")
    git(other, "push", "-u", "origin", "uzak")
    git(work, "fetch", "origin")
    switched = []
    ctx = ctx_for(work)
    ctx.state["set_cwd"] = switched.append
    Git().run(ctx, action="worktree", branch="uzak")
    assert len(switched) == 1 and (switched[0] / ".git").exists()


# ------------------------------------------------------------------------------------- branches, switch
@needs_git
def test_list_branches_merges_local_and_remote_and_survives_a_slow_fetch(work, monkeypatch):
    git(work, "switch", "-c", "yerel")
    git(work, "commit", "--allow-empty", "-m", "yerel iş")
    import alice.tools.github as gh

    real = gh.run_git

    def slow(args, *a, **k):
        if args[0] == "fetch":
            raise ToolError("git fetch did not finish in 20 s")
        return real(args, *a, **k)

    monkeypatch.setattr(gh, "run_git", slow)
    rows = {r["name"]: r for r in list_branches(work, fetch=True)}
    assert rows["yerel"]["current"] and not rows["yerel"]["remote"] and rows["yerel"]["subject"] == "yerel iş"
    assert rows["main"]["remote"] is False  # on origin and local both


@needs_git
def test_switch_branch_explains_changes_in_the_way(work):
    git(work, "switch", "-c", "diger")
    (work / "a.txt").write_text("diğer\n", encoding="utf-8")
    git(work, "commit", "-am", "diğer")
    git(work, "switch", "main")
    (work / "a.txt").write_text("kaydedilmemiş\n", encoding="utf-8")
    with pytest.raises(ToolError, match="uncommitted changes would be overwritten"):
        switch_branch(work, "diger")
    with pytest.raises(ToolError, match="invalid branch name"):
        switch_branch(work, "origin/-x")
    assert switch_branch(work, "main") == "already on 'main'"


def test_parse_remote_and_protected_names():
    assert parse_remote("ssh://git@github.com/o/r.git/") == "o/r"
    assert parse_remote("https://x:t@github.com/o/o.github.io.git") == "o/o.github.io"
    assert parse_remote("https://gitlab.com/o/r") is None
    cfg = cfg_with(github={"protected_branches": ["Main", "release"]})
    assert protected("MAIN", cfg) and protected("trunk", cfg, default_branch="Trunk") and not protected("dev", cfg)


def test_github_repo_argument_must_look_like_owner_repo(tmp_path):
    with pytest.raises(ToolError, match="owner/repo"):
        GitHub()._repo(ctx_for(tmp_path), "sadece-isim")
    assert GitHub()._repo(ctx_for(tmp_path), "https://github.com/o/r.git") == "o/r"


# ------------------------------------------------------------------------------------------------ API
class FakeClient:
    def __init__(self, response=None, error=None):
        self.response, self.error = response, error

    def get(self, path, follow_redirects=False):
        if self.error:
            raise self.error
        return self.response

    def request(self, method, path, **kw):
        return self.get(path)


def test_api_text_reports_network_and_http_errors():
    with pytest.raises(ToolError, match="could not reach GitHub"):
        GitHubAPI("t", FakeClient(error=OSError("ağ yok"))).text("/logs")
    with pytest.raises(ToolError, match="GitHub 410: could not get the log"):
        GitHubAPI("t", FakeClient(NS(status_code=410, text=""))).text("/logs")
    assert GitHubAPI("t", FakeClient(NS(status_code=200, text="log"))).text("/logs") == "log"


def test_api_error_without_json_shows_the_raw_text():
    def bad_json():
        raise ValueError("not json")

    resp = NS(status_code=502, text="<html>bad gateway</html>", json=bad_json, content=b"x")
    with pytest.raises(ToolError, match="GitHub 502: <html>bad gateway</html>"):
        GitHubAPI("t", FakeClient(resp)).get("/x")
