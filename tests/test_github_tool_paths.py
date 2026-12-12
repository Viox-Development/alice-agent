"""git/GitHub tool paths the other test files miss: the audit on a healthy repo and on a deleted upstream, token masking
in git output, failed switches and worktrees, branch listing order, and the GitHub action's argument checks."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from alice.tools import github as gh
from alice.tools.base import ToolContext, ToolError
from alice.tools.github import (Git, GitHub, GitHubAPI, _api, format_threads, list_branches, run_git, switch_branch)
from tests.conftest import make_config
from tests.test_github import fake_api, gh_ctx
from tests.test_github_edges import ctx_for, git, needs_git, quiet_env, work  # noqa: F401 (fixtures)


# ---------------------------------------------------------------------------------------------- audit
@needs_git
def test_audit_of_a_healthy_repo_reports_origin_reachable_and_no_problems(work):  # noqa: F811
    # `ls-remote --exit-code --refs origin HEAD` never matched (--refs hides HEAD), so every audit said origin was
    # unreachable, even right after a successful push.
    out = Git().run(ctx_for(work), action="audit").text
    assert "Remote reachability: OK" in out
    assert "can't be reached" not in out
    assert "No problems found." in out


@needs_git
def test_audit_reaches_an_empty_remote_too(tmp_path):
    remote = tmp_path / "empty.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    w = tmp_path / "w"
    w.mkdir()
    git(w, "init", "-b", "main")
    git(w, "remote", "add", "origin", str(remote))
    out = Git().run(ctx_for(w), action="audit").text
    assert "Remote reachability: OK" in out


@needs_git
def test_audit_flags_an_unreachable_origin(work, tmp_path):  # noqa: F811
    git(work, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    out = Git().run(ctx_for(work), action="audit").text
    assert "the remote (origin) can't be reached" in out and "No problems found." not in out


@needs_git
def test_audit_flags_a_branch_whose_upstream_was_deleted(work):  # noqa: F811
    git(work, "switch", "-c", "feature")
    git(work, "push", "-u", "origin", "feature")
    git(work, "switch", "main")
    git(work, "push", "origin", "--delete", "feature")
    git(work, "fetch", "--prune", "origin")
    out = Git().run(ctx_for(work), action="audit").text
    assert "upstream was deleted (': gone]')" in out


# ----------------------------------------------------------------------------------------------- run_git
@needs_git
def test_run_git_masks_the_token_in_its_output(tmp_path):
    secret = "ghp_" + "Q" * 36
    code, out = run_git(["check-ref-format", "--branch", secret], tmp_path, token=secret, check=False)
    assert code == 0 and secret not in out and "***" in out


@needs_git
def test_run_git_check_raises_with_the_masked_output(tmp_path):
    secret = "ghp_" + "R" * 36
    with pytest.raises(ToolError, match=r"git rev-parse --verify failed \(code \d+\)") as e:
        run_git(["rev-parse", "--verify", secret], tmp_path, token=secret)
    assert secret not in str(e.value)


def test_run_git_without_git_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(gh.shutil, "which", lambda name: None)
    with pytest.raises(ToolError, match="git is not installed"):
        run_git(["status"], tmp_path)


# ------------------------------------------------------------------------------------------- branches
def test_list_branches_skips_other_refs_and_marks_a_branch_that_is_also_local(monkeypatch, tmp_path):
    rows = "\n".join([
        "refs/remotes/origin/feat\t200\tnewer on origin",  # the remote one is newer: seen first
        "refs/heads/feat\t100\tlocal copy",
        "refs/tags/v1\t50\ta tag",  # not a branch
        "refs/remotes/origin/HEAD\t40\t",
        "refs/remotes/origin\t30\t",  # no branch name after the remote
    ])
    monkeypatch.setattr(gh, "repo_root", lambda cwd: tmp_path)
    monkeypatch.setattr(gh, "current_branch", lambda root: "main")
    monkeypatch.setattr(gh, "run_git", lambda args, cwd, token=None, **kw: (0, rows))
    out = list_branches(tmp_path)
    assert out == [{"name": "feat", "current": False, "remote": False, "subject": "newer on origin", "ts": 200}]


@needs_git
def test_switch_branch_reports_other_git_failures(work):  # noqa: F811
    git(work, "branch", "taken")
    with pytest.raises(ToolError, match="could not switch to 'taken'") as e:
        switch_branch(work, "taken", create=True)
    assert "uncommitted changes" not in str(e.value)


@needs_git
def test_worktree_reports_a_failed_git_worktree_add(work):  # noqa: F811
    from alice.config import alice_home

    target = alice_home() / "worktrees" / f"{work.name}-yeni"
    target.mkdir(parents=True)
    (target / "in-the-way.txt").write_text("x", encoding="utf-8")  # not empty, not a repo: git refuses it
    with pytest.raises(ToolError, match="could not open the working copy"):
        Git().run(ctx_for(work), action="worktree", branch="yeni", create=True)


# ------------------------------------------------------------------------------------------ PR comments
def test_format_threads_lists_comments_except_alices_own():
    data = {"threads": [], "reviews": [], "comments": [
        {"id": 7, "author": "ayse", "body": "Please  rename\nthis", "trusted": True},
        {"id": 8, "author": "alice", "body": f"done\n\n{gh.ALICE_MARK}", "trusted": True},
    ]}
    out = format_threads(data)
    assert "#7] ayse: Please rename this" in out
    assert "#8" not in out


# ------------------------------------------------------------------------------------------ GitHub action
def test_the_api_is_built_from_the_config_once_and_kept(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test0000")
    ctx = ToolContext(cwd=Path("."), config=make_config({"brain": ["a:m"]}))
    api = _api(ctx)
    assert isinstance(api, GitHubAPI) and api.token == "ghp_test0000"
    assert _api(ctx) is api and ctx.state["github_api"] is api


def test_actions_without_a_repo_need_a_github_working_folder(tmp_path):
    with pytest.raises(ToolError, match="not a GitHub repository"):
        GitHub().run(gh_ctx(fake_api({}), tmp_path), action="prs")


@needs_git
def test_actions_without_a_repo_use_origin(work):  # noqa: F811
    git(work, "remote", "set-url", "origin", "https://github.com/o/r.git")
    out = GitHub().run(gh_ctx(fake_api({("GET", "/repos/o/r/pulls"): []}), work), action="prs")
    assert out.text == "no PRs"


def test_pr_create_needs_a_title(tmp_path):
    with pytest.raises(ToolError, match="pr_create needs title"):
        GitHub().run(gh_ctx(fake_api({}), tmp_path), action="pr_create", repo="o/r")


@needs_git
def test_pr_create_pushes_the_branch_when_origin_is_the_repo(work, monkeypatch):  # noqa: F811
    git(work, "remote", "set-url", "origin", "https://github.com/o/r.git")
    git(work, "switch", "-c", "ozellik")
    real = gh.run_git
    pushes: list = []

    def fake_git(args, cwd, token=None, **kw):
        if args[0] == "push":  # no network: record the push instead
            pushes.append((args, token))
            return 0, ""
        return real(args, cwd, token, **kw)

    monkeypatch.setattr(gh, "run_git", fake_git)
    api = fake_api({("GET", "/repos/o/r"): {"default_branch": "main"},
                    ("POST", "/repos/o/r/pulls"): {"number": 3, "html_url": "https://github.com/o/r/pull/3"}})
    out = GitHub().run(gh_ctx(api, work), action="pr_create", repo="o/r", title="Yeni")
    assert pushes == [(["push", "-u", "origin", "ozellik"], "tok")]
    assert "PR #3 opened (ozellik -> main)" in out.text


def test_watch_without_git_installed_watches_without_a_local_folder(monkeypatch, tmp_path):
    from alice import prwatch

    seen = {}
    monkeypatch.setattr(prwatch, "watch", lambda repo, number, local, **kw: seen.update(local=local) or "watching")
    which = shutil.which
    monkeypatch.setattr(gh.shutil, "which", lambda name: None if name == "git" else which(name))
    out = GitHub().run(gh_ctx(fake_api({}), tmp_path), action="watch", repo="o/r", number=4)
    assert out.text == "watching" and seen["local"] == ""
