"""Finished worktrees ALICE opened are removed; anything that could be lost keeps them."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import session
from alice import worktree_care as care
from alice.config import alice_home
from alice.tools.base import ToolError


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                       cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


def commit(tree: Path, name: str = "work.txt") -> str:
    (tree / name).write_text(name, encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", name)
    return git(tree, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    main = tmp_path / "repo"
    main.mkdir()
    git(main, "init", "-qb", "main")
    (main / ".gitignore").write_text(".env\n__pycache__/\n", encoding="utf-8")
    commit(main, "a.txt")
    git(main, "remote", "add", "origin", "https://github.com/o/r.git")
    return main


def open_tree(repo: Path, branch: str = "feat", where: Path | None = None, ours: bool = True) -> Path:
    path = where or repo.parent / f"wt-{branch}"
    git(repo, "worktree", "add", "-q", "-b", branch, str(path))
    if ours:
        care.record(path, "test")
    return path


class Hub:
    """The few answers of GitHub that are asked for. squash/merge commits don't matter: only the PR's head does."""

    def __init__(self, head: str = "", merged: bool = True, state: str = "closed", ancestor: bool = False):
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))
        self.pr = {"number": 7, "state": state, "merged_at": at if merged else None, "head": {"sha": head}}
        self.ancestor = ancestor
        self.asked: list[str] = []

    def get(self, path: str, **params):
        self.asked.append(path)
        if path == "/repos/o/r":
            return {"default_branch": "main"}
        if "/compare/" in path:
            return {"status": "ahead" if self.ancestor else "diverged"}
        return [self.pr]


def sweep(hub, **kw):
    kw.setdefault("idle", 0)
    kw.setdefault("again", 0)
    return care.sweep(SimpleNamespace(data=kw.pop("data", {})), api=hub, **kw)


def finished(repo: Path, **kw) -> tuple[Path, Hub]:
    tree = open_tree(repo, **kw)
    return tree, Hub(commit(tree))


def test_a_squash_merged_one_goes_and_its_branch_and_log_stay(repo):
    tree, hub = finished(repo)
    head = hub.pr["head"]["sha"]
    [line] = sweep(hub)
    assert not tree.exists() and "#7" in line
    assert git(repo, "rev-parse", "feat") == head
    [row] = care.removed()
    assert row["branch"] == "feat" and row["head"] == head and "worktree add" in row["reopen"]
    assert "cleaned up" in care.describe(SimpleNamespace(data={}), repo, api=hub)


def test_caches_do_not_keep_it(repo):
    tree, hub = finished(repo)
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "a.pyc").write_bytes(b"x")
    assert sweep(hub) and not tree.exists()


def test_a_merged_head_the_local_one_is_behind_of(repo):
    tree = open_tree(repo)
    commit(tree)
    assert sweep(Hub("f" * 40, ancestor=True)) and not tree.exists()


@pytest.mark.parametrize("name", ["new.txt", ".env", "data.db"])
def test_a_file_that_is_not_saved_keeps_it(repo, name):
    tree, hub = finished(repo)
    (tree / name).write_text("x", encoding="utf-8")
    assert sweep(hub) == [] and tree.exists()


def test_a_changed_file_keeps_it(repo):
    tree, hub = finished(repo)
    (tree / "work.txt").write_text("changed", encoding="utf-8")
    assert sweep(hub) == [] and tree.exists()


def test_a_commit_after_the_merge_keeps_it(repo):
    tree, hub = finished(repo)
    commit(tree, "later.txt")
    assert sweep(hub) == [] and tree.exists()


@pytest.mark.parametrize("hub", [{"merged": False}, {"state": "open", "merged": False}])
def test_a_pull_request_that_is_not_merged_keeps_it(repo, hub):
    tree = open_tree(repo)
    assert sweep(Hub(commit(tree), **hub)) == [] and tree.exists()


def test_a_new_one_without_commits_stays(repo):
    tree = open_tree(repo)
    hub = Hub("f" * 40, ancestor=True)  # the start is an ancestor of some merged head of this branch name
    assert sweep(hub) == [] and tree.exists()


def test_opened_on_an_open_pr_that_is_merged_later(repo):
    tree = open_tree(repo)
    assert sweep(Hub(git(tree, "rev-parse", "HEAD"))) and not tree.exists()


def test_opened_on_work_that_was_merged_before(repo):
    tree = open_tree(repo)
    hub = Hub(git(tree, "rev-parse", "HEAD"))
    hub.pr["merged_at"] = "2000-01-01T00:00:00Z"
    assert sweep(hub) == [] and tree.exists()


def test_no_network_keeps_it(repo):
    tree = open_tree(repo)
    commit(tree)

    class Offline:
        def get(self, *a, **k):
            raise ToolError("could not reach GitHub")

    assert sweep(Offline()) == [] and tree.exists()


def test_one_alice_did_not_open_stays_and_is_named(repo):
    tree, hub = finished(repo, ours=False)
    assert sweep(hub) == [] and tree.exists()
    assert "finished (PR #7" in care.describe(SimpleNamespace(data={}), repo, api=hub)


def test_somebody_elses_at_the_same_path_stays(repo):
    tree, hub = finished(repo)
    git(repo, "worktree", "remove", str(tree))
    git(repo, "worktree", "add", "-q", str(tree), "feat")
    assert sweep(hub) == [] and tree.exists()


def test_one_in_alices_folder_from_before_is_hers(repo):
    tree, hub = finished(repo, where=alice_home() / "worktrees" / "old", ours=False)
    assert sweep(hub) and not tree.exists()


def test_locked_stays(repo):
    tree, hub = finished(repo)
    git(repo, "worktree", "lock", str(tree))
    assert sweep(hub) == [] and tree.exists()


def test_the_main_copy_is_never_noted(repo):
    care.record(repo, "test")
    assert care._load() == {}


def test_a_running_agent_keeps_it(repo):
    tree, hub = finished(repo)
    with care.using(SimpleNamespace(ctx=SimpleNamespace(cwd=tree))):
        assert sweep(hub) == [] and tree.exists()
    assert sweep(hub) and not tree.exists()


def test_a_stamp_of_this_very_moment_does_not_keep_it_when_there_is_no_wait(repo):
    tree, hub = finished(repo)
    stamp = (care.admin_dir(tree) / care.MARK).stat().st_mtime
    assert sweep(hub, now=stamp - 2.4e-07, idle=1) == [] and tree.exists()
    assert sweep(hub, now=stamp - 2.4e-07) and not tree.exists()


def test_a_process_working_in_it_keeps_it(repo):
    tree, hub = finished(repo)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tree)
    try:
        assert sweep(hub) == [] and tree.exists()
    finally:
        proc.kill()
        proc.wait()


def test_one_just_used_waits(repo):
    tree, hub = finished(repo)
    assert sweep(hub, idle=3600) == [] and tree.exists()


def test_a_commit_left_on_a_detached_head_keeps_it(repo):
    tree, hub = finished(repo)
    git(tree, "checkout", "-q", "--detach")
    commit(tree, "lost.txt")
    git(tree, "checkout", "-q", "feat")
    assert sweep(hub) == [] and tree.exists()


def test_switched_off(repo):
    tree, hub = finished(repo)
    assert sweep(hub, data={"github": {"worktree_cleanup": False}}) == [] and tree.exists()


def test_a_chat_that_comes_back_gets_its_folder_and_it_goes_again(repo):
    tree, hub = finished(repo)
    session.save("s1", [{"role": "user", "content": "x"}], tree)
    sweep(hub)
    assert session.saved_cwd("s1") is None and not tree.exists()  # only looking creates nothing
    assert session.opened_cwd("s1") == tree and (tree / "work.txt").exists()
    hub.pr["merged_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))
    assert sweep(hub) and not tree.exists()


@pytest.mark.parametrize("command", ["git worktree add -q -b x ../beside",
                                     "cd {repo}; git worktree add -q -b x ../beside",
                                     "git -C '{repo}' worktree add -q -b x ../beside"])
def test_a_worktree_opened_in_the_shell_is_noted(repo, command):
    here = repo if command.startswith("git worktree") else repo.parent
    w = care.watch(command.format(repo=repo.as_posix()), here)
    git(repo, "worktree", "add", "-q", "-b", "x", "../beside")
    assert "git action=worktree" in care.noted(w)
    assert [Path(p).name for p in care._load()] == ["beside"]


def test_a_worktree_the_command_does_not_name_is_not_taken(repo):
    w = care.watch("git worktree add ../mine", repo)
    open_tree(repo, "theirs", ours=False)
    assert care.noted(w) == "" and care._load() == {}
