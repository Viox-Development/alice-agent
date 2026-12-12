"""Settings that run programs can also sit in config.worktree or in an included file. ALICE's git calls must override
them too, and the cached overrides must not go stale when an included file or a branch changes."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from alice import gitsafe

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(gitsafe, "_cache", {})


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    git(work, "commit", "-q", "--allow-empty", "-m", "start")
    return work


def test_a_filter_in_config_worktree_is_overridden(repo):
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "filter.y.clean", "evil-clean")
    git(repo, "config", "--worktree", "core.sshCommand", "evil-ssh")
    args = gitsafe.harden(["status"], repo)
    assert "filter.y.clean=" in args and "core.sshcommand=ssh" in args
    assert not any("evil" in a for a in args)


def test_a_filter_in_config_worktree_does_not_run(repo, tmp_path):
    hit = tmp_path / "filter-ran.txt"
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "filter.y.clean", f"sh -c 'echo x > \"{hit.as_posix()}\"; cat'")
    (repo / ".gitattributes").write_text("*.dat filter=y\n", encoding="utf-8")
    (repo / "a.dat").write_text("data\n", encoding="utf-8")
    subprocess.run(["git", *gitsafe.harden(["add", "a.dat"], repo)], cwd=repo, capture_output=True, check=True)
    assert not hit.exists()


def test_a_linked_worktrees_own_config_is_overridden(repo, tmp_path):
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(wt, "config", "--worktree", "filter.w.process", "evil-process")
    assert "filter.w.process=" in gitsafe.repo_overrides(wt)


def test_local_settings_are_still_read_with_several_worktrees(repo, tmp_path):
    git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "wt"))
    git(repo, "config", "credential.helper", "evil-helper")
    assert "credential.helper=" in gitsafe.repo_overrides(repo)


def test_an_included_file_changed_later_is_seen(repo):
    included = repo / ".git" / "extra.cfg"
    included.write_text("[user]\n\tname = x\n", encoding="utf-8")
    git(repo, "config", "include.path", "extra.cfg")
    assert not any(a.startswith("filter.") for a in gitsafe.repo_overrides(repo))
    included.write_text('[filter "z"]\n\tprocess = evil\n', encoding="utf-8")
    assert "filter.z.process=" in gitsafe.repo_overrides(repo)


def test_an_include_that_switches_on_with_a_branch_is_seen(repo):
    (repo / ".git" / "extra.cfg").write_text('[filter "z"]\n\tclean = evil\n', encoding="utf-8")
    git(repo, "config", "includeIf.onbranch:feature.path", "extra.cfg")
    assert not any(a.startswith("filter.") for a in gitsafe.repo_overrides(repo))
    git(repo, "checkout", "-q", "-b", "feature")
    assert "filter.z.clean=" in gitsafe.repo_overrides(repo)


def test_a_config_rewritten_within_the_same_clock_tick_is_seen(repo):
    cfg = repo / ".git" / "config"
    assert not any(a.startswith("core.askpass") for a in gitsafe.repo_overrides(repo))
    st = cfg.stat()
    git(repo, "config", "core.askpass", "evil")
    os.utime(cfg, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert "core.askpass=" in gitsafe.repo_overrides(repo)


def test_overrides_without_includes_are_still_cached(repo, monkeypatch):
    git(repo, "config", "core.gitproxy", "evil")
    first = gitsafe.repo_overrides(repo)
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: pytest.fail("config read again"))
    assert gitsafe.repo_overrides(repo) == first == ["-c", "core.gitproxy="]


def test_the_trace_covers_config_worktree(repo):
    git(repo, "config", "extensions.worktreeConfig", "true")
    before = gitsafe.snapshot(repo)
    git(repo, "config", "--worktree", "filter.y.clean", "evil-clean")
    changed = gitsafe.changes(before, gitsafe.snapshot(repo))
    assert [Path(p).name for p in changed] == ["config.worktree"]
