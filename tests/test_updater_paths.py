"""Updater paths the git-repo tests in test_updater.py don't reach: git and network failures, the lock between
processes, the Windows Git install, rollback and restart. Everything here runs on fakes, with no git or network."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

from alice import updater

# conftest stubs install_deps for every test so nothing runs pip; these tests check the real one on a fake pip.
REAL_INSTALL_DEPS = updater.install_deps


class FakeGit:
    """Stands in for updater._git: answers by the git subcommand, records every call."""

    def __init__(self, **answers):
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, args, cwd, timeout=30.0):
        self.calls.append(list(args))
        answer = self.answers.get(args[0].replace("-", "_"), (0, ""))
        return answer(args) if callable(answer) else answer


@pytest.fixture
def fake_git(monkeypatch):
    def install(**answers):
        g = FakeGit(**answers)
        monkeypatch.setattr(updater, "_git", g)
        return g

    return install


def info(**kw) -> updater.UpdateInfo:
    base = {"repo": Path("/repo"), "local": "a" * 40, "remote": "b" * 40}
    return updater.UpdateInfo(**{**base, **kw})


# --------------------------------------------------------------------------------- git helpers
def test_auth_env_caches_token_and_survives_unreadable_config(monkeypatch):
    import alice.config
    import alice.tools.github as gh

    monkeypatch.setattr(updater, "_token_cache", [])
    seen = []
    monkeypatch.setattr(alice.config, "load_config", lambda: (_ for _ in ()).throw(ValueError("bozuk")))
    monkeypatch.setattr(gh, "github_token", lambda cfg: seen.append(cfg) or "tok")
    monkeypatch.setattr(gh, "git_env", lambda token: {"GIT_CONFIG_COUNT": "1", "PATH": "/x", "HOME": "/h"})
    assert updater._auth_env() == {"GIT_CONFIG_COUNT": "1"}
    assert updater._auth_env() == {"GIT_CONFIG_COUNT": "1"}
    assert seen == [None]  # config could not be read, and the second call came from the cache


def test_auth_env_without_token_or_module_is_empty(monkeypatch):
    import alice.tools.github as gh

    monkeypatch.setattr(updater, "_token_cache", [])
    monkeypatch.setattr(gh, "github_token", lambda cfg: "")
    assert updater._auth_env() == {}
    monkeypatch.setattr(updater, "_token_cache", [])
    monkeypatch.setattr(gh, "github_token", lambda cfg: (_ for _ in ()).throw(RuntimeError("yok")))
    assert updater._auth_env() == {}


def test_git_uses_alice_key_only_for_network_commands(monkeypatch):
    runs = []
    monkeypatch.setattr(updater, "_auth_env", lambda: {"ALICE_TEST_KEY": "1"})
    monkeypatch.setattr(
        updater,
        "_git_run",
        lambda args, cwd, timeout, env: runs.append((args[0], "ALICE_TEST_KEY" in env)) or (0, "ok"),
    )
    assert updater._git(["status"], Path(".")) == (0, "ok")
    assert updater._git(["fetch", "origin"], Path(".")) == (0, "ok")
    assert runs == [("status", False), ("fetch", True)]


def test_git_does_not_retry_on_a_plain_network_error(monkeypatch):
    runs = []
    monkeypatch.setattr(updater, "_auth_env", lambda: {"GIT_CONFIG_COUNT": "1"})
    monkeypatch.setattr(
        updater, "_git_run", lambda args, cwd, timeout, env: runs.append(env) or (128, "could not resolve host")
    )
    assert updater._git(["ls-remote", "origin"], Path(".")) == (128, "could not resolve host")
    assert len(runs) == 1


def test_git_run_reports_missing_git_timeouts_and_os_errors(monkeypatch):
    def raiser(exc):
        def run(*a, **k):
            raise exc

        return run

    monkeypatch.setattr(updater, "git_exe", lambda: None)
    monkeypatch.setattr(updater.subprocess, "run", raiser(FileNotFoundError()))
    assert updater._git_run(["status"], Path("."), 5, {})[0] == 127
    monkeypatch.setattr(updater.subprocess, "run", raiser(subprocess.TimeoutExpired("git", 5)))
    code, out = updater._git_run(["fetch"], Path("."), 5, {})
    assert code == 124 and "fetch" in out
    monkeypatch.setattr(updater.subprocess, "run", raiser(PermissionError("erişim yok")))
    assert updater._git_run(["status"], Path("."), 5, {}) == (1, "erişim yok")
    monkeypatch.setattr(
        updater.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="out\n", stderr="warn")
    )
    assert updater._git_run(["status"], Path("."), 5, {}) == (0, "out\nwarn")


def test_git_exe_finds_git_in_known_windows_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "WINDOWS", True)
    monkeypatch.setattr(updater.shutil, "which", lambda name: None)
    for env in ("LOCALAPPDATA", "ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        monkeypatch.delenv(env, raising=False)
    assert updater.git_exe() is None
    pf = tmp_path / "pf"
    exe = pf / "Git" / "bin" / "git.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))  # exists in env, no Git inside
    monkeypatch.setenv("ProgramFiles", str(pf))
    assert updater.git_exe() == str(exe)
    user = tmp_path / "local" / "Programs" / "Git" / "cmd" / "git.exe"
    user.parent.mkdir(parents=True)
    user.write_text("", encoding="utf-8")
    assert updater.git_exe() == str(user)  # the per-user install is looked at first


def test_install_git_swallows_winget_failures(monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        raise subprocess.TimeoutExpired(args, 900)

    monkeypatch.setattr(updater.subprocess, "run", run)
    updater._install_git("winget.exe")
    assert calls[0][:5] == ["winget.exe", "install", "-e", "--id", "Git.Git"]
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("yok")))
    updater._install_git("winget.exe")


@pytest.fixture
def windows_without_git(monkeypatch):
    monkeypatch.setattr(updater, "WINDOWS", True)
    monkeypatch.setattr(updater, "_git_install", None)
    found = {"git": None}
    monkeypatch.setattr(updater, "git_exe", lambda: found["git"])
    monkeypatch.setattr(updater.shutil, "which", lambda name: "winget.exe" if name == "winget" else None)
    return found


def test_ensure_git_off_windows_only_looks(monkeypatch):
    monkeypatch.setattr(updater, "WINDOWS", False)
    monkeypatch.setattr(updater, "git_exe", lambda: None)
    monkeypatch.setattr(updater, "_install_git", lambda w: pytest.fail("Windows dışında kurulmaz"))
    assert updater.ensure_git() is None


def test_ensure_git_installs_in_background_once_a_day(monkeypatch, windows_without_git):
    started = threading.Event()
    release = threading.Event()

    def install(winget):
        started.set()
        release.wait(5)
        windows_without_git["git"] = "C:/Git/cmd/git.exe"

    monkeypatch.setattr(updater, "_install_git", install)
    assert updater.ensure_git() is None
    assert started.wait(5) and updater.git_installing()
    assert updater.read_state()["git_install_tried"] > 0
    assert updater.ensure_git() is None  # already installing: no second thread
    release.set()
    updater._git_install.join(5)
    assert not updater.git_installing()
    assert updater.ensure_git() == "C:/Git/cmd/git.exe"


def test_ensure_git_waits_when_asked(monkeypatch, windows_without_git):
    monkeypatch.setattr(updater, "_install_git", lambda w: windows_without_git.__setitem__("git", "git.exe"))
    assert updater.ensure_git(wait=True) == "git.exe"


def test_ensure_git_skips_without_winget_or_after_recent_try(monkeypatch, windows_without_git):
    monkeypatch.setattr(updater, "_install_git", lambda w: pytest.fail("kurulum denenmemeli"))
    updater.write_state(git_install_tried=updater.time.time())
    assert updater.ensure_git() is None
    monkeypatch.setattr(updater.shutil, "which", lambda name: None)
    updater.write_state(git_install_tried=0)
    assert updater.ensure_git() is None


# --------------------------------------------------------------------------------- finding the repo
@pytest.fixture
def fake_install(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "alice").mkdir(parents=True)
    monkeypatch.setattr(updater, "__file__", str(root / "alice" / "updater.py"))
    return root


def test_repo_dir_needs_git_folder_and_alice_package(fake_install, fake_git):
    assert updater.repo_dir() is None
    (fake_install / ".git").mkdir()
    fake_git(rev_parse=(128, "fatal"))
    assert updater.repo_dir() is None
    other = fake_install.parent / "other"
    other.mkdir()
    fake_git(rev_parse=(0, f"{other}\n"))
    assert updater.repo_dir() is None  # the top level is not ALICE
    (fake_install / "alice" / "__init__.py").write_text("", encoding="utf-8")
    fake_git(rev_parse=(0, ""))
    assert updater.repo_dir() == fake_install


def test_install_root_needs_package_and_pyproject(fake_install):
    (fake_install / "alice" / "__init__.py").write_text("", encoding="utf-8")
    assert updater.install_root() is None
    (fake_install / "pyproject.toml").write_text("", encoding="utf-8")
    assert updater.install_root() == fake_install


def test_bootstrap_without_build_file_does_nothing(tmp_path, fake_git):
    g = fake_git()
    assert updater.bootstrap_repo(tmp_path) == (None, "")
    (tmp_path / updater.BUILD_FILE).write_text("  \n", encoding="utf-8")
    assert updater.bootstrap_repo(tmp_path) == (None, "")
    assert g.calls == []


def test_bootstrap_on_windows_keeps_crlf_files_clean(monkeypatch, tmp_path, fake_git):
    monkeypatch.setattr(updater, "WINDOWS", True)
    monkeypatch.setattr(updater, "repo_dir", lambda: tmp_path)
    (tmp_path / updater.BUILD_FILE).write_text("abc123\n", encoding="utf-8")
    g = fake_git()
    assert updater.bootstrap_repo(tmp_path, "dev") == (tmp_path, "")
    assert g.calls[1] == ["config", "core.autocrlf", "true"]
    assert ["symbolic-ref", "HEAD", "refs/heads/dev"] in g.calls
    assert ["fetch", "--depth", "1", "origin", "abc123"] in g.calls


@pytest.fixture
def no_repo(monkeypatch, tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    monkeypatch.setattr(updater, "install_root", lambda: root)
    monkeypatch.setattr(updater, "ensure_git", lambda: "git")
    return root


def test_find_repo_uses_repo_another_process_just_made(monkeypatch, no_repo):
    answers = iter([None, no_repo])
    monkeypatch.setattr(updater, "repo_dir", lambda: next(answers))
    monkeypatch.setattr(updater, "bootstrap_repo", lambda *a: pytest.fail("tekrar kurulmamalı"))
    assert updater._find_repo() == (no_repo, "")


def test_find_repo_does_not_touch_an_unreadable_git_folder(monkeypatch, no_repo):
    (no_repo / ".git").mkdir()
    monkeypatch.setattr(updater, "repo_dir", lambda: None)
    monkeypatch.setattr(updater, "bootstrap_repo", lambda *a: pytest.fail(".git silinip yeniden kurulmamalı"))
    repo, why = updater._find_repo()
    assert repo is None and str(no_repo) in why
    assert (no_repo / ".git").is_dir()


def test_find_repo_without_build_file_says_how_to_install(monkeypatch, no_repo):
    monkeypatch.setattr(updater, "repo_dir", lambda: None)
    monkeypatch.setattr(updater, "bootstrap_repo", lambda *a: (None, ""))
    repo, why = updater._find_repo()
    assert repo is None and "ALICE-Setup.exe" in why


def test_find_repo_waits_while_another_process_updates(monkeypatch, no_repo):
    monkeypatch.setattr(updater, "repo_dir", lambda: None)
    with updater.update_lock():
        repo, why = updater._find_repo()
    assert repo is None and why


# --------------------------------------------------------------------------------- remote refs
def test_remote_head_errors(fake_git):
    fake_git(ls_remote=(128, "fatal: x\nfatal: repository not found\n"))
    assert updater.remote_head(Path("."), "main") == ("", "fatal: repository not found")
    fake_git(ls_remote=(2, ""))
    sha, err = updater.remote_head(Path("."), "main")
    assert sha == "" and err
    fake_git(ls_remote=(0, "abc\trefs/heads/other\n"))
    sha, err = updater.remote_head(Path("."), "main")
    assert sha == "" and "main" in err


def test_latest_release_picks_highest_version_and_peeled_commit(fake_git):
    fake_git(
        ls_remote=(
            0,
            "\n".join(
                [
                    "garbage line here",
                    "a1\trefs/tags/v1.9.0",
                    "a2\trefs/tags/v1.10.0",
                    "c2\trefs/tags/v1.10.0^{}",
                    "a3\trefs/tags/v2.0.0-rc1",
                    "a4\trefs/tags/vnext",
                ]
            ),
        )
    )
    assert updater.latest_release(Path(".")) == ("c2", "v1.10.0", "")


def test_latest_release_peeled_line_wins_whatever_the_order(fake_git):
    fake_git(ls_remote=(0, "c1\trefs/tags/v1.0.0^{}\na1\trefs/tags/v1.0.0\n"))
    assert updater.latest_release(Path(".")) == ("c1", "v1.0.0", "")


def test_latest_release_errors(fake_git):
    fake_git(ls_remote=(128, "fatal: no access\n"))
    assert updater.latest_release(Path(".")) == ("", "", "fatal: no access")
    fake_git(ls_remote=(1, ""))
    assert updater.latest_release(Path("."))[2]
    fake_git(ls_remote=(0, "a1\trefs/tags/beta\n"))
    sha, tag, err = updater.latest_release(Path("."))
    assert sha == tag == "" and err


# --------------------------------------------------------------------------------- GitHub API
def test_api_returns_none_on_http_error_or_exception(monkeypatch):
    import httpx

    resp = types.SimpleNamespace(status_code=404, json=lambda: {"x": 1})
    seen = {}
    monkeypatch.setattr(httpx, "get", lambda url, **kw: seen.update(url=url, **kw) or resp)
    assert updater._api("/repos/x") is None
    assert seen["url"] == updater.API + "/repos/x" and seen["follow_redirects"] is True
    resp.status_code = 200
    assert updater._api("/repos/x") == {"x": 1}
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("yok")))
    assert updater._api("/repos/x") is None


def test_commit_log_newest_first_first_line_only(monkeypatch):
    commits = [{"commit": {"message": f"commit {i}\n\ngövde"}} for i in range(25)]
    commits.insert(3, {"commit": {"message": "  "}})
    commits.append({"commit": {"message": "x" * 200}})
    monkeypatch.setattr(updater, "_api", lambda path, timeout=8.0: {"commits": commits})
    log = updater.commit_log("a", "b")
    assert log[0] == "x" * 120 and log[1] == "commit 24"
    assert len(log) == 20 and "" not in log
    monkeypatch.setattr(updater, "_api", lambda *a, **k: ["liste"])
    assert updater.commit_log("a", "b") == []


@pytest.mark.parametrize(
    ("status", "runs", "want"),
    [
        ({"statuses": [{}], "state": "failure"}, None, "red"),
        ({"statuses": [{}], "state": "error"}, None, "red"),
        ({"statuses": [{}], "state": "pending"}, None, "pending"),
        ({"statuses": [{}], "state": "success"}, {"check_runs": [{"status": "queued"}]}, "pending"),
        (
            {"statuses": [{}], "state": "success"},
            {"check_runs": [{"status": "completed", "conclusion": "timed_out"}]},
            "red",
        ),
        (
            {"statuses": [], "state": "pending"},
            {"check_runs": [{"status": "completed", "conclusion": "skipped"}]},
            "green",
        ),
    ],
)
def test_ci_state(monkeypatch, status, runs, want):
    monkeypatch.setattr(updater, "_api", lambda path, timeout=8.0: status if path.endswith("/status") else runs)
    assert updater.ci_state("abc") == want


REQUIRED = ["lint", "test (ubuntu-latest, py3.13)", "test (windows-latest, py3.12)", "cla"]
MAC, PART = "test (macos-latest, py3.12)", "test (macos-latest, py3.12, part 1/2)"
PASSED = {"lint": "success", "test (ubuntu-latest, py3.13)": "success", "test (windows-latest, py3.12)": "success"}


@pytest.mark.parametrize(
    ("system", "checks", "want"),
    [
        # No Mac was free (#1773): the part is cancelled or waits, the check over the parts fails or is not there yet
        ("win32", {**PASSED, PART: "cancelled", MAC: "failure"}, "green"),
        ("darwin", {**PASSED, PART: "cancelled", MAC: "failure"}, "green"),
        ("win32", {**PASSED, PART: None}, "green"),
        # A Mac was there and tests failed on it: that is about a Mac only
        ("win32", {**PASSED, PART: "failure", MAC: "failure"}, "green"),
        ("darwin", {**PASSED, PART: "failure", MAC: "failure"}, "red"),
        # What main requires holds the update back everywhere, whatever the rest says
        *[(system, {**PASSED, name: how, PART: None}, "red") for system in ("win32", "linux", "darwin")
          for name in PASSED for how in ("failure", "timed_out", "cancelled")],
        ("win32", {**PASSED, "test (windows-latest, py3.12)": None}, "pending"),
        ("win32", {**PASSED, "lint": "failure", "test (windows-latest, py3.12)": None}, "red"),
        # Right after the commit its tests aren't in the list yet
        ("win32", {"settle": None, "CodeQL": "success"}, "pending"),
        # A commit that has none of them is judged by all it has
        ("win32", {"build": "failure"}, "red"),
        ("win32", {"build": "success", MAC: "failure"}, "green"),
    ],
)
def test_ci_goes_by_what_main_requires(monkeypatch, system, checks, want):
    runs = [{"name": n, "status": "completed" if how else "queued", "conclusion": how} for n, how in checks.items()]

    def api(path, timeout=8.0):
        if path.endswith("/branches/main"):
            return {"protection": {"enabled": True, "required_status_checks": {"contexts": REQUIRED}}}
        return {"statuses": []} if path.endswith("/status") else {"check_runs": runs}

    monkeypatch.setattr(updater, "_api", api)
    monkeypatch.setattr(updater.sys, "platform", system)
    assert updater.ci_state("abc") == want


def test_ci_without_the_list_of_required_checks_still_stops_at_a_failure(monkeypatch):
    checks = {**PASSED, PART: "cancelled", MAC: "failure"}

    def api(path, timeout=8.0):
        if "/branches/" in path:
            return None
        return {"statuses": []} if path.endswith("/status") else {
            "check_runs": [{"name": n, "status": "completed", "conclusion": how} for n, how in checks.items()]}

    monkeypatch.setattr(updater, "_api", api)
    monkeypatch.setattr(updater.sys, "platform", "win32")
    assert updater.ci_state("abc") == "green"
    checks["test (windows-latest, py3.12)"] = "failure"
    assert updater.ci_state("abc") == "red"


def test_ci_state_without_sha_is_unknown(monkeypatch):
    monkeypatch.setattr(updater, "_api", lambda *a, **k: pytest.fail("sha yokken istek atılmamalı"))
    assert updater.ci_state("") == "unknown"


# --------------------------------------------------------------------------------- status and state
def test_update_info_dict_and_blocks(monkeypatch):
    i = info(on="feature", running="c" * 40)
    d = i.as_dict()
    assert d["available"] and d["off_branch"] and d["stale"] and d["local"] == "a" * 7
    assert "feature" in i.blocked and not i.can_auto
    assert info(bad=True).blocked
    assert info(dirty=True).blocked
    assert info(ci="red").blocked and info(ci="pending").blocked
    assert info(ahead=True).blocked == "" and not info(ahead=True).available
    assert info(on="HEAD").can_auto


def test_hand_pulled_only_when_alice_did_not_pull_it():
    i = info(running="c" * 40)
    assert i.hand_pulled
    updater.write_state(update_to="a" * 40)
    assert not i.hand_pulled


def test_read_state_ignores_non_dict_json():
    updater._state_path().parent.mkdir(parents=True, exist_ok=True)
    updater._state_path().write_text("[1, 2]", encoding="utf-8")
    assert updater.read_state() == {}


def test_write_state_retries_while_file_is_busy(monkeypatch):
    real = os.replace
    tries = []

    def busy_once(src, dst):
        tries.append(src)
        if len(tries) == 1:
            raise PermissionError("okunuyor")
        real(src, dst)

    monkeypatch.setattr(updater.os, "replace", busy_once)
    monkeypatch.setattr(updater.time, "sleep", lambda s: None)
    updater.write_state(x=1)
    assert updater.read_state() == {"x": 1} and len(tries) == 2


def test_write_state_gives_up_cleanly_when_file_stays_busy(monkeypatch):
    updater.write_state(x=1)
    monkeypatch.setattr(updater.os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError("kilitli")))
    monkeypatch.setattr(updater.time, "sleep", lambda s: None)
    updater.write_state(x=2)
    assert updater.read_state() == {"x": 1}
    assert [p.name for p in updater._state_path().parent.iterdir() if p.name.endswith(".tmp")] == []



def test_write_state_leaves_a_temp_file_it_cannot_remove(monkeypatch):
    """When the replace fails and the leftover temp file can't be removed either, the write still ends quietly: the
    old state stays, and a stray .tmp next to it is harmless."""
    updater.write_state(x=1)
    monkeypatch.setattr(updater.os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError("kilitli")))
    monkeypatch.setattr(updater.time, "sleep", lambda s: None)
    real_unlink = Path.unlink

    def stuck(self, missing_ok=False):
        if self.name.endswith(".tmp"):
            raise PermissionError("in use")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", stuck)
    updater.write_state(x=2)  # does not raise
    assert updater.read_state() == {"x": 1}
    assert len([p for p in updater._state_path().parent.iterdir() if p.name.endswith(".tmp")]) == 1

def test_mark_running_remembers_start_commit(monkeypatch):
    monkeypatch.setattr(updater, "_RUNNING", None)
    monkeypatch.setattr(updater, "repo_dir", lambda: None)
    assert updater.mark_running() == "" and updater._RUNNING == ""
    monkeypatch.setattr(updater, "_RUNNING", None)
    monkeypatch.setattr(updater, "repo_dir", lambda: Path("/repo"))
    monkeypatch.setattr(updater, "local_commit", lambda repo: "abc")
    assert updater.mark_running() == "abc"
    monkeypatch.setattr(updater, "local_commit", lambda repo: pytest.fail("ikinci kez okunmamalı"))
    assert updater.mark_running() == "abc" and updater._RUNNING == "abc"


# --------------------------------------------------------------------------------- lock and app marker
def fake_psutil(monkeypatch, alive=(), cmdline=None):
    mod = types.SimpleNamespace(
        pid_exists=lambda pid: pid in alive, Process=lambda pid: types.SimpleNamespace(cmdline=lambda: cmdline or [])
    )
    monkeypatch.setitem(sys.modules, "psutil", mod)


def test_holder_alive(monkeypatch, tmp_path):
    p = tmp_path / "lock"
    p.write_text("yazılıyor", encoding="utf-8")
    assert updater._holder_alive(p)  # unreadable: only its age decides
    p.write_text(str(os.getpid()), encoding="utf-8")
    assert updater._holder_alive(p)
    p.write_text("424242", encoding="utf-8")
    fake_psutil(monkeypatch, alive=())
    assert not updater._holder_alive(p)
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert updater._holder_alive(p)  # without psutil it counts as alive


def test_update_lock_is_exclusive_and_released():
    with updater.update_lock():
        assert updater._lock_path().read_text(encoding="utf-8") == str(os.getpid())
        with pytest.raises(updater.UpdateBusy), updater.update_lock():
            pass
    assert not updater._lock_path().exists()
    lock = updater.update_lock()
    lock.__exit__(None, None, None)  # releasing a lock that is already gone is fine


def test_update_lock_takes_over_from_dead_or_stale_holder(monkeypatch):
    p = updater._lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("424242", encoding="utf-8")
    fake_psutil(monkeypatch, alive=())
    with updater.update_lock():
        pass
    fake_psutil(monkeypatch, alive=(424242,))
    p.write_text("424242", encoding="utf-8")
    old = updater.time.time() - updater.LOCK_STALE - 10
    os.utime(p, (old, old))
    with updater.update_lock():
        pass
    p.write_text("424242", encoding="utf-8")
    with pytest.raises(updater.UpdateBusy), updater.update_lock():
        pass


def test_app_marker_lifecycle(monkeypatch):
    assert not updater.app_running()
    updater.mark_app()
    fake_psutil(monkeypatch, alive=(os.getpid(),), cmdline=["python", "-m", "alice", "app"])
    assert not updater.app_running()  # our own marker: this process serves the app and does the update (#1263)
    other = os.getpid() + 1
    updater._app_pid_path().write_text(str(other), encoding="utf-8")  # an app in another process
    fake_psutil(monkeypatch, alive=(other,), cmdline=["python", "-m", "alice", "app"])
    assert updater.app_running()
    fake_psutil(monkeypatch, alive=(other,), cmdline=["pythonw", "-m", "alice", "core", "run", "--tray"])
    assert updater.app_running()  # the app served inside another core
    fake_psutil(monkeypatch, alive=(other,), cmdline=["python", "baska.py"])
    assert not updater.app_running()  # the pid now belongs to another program
    fake_psutil(monkeypatch, alive=())
    assert not updater.app_running()
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert updater.app_running()  # unsure: counted as open
    updater.clear_app()
    assert updater._app_pid_path().exists()  # not ours: left alone
    updater.mark_app()
    updater.clear_app()
    assert not updater._app_pid_path().exists()


def test_clear_app_leaves_another_process_marker():
    updater.clear_app()  # no marker yet: nothing to do
    updater._app_pid_path().parent.mkdir(parents=True, exist_ok=True)
    updater._app_pid_path().write_text("424242", encoding="utf-8")
    updater.clear_app()
    assert updater._app_pid_path().exists()


def test_mark_app_ignores_unwritable_home(monkeypatch, tmp_path):
    blocker = tmp_path / "dosya"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(updater, "_app_pid_path", lambda: blocker / "app.pid")
    updater.mark_app()


# --------------------------------------------------------------------------------- announcements
def test_consume_announcement_once_per_consumer(monkeypatch):
    assert updater.consume_announcement("app") is None
    updater.write_state(last_update=updater.time.time(), update_from="a", update_to="b", changes=["fix"])
    assert updater.consume_announcement("app") == {"from": "a", "to": "b", "changes": ["fix"]}
    assert updater.consume_announcement("app") is None
    assert updater.consume_announcement("core") is not None


def test_consume_announcement_skips_old_updates():
    updater.write_state(last_update=updater.time.time() - 8 * 86400)
    assert updater.consume_announcement("app") is None


def test_consume_rollback_once_and_not_when_old():
    assert updater.consume_rollback("app") is None
    updater.write_state(rollback={"from": "b", "to": "a", "ts": updater.time.time()})
    assert updater.consume_rollback("app")["from"] == "b"
    assert updater.consume_rollback("app") is None
    assert updater.consume_rollback("core") is not None
    updater.write_state(rollback={"from": "b", "to": "a", "ts": 1.0})
    assert updater.consume_rollback("app") is None


def test_local_log_failure_is_empty(fake_git):
    fake_git(log=(128, "fatal"))
    assert updater.local_log(Path("."), "a", "b") == []


# --------------------------------------------------------------------------------- dependencies
def test_installed_extras_skips_missing_and_broken(monkeypatch):
    import importlib.util

    def spec(name):
        if name == "kirik":
            raise ValueError("bozuk paket")
        return object() if name == "var" else None

    monkeypatch.setattr(updater, "EXTRA_PROBE", {"a": "var", "b": "yok", "c": "kirik"})
    monkeypatch.setattr(importlib.util, "find_spec", spec)
    assert updater.installed_extras() == ["a"]


def test_pip_needed_when_unsure_or_deps_changed(fake_git):
    fake_git(diff=(128, "fatal"))
    assert updater._pip_needed(Path("."), "a", "b")
    fake_git(diff=(0, "alice/x.py\nREADME.md\n"))
    assert not updater._pip_needed(Path("."), "a", "b")
    fake_git(diff=(0, "alice/x.py\nrequirements.txt\n"))
    assert updater._pip_needed(Path("."), "a", "b")


def test_install_deps_keeps_installed_extras(monkeypatch):
    calls, said = [], []
    monkeypatch.setattr(updater, "installed_extras", lambda: ["app", "voice"])
    monkeypatch.setattr(
        updater.subprocess,
        "run",
        lambda args, **kw: calls.append(args) or types.SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    assert REAL_INSTALL_DEPS(Path("."), said.append)
    assert calls[0][-2:] == ["-e", ".[app,voice]"] and said


def test_install_deps_reports_pip_failures(monkeypatch):
    said = []
    monkeypatch.setattr(updater, "installed_extras", lambda: [])
    monkeypatch.setattr(
        updater.subprocess,
        "run",
        lambda args, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="no matching dist"),
    )
    assert not REAL_INSTALL_DEPS(Path("."), said.append)
    assert "no matching dist" in said[-1]
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("python yok")))
    assert not REAL_INSTALL_DEPS(Path("."), said.append)
    assert "python yok" in said[-1]
    assert not REAL_INSTALL_DEPS(Path("."))  # no emitter: still just False


# --------------------------------------------------------------------------------- apply
def test_apply_update_refuses_when_nothing_to_do():
    assert updater.apply_update(updater.UpdateInfo(error="ağ yok")) == (False, "ağ yok")
    ok, msg = updater.apply_update(info(remote="a" * 40))
    assert not ok and msg
    ok, msg = updater.apply_update(info(dirty=True))
    assert not ok and updater._("the repo has uncommitted changes") in msg


def test_apply_update_while_another_process_updates(monkeypatch):
    monkeypatch.setattr(updater, "_apply_locked", lambda *a: pytest.fail("kilit alınmadan çekilmemeli"))
    with updater.update_lock():
        ok, msg = updater.apply_update(info())
    assert not ok and msg


def test_apply_skips_when_another_process_already_pulled(monkeypatch, fake_git):
    g = fake_git()
    monkeypatch.setattr(updater, "local_commit", lambda repo: "c" * 40)
    ok, msg = updater._apply_locked(info(), Path("/repo"), lambda m: None)
    assert ok and "c" * 7 in msg and g.calls == []


@pytest.mark.parametrize(
    ("answers", "word"),
    [
        ({"fetch": (1, "fetch broke")}, "fetch broke"),
        ({"merge": (1, "not possible to fast-forward")}, "not possible to fast-forward"),
    ],
)
def test_apply_reports_git_failures(monkeypatch, fake_git, answers, word):
    fake_git(**answers)
    monkeypatch.setattr(updater, "local_commit", lambda repo: "a" * 40)
    ok, msg = updater._apply_locked(info(), Path("/repo"), lambda m: None)
    assert not ok and word in msg


def test_apply_with_nothing_pulled_does_not_claim_update(monkeypatch, fake_git):
    g = fake_git()
    monkeypatch.setattr(updater, "local_commit", lambda repo: "a" * 40)
    ok, _msg = updater._apply_locked(info(tag="v1.2.3"), Path("/repo"), lambda m: None)
    assert not ok
    assert ["fetch", "--prune", "origin", "tag", "v1.2.3"] in g.calls
    assert ["merge", "--ff-only", "b" * 40] in g.calls  # a tag merges the commit, not the tag object
    assert updater.read_state()["local"] == "a" * 40 and "last_update" not in updater.read_state()


# --------------------------------------------------------------------------------- smoke test and rollback
def test_smoke_test_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(
        updater.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("p", 1))
    )
    assert updater.smoke_test(tmp_path)
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("python yok")))
    assert "python yok" in updater.smoke_test(tmp_path)
    monkeypatch.setattr(
        updater.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=3, stdout="", stderr="")
    )
    assert "3" in updater.smoke_test(tmp_path)


def test_rollback_falls_back_to_hard_reset_only_on_clean_tree(monkeypatch, fake_git):
    g = fake_git(reset=lambda args: (1, "") if "--keep" in args else (0, ""))
    monkeypatch.setattr(updater, "is_dirty", lambda repo: False)
    assert updater.rollback(Path("."), "good", "bad", "neden")
    assert [c[1] for c in g.calls] == ["--keep", "--hard"]
    g = fake_git(reset=(1, ""))
    monkeypatch.setattr(updater, "is_dirty", lambda repo: True)
    assert not updater.rollback(Path("."), "good", "bad2", "neden")
    assert [c[1] for c in g.calls] == ["--keep"]  # never --hard over the user's changes
    st = updater.read_state()
    assert st["bad"] == ["bad", "bad2"] and st["rollback"]["ok"] is False


def test_rollback_keeps_bad_list_short_and_unique(fake_git):
    fake_git()
    updater.write_state(bad=[f"c{i}" for i in range(30)] + ["dup"])
    updater.rollback(Path("."), "good", "dup", "x")
    bads = updater.read_state()["bad"]
    assert bads[-1] == "dup" and bads.count("dup") == 1 and len(bads) == 21


def test_boot_check_leaves_dirty_tree_alone(monkeypatch):
    updater.write_state(pending_health="new", bad_boots=updater.MAX_BAD_BOOTS, update_from="old")
    monkeypatch.setattr(updater, "local_commit", lambda repo: "new")
    monkeypatch.setattr(updater, "is_dirty", lambda repo: True)
    monkeypatch.setattr(updater, "rollback", lambda *a: pytest.fail("elle değiştirilmiş ağaç geri alınmamalı"))
    assert updater.boot_check(Path(".")) == ""


def test_watch_health_only_with_pending_check(monkeypatch):
    timers = []

    class Timer:
        def __init__(self, delay, fn):
            timers.append((delay, fn))
            self.daemon = False

        def start(self):
            timers.append("start")

    monkeypatch.setattr(threading, "Timer", Timer)
    updater.watch_health(5)
    assert timers == []
    updater.write_state(pending_health="abc")
    updater.watch_health(5)
    assert timers == [(5, updater.boot_healthy), "start"]


# --------------------------------------------------------------------------------- restart
class Exited(Exception):
    pass


@pytest.fixture
def no_exit(monkeypatch):
    monkeypatch.setattr(updater.time, "sleep", lambda s: None)
    monkeypatch.setattr(updater, "_before_exit", lambda: None)
    monkeypatch.setattr(updater.leave, "at_once", lambda code=0: (_ for _ in ()).throw(Exited(code)))


def test_restart_starts_detached_child_with_extra_env(monkeypatch, no_exit):
    monkeypatch.setattr(updater.sys, "platform", "linux")  # the Windows flags have their own test below
    seen = {}
    monkeypatch.setattr(updater.subprocess, "Popen", lambda args, **kw: seen.update(args=args, **kw))
    with pytest.raises(Exited):
        updater.restart(["python", "-m", "alice", "app"], env={"ALICE_RESTARTED": "1"})
    assert seen["args"] == ["python", "-m", "alice", "app"]
    assert seen["env"]["ALICE_RESTARTED"] == "1" and seen["start_new_session"] is True


def test_restart_default_argv_and_windows_flags(monkeypatch, no_exit):
    seen = {}
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater.subprocess, "DETACHED_PROCESS", 8, raising=False)
    monkeypatch.setattr(updater.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(updater.sys, "argv", ["alice", "app"])
    monkeypatch.setattr(updater.subprocess, "Popen", lambda args, **kw: seen.update(args=args, **kw))
    with pytest.raises(Exited):
        updater.restart()
    assert seen["args"][1:] == ["-m", "alice", "app"] and seen["creationflags"] == 520


def test_restart_exits_even_if_child_cannot_start(monkeypatch, no_exit):
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("yok")))
    with pytest.raises(Exited):
        updater.restart(["x"])


def test_restart_that_cannot_start_leaves_a_line_in_core_log(monkeypatch, no_exit):
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("yok")))
    updater.alice_home().mkdir(parents=True, exist_ok=True)
    with pytest.raises(Exited):
        updater.restart(["missing-python"])
    log = (updater.alice_home() / "core.log").read_text(encoding="utf-8")
    assert "restart failed" in log and "missing-python" in log and "yok" in log


def test_before_exit_never_raises(monkeypatch):
    import alice.tools.browser as browser

    monkeypatch.setattr(browser, "kill_playwright_drivers", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    updater._before_exit()


# --------------------------------------------------------------------------------- prepare and startup
def test_prepare_skips_ci_on_dirty_tree(monkeypatch):
    monkeypatch.setattr(updater, "ci_state", lambda *a, **k: pytest.fail("kirli ağaçta CI sorulmamalı"))
    monkeypatch.setattr(updater, "is_dirty", lambda repo: True)
    assert updater.prepare(info()).dirty
    same = info(remote="a" * 40)
    assert updater.prepare(same) is same


def test_prepare_asks_ci_with_short_timeout(monkeypatch):
    seen = []
    monkeypatch.setattr(updater, "is_dirty", lambda repo: False)
    monkeypatch.setattr(updater, "ci_state", lambda sha, timeout=8.0: seen.append(timeout) or "green")
    assert updater.prepare(info(), ci_timeout=3).ci == "green" and seen == [3]


@pytest.fixture
def auto_mode(monkeypatch):
    monkeypatch.setenv("ALICE_UPDATE_MODE", "auto")
    monkeypatch.delenv("ALICE_NO_UPDATE", raising=False)
    monkeypatch.delenv("ALICE_RESTARTED", raising=False)
    monkeypatch.setattr(updater, "prepare", lambda i, cfg=None: i)
    monkeypatch.setattr(updater, "restart", lambda *a, **k: pytest.fail("yeniden başlatılmamalı"))


def test_startup_update_says_why_it_did_not_apply(monkeypatch, auto_mode):
    said = []
    monkeypatch.setattr(updater, "check", lambda *a, **k: info(dirty=True))
    got = updater.startup_update(emit=said.append)
    assert got.dirty and "--force" in said[0]


def test_startup_update_keeps_running_when_apply_fails(monkeypatch, auto_mode):
    said = []
    monkeypatch.setattr(updater, "check", lambda *a, **k: info())
    monkeypatch.setattr(updater, "apply_update", lambda *a, **k: (False, "fetch failed"))
    assert updater.startup_update(emit=said.append) is not None
    assert said == ["fetch failed"]


def test_settings_env_channel_overrides_config(monkeypatch):
    monkeypatch.setenv("ALICE_UPDATE_CHANNEL", "main")
    assert updater.settings()["channel"] == "main"
    monkeypatch.setenv("ALICE_UPDATE_CHANNEL", "nightly")
    assert updater.settings()["channel"] == "stable"
