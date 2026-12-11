"""alice.gitsafe: finding the subcommand in harden, reading the repo's config, the overrides and their cache,
locating the git folder of a worktree, and the trace of .git/config and .git/hooks."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import gitsafe


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(gitsafe, "_cache", {})


def make_repo(root: Path, config: str = "[core]\n") -> Path:
    (root / ".git" / "hooks").mkdir(parents=True)
    (root / ".git" / "config").write_text(config, encoding="utf-8")
    return root


# harden


def test_harden_reads_the_repo_from_a_dash_c_path(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(gitsafe, "repo_overrides", lambda cwd: seen.append(cwd) or ["-c", "x.y="])
    args = gitsafe.harden(["-C", str(tmp_path), "status"])
    assert seen == [str(tmp_path)] and args[-5:] == ["-c", "x.y=", "-C", str(tmp_path), "status"]


def test_harden_prefers_the_given_folder_over_dash_c(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(gitsafe, "repo_overrides", lambda cwd: seen.append(cwd) or [])
    gitsafe.harden(["-C", "elsewhere", "status"], tmp_path)
    assert seen == [tmp_path]


def test_harden_ignores_a_trailing_dash_c_with_no_path(monkeypatch):
    seen = []
    monkeypatch.setattr(gitsafe, "repo_overrides", lambda cwd: seen.append(cwd) or [])
    gitsafe.harden(["status", "-C"])
    assert seen == [None]


def test_harden_skips_option_pairs_to_find_a_diff_command():
    args = gitsafe.harden(["-c", "color.ui=never", "--no-pager", "log", "-1"])
    assert args[-7:] == ["-c", "color.ui=never", "--no-pager", "log", "--no-ext-diff", "--no-textconv", "-1"]


@pytest.mark.parametrize("cmd", ["show", "diff", "log"])
def test_harden_turns_off_external_diff_for_every_diff_command(cmd):
    assert gitsafe.harden([cmd])[-3:] == [cmd, "--no-ext-diff", "--no-textconv"]


def test_harden_leaves_other_commands_and_bare_options_alone():
    assert gitsafe.harden(["commit", "-m", "diff"])[-3:] == ["commit", "-m", "diff"]
    assert gitsafe.harden(["--version"])[-1] == "--version"
    assert gitsafe.harden([])[-1] == "protocol.ext.allow=never"


def test_config_args_point_hooks_at_a_folder_inside_alice_home():
    args = gitsafe.config_args()
    assert args[1] == f"core.hooksPath={gitsafe.no_hooks_dir().as_posix()}"
    assert not gitsafe.no_hooks_dir().exists()


# _local_config and _global_helpers


def fake_run(monkeypatch, result=None, error=None, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        if error is not None:
            raise error
        return result(cmd) if callable(result) else result

    monkeypatch.setattr(gitsafe.subprocess, "run", run)


@pytest.mark.parametrize("error", [OSError("no git"), subprocess.TimeoutExpired("git", 10)])
def test_local_config_is_empty_when_git_cannot_run(monkeypatch, tmp_path, error):
    fake_run(monkeypatch, error=error)
    assert gitsafe._local_config(tmp_path) == []


def test_local_config_is_empty_outside_a_repo(monkeypatch, tmp_path):
    fake_run(monkeypatch, SimpleNamespace(returncode=128, stdout=b""))
    assert gitsafe._local_config(tmp_path) == []


def test_local_config_splits_keys_and_values(monkeypatch, tmp_path):
    calls = []
    out = b"Core.SSHCommand\nevil --opt=1\0user.name\nA\nB\0flag\0\0"
    fake_run(monkeypatch, SimpleNamespace(returncode=0, stdout=out), calls=calls)
    assert gitsafe._local_config(tmp_path) == [("core.sshcommand", "evil --opt=1"), ("user.name", "A\nB"), ("flag", "")]
    assert calls[0][:3] == ["git", "-C", str(tmp_path)] and "--includes" in calls[0] and "-z" in calls[0]


def test_global_helpers_list_system_helpers_first(monkeypatch):
    def result(cmd):
        return SimpleNamespace(stdout=b"manager\n\n" if "--system" in cmd else b"gh auth git-credential\n  \n")

    fake_run(monkeypatch, result)
    assert gitsafe._global_helpers() == ["manager", "gh auth git-credential"]


def test_global_helpers_are_empty_when_git_cannot_run(monkeypatch):
    fake_run(monkeypatch, error=OSError("no git"))
    assert gitsafe._global_helpers() == []


# repo_overrides


def test_overrides_reset_remote_programs(monkeypatch, tmp_path):
    make_repo(tmp_path)
    cfg = [("remote.origin.uploadpack", "evil"), ("remote.up.stream.receivepack", "evil")]
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: cfg)
    assert gitsafe.repo_overrides(tmp_path) == [
        "-c",
        "remote.origin.uploadpack=git-upload-pack",
        "-c",
        "remote.up.stream.receivepack=git-receive-pack",
    ]


def test_overrides_put_the_users_own_credential_helpers_back(monkeypatch, tmp_path):
    make_repo(tmp_path)
    cfg = [("credential.https://example.com.helper", "evil"), ("credential.helper", "evil")]
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: cfg)
    monkeypatch.setattr(gitsafe, "_global_helpers", lambda: ["manager", "gh"])
    assert gitsafe.repo_overrides(tmp_path) == [
        "-c",
        "credential.https://example.com.helper=",
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=manager",
        "-c",
        "credential.helper=gh",
    ]


def test_overrides_leave_unrelated_settings_and_drop_repeats(monkeypatch, tmp_path):
    make_repo(tmp_path)
    cfg = [("user.name", "A"), ("core.editor", "vim"), ("core.editor", "emacs"), ("merge.ours.driver", "x")]
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: cfg)
    assert gitsafe.repo_overrides(tmp_path) == ["-c", "core.editor=true", "-c", "merge.ours.driver="]


def test_overrides_are_cached_until_the_config_changes(monkeypatch, tmp_path):
    make_repo(tmp_path)
    reads = []
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: reads.append(cwd) or [("core.askpass", "evil")])
    first = gitsafe.repo_overrides(tmp_path)
    first.append("changed by the caller")
    assert gitsafe.repo_overrides(tmp_path) == ["-c", "core.askpass="] and len(reads) == 1
    cfg = tmp_path / ".git" / "config"
    st = cfg.stat()
    cfg.write_text("[core]\n\taskpass = evil\n", encoding="utf-8")
    os.utime(cfg, (st.st_atime, st.st_mtime + 5))
    gitsafe.repo_overrides(tmp_path)
    assert len(reads) == 2


def test_overrides_are_empty_when_the_repo_has_no_config(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: pytest.fail("config read"))
    assert gitsafe.repo_overrides(tmp_path) == []


def test_overrides_of_a_worktree_use_the_common_config(monkeypatch, tmp_path):
    common = make_repo(tmp_path / "main") / ".git"
    gd = common / "worktrees" / "wt"
    gd.mkdir(parents=True)
    (gd / "commondir").write_text("../..\n", encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gd}\n", encoding="utf-8")
    monkeypatch.setattr(gitsafe, "_local_config", lambda cwd: [("core.gitproxy", "evil")])
    assert gitsafe.repo_overrides(wt) == ["-c", "core.gitproxy="]
    assert list(gitsafe._cache) == [str(common.resolve() / "config")]


# _git_dirs


def test_git_dirs_search_parent_folders(tmp_path):
    make_repo(tmp_path)
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    assert gitsafe._git_dirs(sub) == [tmp_path.resolve() / ".git"]


def test_git_dirs_of_a_worktree_with_relative_paths(tmp_path):
    common = make_repo(tmp_path / "main") / ".git"
    gd = common / "worktrees" / "wt"
    gd.mkdir(parents=True)
    (gd / "commondir").write_text("../..", encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../main/.git/worktrees/wt\n", encoding="utf-8")
    dirs = gitsafe._git_dirs(wt)
    assert dirs[0] == wt.resolve() / "../main/.git/worktrees/wt" and dirs[1] == common.resolve()


def test_git_dirs_with_an_absolute_commondir(tmp_path):
    common = make_repo(tmp_path / "main") / ".git"
    gd = tmp_path / "gd"
    gd.mkdir()
    (gd / "commondir").write_text(str(common), encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gd}", encoding="utf-8")
    assert gitsafe._git_dirs(wt) == [gd, common.resolve()]


def test_git_dirs_of_a_gitdir_file_without_commondir(tmp_path):
    gd = tmp_path / "separate"
    gd.mkdir()
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gd}", encoding="utf-8")
    assert gitsafe._git_dirs(wt) == [gd]


def test_git_dirs_reject_a_git_file_that_is_not_a_pointer(tmp_path):
    (tmp_path / ".git").write_text("hello\n", encoding="utf-8")
    assert gitsafe._git_dirs(tmp_path) == []


def test_git_dirs_when_the_git_file_cannot_be_read(monkeypatch, tmp_path):
    (tmp_path / ".git").write_text("gitdir: x", encoding="utf-8")
    real = Path.read_text

    def read_text(self, *a, **k):
        if self.name == ".git":
            raise PermissionError("denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert gitsafe._git_dirs(tmp_path) == []


def test_git_dirs_when_the_folder_cannot_be_resolved(monkeypatch, tmp_path):
    def resolve(self, *a, **k):
        raise OSError("loop")

    monkeypatch.setattr(Path, "resolve", resolve)
    assert gitsafe._git_dirs(tmp_path) == []


# trace


def test_digest_of_a_missing_file_is_a_question_mark(tmp_path):
    assert gitsafe._digest(tmp_path / "missing") == "?"


def test_snapshot_still_traces_config_when_hooks_cannot_be_listed(monkeypatch, tmp_path):
    make_repo(tmp_path)
    (tmp_path / ".git" / "hooks" / "pre-commit").write_text("x", encoding="utf-8")
    real = Path.iterdir

    def iterdir(self):
        if self.name == "hooks":
            raise PermissionError("denied")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    snap = gitsafe.snapshot(tmp_path)
    assert list(snap) == [str(tmp_path.resolve() / ".git" / "config")]


def test_snapshot_skips_folders_inside_hooks(tmp_path):
    make_repo(tmp_path)
    (tmp_path / ".git" / "hooks" / "sub").mkdir()
    (tmp_path / ".git" / "hooks" / "post-merge").write_text("x", encoding="utf-8")
    assert sorted(Path(p).name for p in gitsafe.snapshot(tmp_path)) == ["config", "post-merge"]


def test_snapshot_of_a_worktree_traces_both_git_folders(tmp_path):
    common = make_repo(tmp_path / "main") / ".git"
    gd = common / "worktrees" / "wt"
    gd.mkdir(parents=True)
    (gd / "commondir").write_text("../..", encoding="utf-8")
    (gd / "config").write_text("[core]\n", encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gd}", encoding="utf-8")
    assert set(gitsafe.snapshot(wt)) == {str(gd / "config"), str(common.resolve() / "config")}


def test_changes_list_added_removed_and_edited_files_in_order():
    assert gitsafe.changes({"b": "1", "c": "1"}, {"a": "1", "b": "2", "c": "1"}) == ["a", "b"]
    assert gitsafe.changes({"x": "1"}, {}) == ["x"]


def test_warning_names_at_most_eight_files():
    names = [f"hook{n}" for n in range(10)]
    text = gitsafe.warning(names)
    assert "hook7 ..." in text and "hook8" not in text
    eight = gitsafe.warning(names[:8])
    assert "hook0, hook1, hook2, hook3, hook4, hook5, hook6, hook7. " in eight and " ..." not in eight
