"""`alice server` (#1050 step 3): a headless supervisor that runs one cloud core per account."""

from __future__ import annotations

import os
import sys

import pytest

from alice import cloud, hosts


@pytest.fixture(autouse=True)
def cores_never_sleep(monkeypatch):
    """These tests are about starting and restarting cores; sleeping cores (#1271) are tested on their own."""
    monkeypatch.setattr(cloud, "IDLE", 0.0)


class FakeProc:
    def __init__(self, cmd, env):
        self.cmd, self.env = cmd, env
        self.code = None
        self.terminated = self.killed = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = -15

    def kill(self):
        self.killed = True
        self.code = -9

    def wait(self, timeout=None):
        return self.code


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, *names):
    for n in names:
        (tmp_path / "accounts" / n).mkdir(parents=True)
    started = []

    def spawn(account, root):
        p = FakeProc([sys.executable, "-m", "alice", "server", "account", account],
                     hosts.account_env(account, root))
        started.append((account, p))
        return p

    clock = Clock()
    return cloud.Supervisor(tmp_path, spawn=spawn, clock=clock), started, clock


def test_one_core_per_account(tmp_path):
    sup, started, _ = make(tmp_path, "ayse", "bora")
    sup.sync()
    assert [a for a, _p in started] == ["ayse", "bora"]
    env = dict(started[0][1].env)
    assert env["ALICE_HOME"] == str(tmp_path / "accounts" / "ayse")
    assert env["ALICE_ACCOUNT"] == "ayse" and env["ALICE_HOST"] == "cloud"
    sup.sync()
    assert len(started) == 2  # running cores are left alone


def test_a_new_account_is_started_and_a_removed_one_is_stopped(tmp_path):
    sup, started, _ = make(tmp_path, "ayse")
    sup.sync()
    (tmp_path / "accounts" / "bora").mkdir()
    (tmp_path / "accounts" / "ayse").rmdir()
    sup.sync()
    assert [a for a, _p in started] == ["ayse", "bora"]
    assert started[0][1].terminated
    assert sup.running() == ["bora"]


def test_folders_that_are_not_accounts_are_never_started(tmp_path):
    sup, started, _ = make(tmp_path, "ayse", "Bad Name", ".hidden", "local")
    (tmp_path / "accounts" / "notes.txt").write_text("x")
    sup.sync()
    assert [a for a, _p in started] == ["ayse"]


@pytest.mark.skipif(not hasattr(os, "symlink") or sys.platform == "win32", reason="symlinks need privileges")
def test_a_linked_folder_is_not_an_account(tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (tmp_path / "accounts").mkdir()
    os.symlink(outside, tmp_path / "accounts" / "sneaky")
    sup, started, _ = make(tmp_path)
    sup.sync()
    assert started == []
    assert hosts.accounts(tmp_path) == []


def test_a_crashed_core_is_restarted_after_a_growing_wait(tmp_path):
    sup, started, clock = make(tmp_path, "ayse")
    sup.sync()
    waits = []
    for _round in range(4):
        started[-1][1].code = 1  # crashes at once
        clock.t += 1
        sup.sync()  # notices the exit
        n = len(started)
        waited = 0
        while len(started) == n:
            clock.t += 1
            waited += 1
            sup.sync()
            assert waited < 1000
        waits.append(waited)
    assert waits == sorted(waits) and waits[-1] > waits[0]


def test_the_wait_resets_once_a_core_stays_up(tmp_path):
    sup, started, clock = make(tmp_path, "ayse")
    sup.sync()
    for _round in range(3):
        started[-1][1].code = 1
        clock.t += 1
        sup.sync()
        clock.t += 600
        sup.sync()
    clock.t += cloud.HEALTHY + 1  # this one ran long enough
    started[-1][1].code = 1
    sup.sync()
    n = len(started)
    clock.t += cloud.FIRST_WAIT + 0.5
    sup.sync()
    assert len(started) == n + 1


def test_the_wait_never_passes_the_limit(tmp_path):
    sup, started, clock = make(tmp_path, "ayse")
    sup.sync()
    for _round in range(30):
        started[-1][1].code = 1
        clock.t += 1
        sup.sync()
        clock.t += cloud.MAX_WAIT + 1
        sup.sync()
    assert len(started) == 31


def test_a_failing_spawn_does_not_stop_the_others(tmp_path):
    (tmp_path / "accounts" / "ayse").mkdir(parents=True)
    (tmp_path / "accounts" / "bora").mkdir(parents=True)
    started = []

    def spawn(account, root):
        if account == "ayse":
            raise OSError("no python")
        p = FakeProc([], {})
        started.append(account)
        return p

    sup = cloud.Supervisor(tmp_path, spawn=spawn, clock=Clock())
    sup.sync()
    assert started == ["bora"]


def test_stop_ends_every_core(tmp_path):
    sup, started, _ = make(tmp_path, "ayse", "bora")
    sup.sync()
    sup.stop()
    assert all(p.terminated for _a, p in started)
    assert sup.running() == []


def test_spawn_starts_the_account_runner_with_its_own_home(tmp_path, monkeypatch):
    calls = []

    class Popen:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))

    monkeypatch.setattr(cloud.subprocess, "Popen", Popen)
    (tmp_path / "accounts" / "ayse").mkdir(parents=True)
    cloud.spawn("ayse", tmp_path)
    cmd, kw = calls[0]
    assert cmd[1:] == ["-m", "alice", "server", "account", "ayse"]
    assert kw["env"]["ALICE_HOME"] == str(tmp_path / "accounts" / "ayse")
    assert kw["env"]["ALICE_HOST"] == "cloud"
    assert kw["cwd"] == str(tmp_path / "accounts" / "ayse")
    log = tmp_path / "accounts" / "ayse" / "core.log"
    assert log.exists()


def test_add_makes_a_private_account_folder(tmp_path):
    home = cloud.add_account("ayse", tmp_path)
    assert home == tmp_path / "accounts" / "ayse" and home.is_dir()
    if sys.platform != "win32":
        assert home.stat().st_mode & 0o077 == 0
    assert hosts.accounts(tmp_path) == ["ayse"]


@pytest.mark.parametrize("bad", ["", "local", "../x", "A", "a/b", "-x", "x" * 65])
def test_add_refuses_names_that_are_not_account_ids(tmp_path, bad):
    with pytest.raises(ValueError):
        cloud.add_account(bad, tmp_path)


def test_the_account_runner_runs_only_as_that_cloud_account(tmp_path, monkeypatch):
    home = cloud.add_account("ayse", tmp_path)
    monkeypatch.setenv("ALICE_HOME", str(home))
    monkeypatch.setenv("ALICE_ACCOUNT", "ayse")
    monkeypatch.delenv("ALICE_HOST", raising=False)
    with pytest.raises(SystemExit):
        cloud.check_account_env("ayse")  # not the cloud
    monkeypatch.setenv("ALICE_HOST", "cloud")
    with pytest.raises(SystemExit):
        cloud.check_account_env("bora")  # another account
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    with pytest.raises(SystemExit):
        cloud.check_account_env("ayse")  # another home
    monkeypatch.setenv("ALICE_HOME", str(home))
    cloud.check_account_env("ayse")


def test_the_account_core_runs_once_in_the_cloud(tmp_path, monkeypatch):
    home = cloud.add_account("ayse", tmp_path)
    for k, v in hosts.account_env("ayse", tmp_path, base={}).items():
        monkeypatch.setenv(k, v)
    built = []

    class FakeCore:
        def __init__(self, cfg, **kw):
            built.append(kw)
            self.ticks = 0

        def tick(self):
            self.ticks += 1
            built.append("tick")

    monkeypatch.setattr(cloud, "_make_core", lambda cfg: FakeCore(cfg))
    assert cloud.server_cmd(["account", "ayse", "--once"]) == 0
    assert "tick" in built
    assert not (home / "core.pid").exists()  # the lock is let go


def test_list_shows_the_accounts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    cloud.add_account("ayse", tmp_path)
    cloud.add_account("bora", tmp_path)
    assert cloud.server_cmd(["list"]) == 0
    out = capsys.readouterr().out
    assert "ayse" in out and "bora" in out


def test_unknown_subcommand_is_usage_error(capsys):
    assert cloud.server_cmd(["dance"]) == 2


def test_server_is_a_subcommand():
    from alice import cli

    assert "server" in cli.SUBCOMMANDS
    assert "alice server" in cli.subcommand_help("server")


def test_a_core_never_gets_the_servers_keys(tmp_path):
    base = {"PATH": "/usr/bin", "LANG": "tr_TR.UTF-8", "OPENAI_API_KEY": "sk-server", "GITHUB_TOKEN": "ghp_x",
            "HOME": "/root", "ALICE_HOME": "/srv/alice", "ALICE_ACCOUNT": "other", "ALICE_KEY_FILE": "/etc/alice/k"}
    env = cloud.child_env("ayse", tmp_path, base=base)
    assert "OPENAI_API_KEY" not in env and "GITHUB_TOKEN" not in env and "ALICE_KEY_FILE" not in env
    assert env["PATH"] == "/usr/bin" and env["LANG"] == "tr_TR.UTF-8"
    home = str(tmp_path / "accounts" / "ayse")
    assert env["ALICE_HOME"] == env["HOME"] == home
    assert env["ALICE_ACCOUNT"] == "ayse" and env["ALICE_HOST"] == "cloud"
    assert env["ALICE_SERVER_ROOT"] == str(tmp_path)  # where the core finds the server's config.toml


def test_a_real_child_refuses_to_run_outside_its_account(tmp_path):
    import subprocess

    cloud.add_account("ayse", tmp_path)
    env = cloud.child_env("ayse", tmp_path)
    env["ALICE_ACCOUNT"] = "bora"  # not the account it was asked to run
    r = subprocess.run([sys.executable, "-m", "alice", "server", "account", "ayse", "--once"], env=env,
                       capture_output=True, text=True, timeout=120, cwd=str(tmp_path))
    assert r.returncode == 2, r.stderr
    assert not (tmp_path / "accounts" / "ayse" / "core.pid").exists()
