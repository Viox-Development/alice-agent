"""Removing an account for good, and the sign-up limit that outlives a restart (#1271)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from alice import cloud, hosts
from alice.account import api as ap
from alice.account import serve
from alice.account import store as st
from tests.test_account_api import SECRET, Client, signup
from tests.test_account_api import Server as ApiServer
from tests.test_account_api import fast_argon  # noqa: F401 (autouse fixture)


@pytest.fixture(autouse=True)
def cores_never_sleep(monkeypatch):
    monkeypatch.setattr(cloud, "IDLE", 0.0)


class FakeProc:
    def __init__(self):
        self.code = None
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = 0

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


def _api_at(root):
    """An account server whose database is where `alice server remove` looks for it."""
    server = ApiServer(root)
    server.store.close()
    db = serve.database(root)
    db.parent.mkdir(parents=True, exist_ok=True)
    server.store = st.AccountStore(db, SECRET, clock=server.clock)
    server.api = ap.AccountAPI(server.store, server.keys.public, clock=server.clock)
    return server


def test_a_removed_account_is_not_listed_and_its_core_is_stopped(tmp_path):
    for a in ("alpha", "beta"):
        cloud.add_account(a, tmp_path)
    procs = {}
    sup = cloud.Supervisor(tmp_path, spawn=lambda a, r: procs.setdefault(a, FakeProc()), log=lambda s: None)
    sup.sync()
    assert sup.running() == ["alpha", "beta"]
    marker = hosts.removed_marker("alpha", tmp_path)
    marker.parent.mkdir(parents=True)
    marker.touch()
    assert hosts.accounts(tmp_path) == ["beta"] and hosts.is_removed("alpha", tmp_path)
    sup.sync()
    assert procs["alpha"].terminated and sup.running() == ["beta"]
    with pytest.raises(ValueError):
        hosts.removed_marker(hosts.LOCAL_ACCOUNT, tmp_path)
    assert not hosts.is_removed("", tmp_path)


def test_the_store_deletes_every_row_of_one_account(tmp_path):
    server = _api_at(tmp_path)
    first = Client(server)
    account, _ = signup(server, first, name="hayat")
    other_client = Client(server)
    other, _ = signup(server, other_client, name="ayse")
    assert server.store.remove_account(account) is True
    assert server.store.remove_account(account) is False
    for table in ("accounts", "devices", "tokens", "signins"):
        col = "id" if table == "accounts" else "account"
        assert server.store._row(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (account,))[0] == 0  # noqa: S608
    assert server.store.account_name(other) == "ayse"
    status, _ = first.call("GET", "/v1/devices")
    assert status == 401  # its devices are signed out at once
    assert other_client.ok("GET", "/v1/devices")["devices"]
    server.store.close()


def test_the_sign_up_limit_still_holds_after_a_restart(tmp_path):
    server = _api_at(tmp_path)
    for i in range(ap.SIGNUPS_PER_HOUR):
        signup(server, Client(server), name=f"user{i}")
    assert server.store.signups_from("1.2.3.4", server.clock.now - 3600) == ap.SIGNUPS_PER_HOUR
    server.api = ap.AccountAPI(server.store, server.keys.public, clock=server.clock)  # a restart: memory is empty
    late = Client(server)
    status, body = late.call("POST", "/v1/signup", {"name": "late", **late.device_fields()}, auth=False)
    assert status == 429, body
    server.clock.now += 3601
    assert server.store.signups_from("1.2.3.4", server.clock.now - 3600) == 0
    server.store.close()


def test_deleting_accounts_does_not_reset_the_sign_up_limit(tmp_path):
    server = _api_at(tmp_path)
    for i in range(ap.SIGNUPS_PER_HOUR):
        account, _ = signup(server, Client(server), name=f"user{i}")
        assert server.store.remove_account(account)
    late = Client(server)
    status, body = late.call("POST", "/v1/signup", {"name": "late", **late.device_fields()}, auth=False)
    assert status == 429, body
    server.clock.now += 24 * 3600 + 1
    server.store.tidy()
    assert server.store._row("SELECT COUNT(*) FROM attempts WHERE scope = 'new-account'")[0] == 0
    server.store.close()


def test_remove_ends_the_core_and_deletes_the_folder_rows_and_workspace(tmp_path):
    server = _api_at(tmp_path)
    account, _ = signup(server, Client(server))
    server.store.close()
    home = cloud.add_account(account, tmp_path)
    (home / "cliproxy").mkdir()
    core = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "server", "account", account])
    stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "unrelated"])
    try:
        (home / "core.pid").write_text(str(core.pid))
        (home / "cliproxy" / "cliproxy.pid").write_text(str(stranger.pid))  # not this account's proxy: left alone
        removed = []
        assert cloud.remove_account(account, tmp_path, remove_workspace=removed.append) == []
        assert core.wait(5) is not None
        assert stranger.poll() is None
    finally:
        for p in (core, stranger):
            if p.poll() is None:
                p.kill()
                p.wait(5)
    assert not home.exists() and removed == [account]
    assert hosts.is_removed(account, tmp_path) and account not in hosts.accounts(tmp_path)
    db = st.AccountStore(serve.database(tmp_path), SECRET)
    assert db.account_name(account) is None
    db.close()


def test_remove_says_what_it_couldnt_do(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud, "_has_workspaces", lambda: True)
    home = cloud.add_account("alpha", tmp_path)

    def no_helper(account):
        raise OSError("no helper here")

    left = cloud.remove_account("alpha", tmp_path, remove_workspace=no_helper)
    assert not home.exists()
    assert len(left) == 1 and "alice-ws remove alpha" in left[0] and "no helper here" in left[0]
    for bad in ("", hosts.LOCAL_ACCOUNT, "Bad Name"):
        with pytest.raises(ValueError):
            cloud.remove_account(bad, tmp_path)


def test_the_remove_command_asks_unless_told_yes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    from alice import workspace

    gone = []
    monkeypatch.setattr(workspace, "remove", gone.append)
    cloud.add_account("alpha", tmp_path)
    cloud.add_account("beta", tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cloud.server_cmd(["remove", "alpha"]) == 2  # no terminal and no --yes: nothing happens
    assert cloud.server_cmd(["remove", "local", "--yes"]) == 2
    assert cloud.server_cmd(["remove", "alpha", "--force"]) == 2
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "beta")
    assert cloud.server_cmd(["remove", "alpha"]) == 1 and (tmp_path / "accounts" / "alpha").exists()
    monkeypatch.setattr("builtins.input", lambda prompt: "alpha")
    assert cloud.server_cmd(["remove", "alpha"]) == 0
    assert cloud.server_cmd(["remove", "beta", "--yes"]) == 0
    assert gone == ["alpha", "beta"] and hosts.accounts(tmp_path) == []
    assert "account beta removed" in capsys.readouterr().out
