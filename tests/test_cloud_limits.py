"""What keeps one account from using up the server it shares: messages an hour, room on the disk, pictures the ledger
doesn't keep, chats without commands, cores at once, and an account deleted from the app going with all its data."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import threading
import uuid
from types import SimpleNamespace

import pytest

from alice import cloud, hosts
from alice.account import cloud_app, cloud_chat, settings
from alice.config import alice_home, load_config
from tests.test_cloud_app import (  # noqa: F401 (fixtures)
    PNG,
    Phone,
    app,
    files,
    no_wait_for_a_sleeping_core,
    turn,
)
from tests.test_server_remove import FakeProc


def _open(app, name):  # noqa: F811
    phone = Phone(app.server)
    phone.signup(name)
    return phone, app.start(phone)


def _msg(sid, text="hi", **more):
    return {"sid": sid, "text": text, "client_message_id": str(uuid.uuid4()), **more}


def test_an_account_sends_only_so_many_messages_an_hour(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cloud_chat, "SENDS_PER_HOUR", 2)
    phone, chats = _open(app, "hourly")
    sid = phone.call("new", {})["sid"]
    with phone.events() as stream:
        stream.next()
        first, _ = turn(phone, sid, "one", stream)
        turn(phone, sid, "two", stream)
    r = phone.call("send", _msg(sid), 429)
    assert r["code"] == "too_many" and "hour" in r["error"]
    # a phone that sends the first one again after a dropped connection still hears it arrived
    assert phone.call("send", {"sid": sid, "text": "one", "client_message_id": first})["duplicate"]
    with chats.lock, chats.db:
        chats.db.execute("UPDATE turns SET created = created - 3601")
    assert phone.call("send", _msg(sid))["ok"]


def test_a_full_account_and_a_full_disk_take_nothing_new(app, files, monkeypatch):  # noqa: F811
    phone, chats = _open(app, "fullup")
    sid = phone.call("new", {})["sid"]
    monkeypatch.setattr(cloud_chat, "SIZE_AGE", 0.0)
    (app.root / "config.toml").write_text("[server]\naccount_max_bytes = 100000\n")
    (chats.home / "big.bin").write_bytes(b"x" * 100_001)
    r = phone.call("send", _msg(sid), 507)
    assert r["code"] == "full" and "Delete old cloud chats" in r["error"]
    piece = {"name": "a.txt", "size": 2, "data": base64.b64encode(b"hi").decode()}
    assert phone.call("upload", piece, 507)["code"] == "full"
    assert phone.call(f"history?sid={sid}") == [] and phone.call("state")["host"] == "cloud"  # reading goes on
    assert phone.call("session/delete", {"id": sid}) == {"ok": True}  # and so does making room
    (chats.home / "big.bin").unlink()
    sid = phone.call("new", {})["sid"]
    assert phone.call("send", _msg(sid))["ok"]
    import shutil

    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=cloud_chat.FREE_BYTES - 1))
    r = phone.call("send", _msg(sid), 507)
    assert r["code"] == "full" and "server is full" in r["error"]


def test_the_limit_of_an_account_comes_from_the_server_config(tmp_path, monkeypatch):
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    assert cloud_chat.account_max_bytes(tmp_path) == cloud_chat.MAX_BYTES
    for text, value in (("account_max_bytes = 5", 5), ("account_max_bytes = 0", cloud_chat.MAX_BYTES),
                        ("account_max_bytes = 'all'", cloud_chat.MAX_BYTES), ("account_max_bytes =", cloud_chat.MAX_BYTES)):
        (tmp_path / "config.toml").write_text(f"[server]\n{text}\n")
        assert cloud_chat.account_max_bytes(tmp_path) == value
    for text, value in (("max_cores = 3", 3), ("max_cores = 0", cloud.MAX_CORES), ("max_cores = true", cloud.MAX_CORES)):
        (tmp_path / "config.toml").write_text(f"[server]\n{text}\n")
        assert cloud.max_cores(tmp_path) == value


def test_the_ledger_keeps_a_digest_of_a_finished_messages_pictures(app):  # noqa: F811
    phone, chats = _open(app, "ledger")
    sid = phone.call("new", {})["sid"]
    picture = base64.b64encode(base64.b64decode(PNG) + bytes(100)).decode()
    msg = _msg(sid, "look", images=[picture])
    with phone.events() as stream:
        stream.next()
        phone.call("send", msg)
        stream.until("turn_done")
    row = chats.db.execute("SELECT images FROM turns").fetchone()[0]
    assert row.startswith("sha256:") and len(row) == 71
    assert phone.call("send", msg)["duplicate"]  # still known again
    phone.call("send", {**msg, "images": [picture, picture]}, 409)


def test_a_ledger_from_before_is_made_small_when_the_core_starts(app):  # noqa: F811
    phone, chats = _open(app, "oldledger")
    home = chats.home
    app.stop(phone)
    db = sqlite3.connect(home / "cloud-chats.sqlite3")
    big = json.dumps(["data:image/png;base64," + "A" * 3_000_000])
    with db:
        db.execute("INSERT INTO chats (id, created, updated) VALUES ('20260101-000000-abcdef', 1, 1)")
        db.execute("INSERT INTO turns (mid, sid, text, state, created, images) VALUES ('m1', '20260101-000000-abcdef', "
                   "'t', 'done', 1, ?)", (big,))
    db.close()
    before = (home / "cloud-chats.sqlite3").stat().st_size
    chats = app.start(phone)
    assert chats.db.execute("SELECT images FROM turns WHERE mid = 'm1'").fetchone()[0] == cloud_chat._digest(big)
    assert (home / "cloud-chats.sqlite3").stat().st_size < before / 10


def test_a_new_account_can_chat_and_read_its_files_but_run_nothing(app, files, capsys):  # noqa: F811
    phone, chats = _open(app, "limited")
    assert hosts.limited_marker(phone.account, app.root).is_file()  # everyone who signs up by themselves
    assert phone.call("/v1/account")["limited"] is True

    def tools(name):
        chat = cloud_chat.CloudChat(chats, name)
        try:
            return {t.name for t in chat.agent.tools} if not isinstance(chat.agent.tools, dict) else set(chat.agent.tools)
        finally:
            chat.close()

    # every name of the list is a real tool: a renamed one would silently take the ability away
    everything = {t.name for t in cloud_chat.cloud_tools(load_config())}
    assert cloud_chat.TOOLS_LIMITED - {"weather"} <= everything  # weather has no confined version yet (placement.py)
    few = tools("20260101-000000-aaaaaa")
    assert {"web_search", "read_file"} <= few <= cloud_chat.TOOLS_LIMITED
    assert not few & {"run_command", "write_file", "edit_file", "apply_patch", "git", "file_ops", "test_run", "http_request"}

    assert cloud.server_cmd(["tools", phone.account, "on"]) == 0
    assert phone.call("/v1/account")["limited"] is False
    many = tools("20260101-000000-bbbbbb")
    assert few < many and "run_command" in many
    assert cloud.server_cmd(["tools", phone.account, "off"]) == 0
    assert tools("20260101-000000-cccccc") == few
    capsys.readouterr()
    assert cloud.server_cmd(["list"]) == 0
    assert capsys.readouterr().out.strip() == f"{phone.account}  0 MB  chat only"
    assert cloud.server_cmd(["tools", "nobody", "on"]) == 2 and cloud.server_cmd(["tools", "../x", "on"]) == 2
    assert cloud.server_cmd(["tools", phone.account]) == 2


def test_a_server_can_let_new_accounts_run_commands(app, monkeypatch):  # noqa: F811
    from alice.account import serve

    serve.new_account("trusted", app.root, settings.Settings(new_account_tools=True))
    assert not hosts.is_limited("trusted", app.root) and hosts.account_home("trusted", app.root).is_dir()


# ------------------------------------------------------------------------------------------------------- the cores
def _sup(root, **kw):
    procs = {}
    lines = []
    sup = cloud.Supervisor(root, spawn=lambda a, r: procs.setdefault(a, []).append(FakeProc()) or procs[a][-1],
                           log=lines.append, **kw)
    return sup, procs, lines


def _used(root, account, t):
    f = cloud.add_account(account, root) / cloud.WAKE_NAME
    f.touch()
    os.utime(f, (t, t))


def test_only_so_many_cores_run_and_the_last_used_keep_theirs(tmp_path):
    now = 1_900_000_000.0
    for i, account in enumerate(("oldest", "middle", "newest")):
        _used(tmp_path, account, now - 100 + i)
        (hosts.account_home(account, tmp_path) / ".env").write_text("A_KEY=1\n")  # runs by itself, so it would always
    sup, procs, lines = _sup(tmp_path, idle=600.0, most=2, wall=lambda: now)
    sup.sync()
    assert sup.running() == ["middle", "newest"]
    _used(tmp_path, "oldest", now)  # a request comes in for the one that sleeps
    sup.sync()
    sup.sync()
    assert sup.running() == ["newest", "oldest"] and procs["middle"][0].terminated
    assert any("middle: too many cores at once" in line for line in lines)


def test_an_account_deleted_from_the_app_goes_with_its_folder_and_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud, "_has_workspaces", lambda: True)
    clock = SimpleNamespace(t=0.0)
    for account in ("alpha", "beta"):
        (cloud.add_account(account, tmp_path) / ".env").write_text("A_KEY=1\n")
    limited = hosts.limited_marker("alpha", tmp_path)
    limited.parent.mkdir()
    limited.touch()
    cloud.wake(hosts.account_home("alpha", tmp_path))  # one that signed up by itself runs only when it is asked
    sup, procs, lines = _sup(tmp_path, idle=600.0, clock=lambda: clock.t)
    sup.sync()
    assert sup.running() == ["alpha", "beta"]

    cloud.mark_removed("alpha", tmp_path)
    gone = []

    def workspace(account):
        gone.append(account)
        if len(gone) == 1:
            raise OSError("the helper is busy")

    sup.finish_removals(workspace)
    home = hosts.account_home("alpha", tmp_path)
    assert not home.exists() and not limited.exists()
    marker = hosts.removed_marker("alpha", tmp_path)
    assert marker.read_text() == cloud.PENDING and "still left" in lines[-1]
    sup.finish_removals(workspace)
    assert len(gone) == 1  # not at every look
    clock.t = cloud.MAX_WAIT + 1
    sup.finish_removals(workspace)
    assert gone == ["alpha", "alpha"] and marker.exists() and marker.read_text() == ""
    clock.t *= 3
    sup.finish_removals(workspace)
    assert len(gone) == 2  # done once
    sup.finish_removals = lambda *a: None
    sup.sync()
    assert sup.running() == ["beta"] and procs["alpha"][0].terminated


def test_the_core_of_a_deleted_account_ends_before_its_folder_goes(tmp_path):
    """Its core would write the folder again."""
    (cloud.add_account("alpha", tmp_path) / ".env").write_text("A_KEY=1\n")
    sup, procs, _ = _sup(tmp_path, idle=600.0)
    sup.sync()
    seen = []
    sup.finish_removals = lambda *a: seen.append(procs["alpha"][0].terminated)
    cloud.mark_removed("alpha", tmp_path)
    sup.sync()
    assert seen == [True]


def _turn(home, state, created):
    with sqlite3.connect(home / "cloud-chats.sqlite3") as db:
        db.execute("CREATE TABLE IF NOT EXISTS turns (mid TEXT, sid TEXT, text TEXT, state TEXT, created REAL)")
        db.execute("DELETE FROM turns")
        db.execute("INSERT INTO turns VALUES ('m', 's', 't', ?, ?)", (state, created))
    db.close()


def test_a_core_that_is_answering_is_not_ended_for_another_or_for_being_idle(tmp_path):
    now = [1_900_000_000.0]
    _used(tmp_path, "one", now[0])
    sup, procs, _ = _sup(tmp_path, idle=600.0, most=1, wall=lambda: now[0])
    sup.sync()
    _turn(hosts.account_home("one", tmp_path), "running", now[0])
    now[0] += 5
    _used(tmp_path, "two", now[0])
    sup.sync()
    assert sup.running() == ["one"] and not procs["one"][0].terminated
    now[0] += 1000  # nobody asked for a while, and it still works
    sup.sync()
    assert sup.running() == ["one"]
    _turn(hosts.account_home("one", tmp_path), "done", now[0])
    _used(tmp_path, "two", now[0])
    sup.sync()
    sup.sync()
    assert sup.running() == ["two"]
    _turn(hosts.account_home("two", tmp_path), "running", now[0])
    now[0] += cloud.MAX_TURN + 1  # a turn that never ends doesn't keep it for ever
    sup.sync()
    assert sup.running() == []


def test_what_a_stranger_uploads_doesnt_keep_a_core_running(tmp_path):
    home = cloud.add_account("someone", tmp_path)
    auths = home / "cliproxy" / "auths"
    auths.mkdir(parents=True)
    for junk in ("{}", "[]", "not json", '{"type": "claude"}', '{"type": "", "refresh_token": "x"}', "[" * 100_000):
        (auths / "junk.json").write_text(junk)
        assert not cloud.runs_by_itself(home), junk[:40]
    for junk in ("# only words", "NOTHING=", 'EMPTY=""', "no value here"):
        (home / ".env").write_text(junk + "\n")
        assert not cloud.runs_by_itself(home), junk
    (auths / "real.json").write_text('{"type": "claude", "refresh_token": "x"}')  # anyone can write one that looks right
    assert cloud.runs_by_itself(home)
    sup, _, _ = _sup(tmp_path, idle=600.0)
    assert sup._needed("someone")
    marker = hosts.limited_marker("someone", tmp_path)
    marker.parent.mkdir()
    marker.touch()
    assert not sup._needed("someone")
    cloud.wake(home)
    assert sup._needed("someone")


def test_an_account_that_starts_over_is_closed_until_its_data_is_gone(tmp_path):
    clock = SimpleNamespace(t=0.0)
    home = cloud.add_account("alpha", tmp_path)
    (home / "secret").write_text("x")
    (home / ".env").write_text("A_KEY=1\n")
    limited = hosts.limited_marker("alpha", tmp_path)
    limited.parent.mkdir()
    limited.touch()
    cloud.wake(home)
    sup, procs, _ = _sup(tmp_path, idle=600.0, clock=lambda: clock.t)
    sup.sync()
    assert not cloud.empty_account("alpha", tmp_path, wait=0)  # asked for; `alice server run` does it
    assert hosts.is_closed("alpha", tmp_path) and hosts.accounts(tmp_path) == [] and sup._someone_waits()
    with pytest.raises(OSError):
        cloud_app.account_home(tmp_path, "alpha")
    gone = []
    seen = []
    real = sup.finish_removals
    sup.finish_removals = lambda *a: (seen.append(procs["alpha"][0].terminated), real(gone.append))
    sup.sync()
    assert seen == [True] and gone == ["alpha"] and not home.exists() and limited.exists()
    assert cloud.empty_account("alpha", tmp_path, wait=0) and hosts.is_closed("alpha", tmp_path)
    sup.sync()
    assert gone == ["alpha"] and cloud.emptied_accounts(tmp_path) == ["alpha"] and not sup._someone_waits()
    cloud.reopen_account("alpha", tmp_path)
    assert hosts.accounts(tmp_path) == ["alpha"] and list(home.iterdir()) == [] and hosts.is_limited("alpha", tmp_path)


def test_a_folder_that_comes_back_after_the_account_was_deleted_goes_again(tmp_path):
    cloud.add_account("alpha", tmp_path)
    cloud.mark_removed("alpha", tmp_path)
    sup, _, _ = _sup(tmp_path, idle=600.0)
    sup.finish_removals(lambda a: None)
    cloud.add_account("alpha", tmp_path)  # another process was still writing
    sup.finish_removals(lambda a: None)
    assert not hosts.account_home("alpha", tmp_path).exists()


def test_closing_an_account_waits_for_the_sync_that_is_writing(tmp_path, monkeypatch):
    cloud.add_account("alpha", tmp_path)
    lock = hosts.account_lock("alpha")
    lock.acquire()
    t = threading.Thread(target=cloud.mark_removed, args=("alpha", tmp_path))
    t.start()
    t.join(0.3)
    assert t.is_alive() and not hosts.is_closed("alpha", tmp_path)
    lock.release()
    t.join(5)
    assert hosts.is_closed("alpha", tmp_path)
    cloud.add_account("beta", tmp_path)
    monkeypatch.setattr(cloud, "CLOSE_WAIT", 0.05)
    with hosts.account_lock("beta"):  # starting over never goes on beside one: what it writes would stay
        assert not cloud.empty_account("beta", tmp_path, wait=0) and not hosts.is_closed("beta", tmp_path)


def test_folder_size_follows_no_links(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f").write_bytes(b"x" * 1000)
    outside = tmp_path / "outside"
    outside.write_bytes(b"x" * 1_000_000)
    try:
        (tmp_path / "a" / "link").symlink_to(outside)
    except OSError:
        pytest.skip("no links here")
    assert 1000 <= cloud.folder_size(tmp_path / "a") < 2000


def test_the_home_of_these_tests_is_not_the_users():
    assert alice_home().is_relative_to(os.environ["ALICE_HOME"])


def test_deleting_a_chat_gives_no_messages_back(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cloud_chat, "SENDS_PER_HOUR", 2)
    phone, chats = _open(app, "deleter")
    sid = phone.call("new", {})["sid"]
    with phone.events() as stream:
        stream.next()
        turn(phone, sid, "one", stream)
        turn(phone, sid, "two", stream)
    assert phone.call("session/delete", {"id": sid}) == {"ok": True}
    sid = phone.call("new", {})["sid"]
    assert phone.call("send", _msg(sid), 429)["code"] == "too_many"
    with chats.lock, chats.db:
        chats.db.execute("UPDATE deleted_sends SET created = created - 3601")
    assert phone.call("send", _msg(sid))["ok"]
