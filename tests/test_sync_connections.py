"""Google connections for cloud chats (alice/sync/connections.py, #1054): only the ones switched on go up, one way, and the
account's core signs in with what came."""

from __future__ import annotations

import json

import pytest

from alice.connect import oauth, store
from alice.sync import connections as cn
from alice.sync import items
from alice.tools import gmail, placement
from alice.tools.base import ToolError

CID = "123.apps.googleusercontent.com"


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A computer with two mailboxes, the calendar and Spotify connected."""
    home = tmp_path / "pc"
    monkeypatch.setenv("ALICE_HOME", str(home))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "shh")
    for name in ("gmail:school", "gmail:own", "google_calendar", "spotify"):
        store.save(name, access_token="at-" + name, refresh_token="rt-" + name.replace(":", "-"), expires_at=9e9,
                   scope="s", email=name[6:] + "@example.com" if name.startswith("gmail:") else "")
    return home / "sync"


def push(io, home, account="acc", side="pc:a"):
    return cn.push(io, home, account, side, cn.here(), clock=lambda: 5.0)


@pytest.fixture
def core(tmp_path, monkeypatch):
    """The account's folder on the server; core() makes this process its core."""
    home = tmp_path / "srv"

    def go():
        monkeypatch.setenv("ALICE_HOME", str(home))
        monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
        monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
        return home

    go.home = home
    return go


def test_nothing_goes_up_until_it_is_switched_on_and_only_that_one_does(pc):
    io = items.MemoryIO("cloud")
    assert set(cn.here()) == {"gmail:school", "gmail:own", "google_calendar"}  # never Spotify's changing token
    assert push(io, pc) == {"sent": [], "removed": []} and not io.list()
    cn.choose(pc, "acc", "gmail:school", True)
    assert push(io, pc)["sent"] == ["gmail:school"]
    assert push(io, pc) == {"sent": [], "removed": []}
    [(name, raw)] = [(n, items.read(io, n)) for n in io.list()]
    assert "school" not in name  # the server's listing doesn't say what the mailbox is called
    d = json.loads(raw)
    assert d["refresh_token"] == "rt-gmail-school" and d["client_id"] == CID and "at-" not in raw.decode()


def test_a_switch_counts_for_the_account_it_was_set_in(pc):
    cn.choose(pc, "acc", "gmail:own", True)
    io = items.MemoryIO("cloud")
    assert push(io, pc, account="other")["sent"] == [] and not io.list()
    assert push(io, pc)["sent"] == ["gmail:own"]


@pytest.mark.parametrize("how", ["switch", "disconnect", "refused"])
def test_it_leaves_the_cloud_when_switched_off_or_disconnected_here(pc, core, how):
    io = items.MemoryIO("cloud")
    cn.choose(pc, "acc", "gmail:own", True)
    push(io, pc)
    cn.pull(io, core.home)
    if how == "switch":
        cn.choose(pc, "acc", "gmail:own", False)
    elif how == "disconnect":
        store.forget("gmail:own")
    else:
        store.save("gmail:own", refresh_dead=oauth._fingerprint("rt-gmail-own"))
    assert push(io, pc)["removed"] == ["gmail:own"]
    home = core()
    assert cn.take_over(home) == {"gmail:own"}
    cn.pull(io, home)
    assert cn.take_over(home) == set() and store.names() == []


def test_another_computers_connection_is_left_alone(pc, tmp_path):
    io = items.MemoryIO("cloud")
    cn.choose(pc, "acc", "gmail:own", True)
    push(io, pc)
    assert push(io, tmp_path / "pc2" / "sync", side="pc:b") == {"sent": [], "removed": []}
    assert cn._in_vault(io)[0].keys() == {"gmail:own"}


def test_switched_off_it_goes_even_if_a_computer_that_is_gone_sent_it_last(pc, tmp_path):
    io, two = items.MemoryIO("cloud"), tmp_path / "pc2" / "sync"
    for home, side in ((pc, "pc:a"), (two, "pc:b")):
        cn.choose(home, "acc", "gmail:own", True)
        cn.push(io, home, "acc", side, cn.here())
    cn.choose(pc, "acc", "gmail:own", False)
    assert cn.push(io, pc, "acc", "pc:a", cn.here())["removed"] == ["gmail:own"] and not cn._in_vault(io)[0]
    assert cn.push(io, two, "acc", "pc:b", cn.here())["sent"] == ["gmail:own"]  # that one is still there, and has it on


def test_the_core_signs_in_by_itself_and_keeps_its_access_token(pc, core, monkeypatch):
    io = items.MemoryIO("cloud")
    cn.choose(pc, "acc", "gmail:own", True)
    push(io, pc)
    home = core()
    cn.pull(io, home)
    before = cn.stamp(home)
    cn.take_over(home)
    asked = []

    class Answer:
        status_code, text = 200, ""

        def json(self):
            return {"access_token": "at-cloud", "expires_in": 3600}

    monkeypatch.setattr("httpx.post", lambda url, data, **k: asked.append((url, data)) or Answer())
    assert gmail.accounts() == ["own"] and gmail.token("own") == "at-cloud"
    assert asked == [("https://oauth2.googleapis.com/token", {"grant_type": "refresh_token", "refresh_token": "rt-gmail-own",
                                                              "client_id": CID, "client_secret": "shh"})]
    cn.pull(io, home)
    assert cn.stamp(home) == before  # nothing new: the open chats aren't closed
    cn.take_over(home)
    assert gmail.token("own") == "at-cloud" and len(asked) == 1


def test_a_new_sign_in_on_the_computer_replaces_a_refused_one(pc, core, monkeypatch):
    io = items.MemoryIO("cloud")
    cn.choose(pc, "acc", "gmail:own", True)
    push(io, pc)
    cn.pull(io, core.home)
    pc_home = pc.parent
    home = core()
    cn.take_over(home)
    store.save("gmail:own", refresh_dead=oauth._fingerprint("rt-gmail-own"))
    assert oauth.needs_sign_in("gmail:own")
    monkeypatch.setenv("ALICE_HOME", str(pc_home))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CID)
    store.save("gmail:own", refresh_token="rt-new")
    assert push(io, pc)["sent"] == ["gmail:own"]
    home = core()
    cn.pull(io, home)
    cn.take_over(home)
    assert store.get("gmail:own")["refresh_token"] == "rt-new" and not oauth.needs_sign_in("gmail:own")


def test_what_the_vault_holds_is_checked(core):
    io = items.MemoryIO("cloud")
    good = {"v": 1, "refresh_token": "r", "client_id": CID, "client_secret": "", "scope": "", "email": ""}
    items.write_json(io, "conn.github", {**good, "name": "github"})
    items.write_json(io, "conn.google_calendar", {**good, "name": "gmail:own"})  # says it is another one
    items.write_json(io, "conn.google_workspace", {**good, "name": "google_workspace", "refresh_token": "a\nb"})
    items.write_json(io, cn._item("gmail:x"), {**good, "name": "gmail:x", "client_id": 3})
    home = core()
    assert cn.pull(io, home) == {"connections": 0} and cn.take_over(home) == set()


def test_an_item_that_cant_be_read_now_isnt_taken_away(pc, core, monkeypatch):
    io = items.MemoryIO("cloud")
    cn.choose(pc, "acc", "gmail:own", True)
    push(io, pc)
    cn.pull(io, core.home)
    monkeypatch.setattr(items, "read_json", lambda *a, **k: {})
    cn.pull(io, core.home)
    assert cn.take_over(core()) == {"gmail:own"}


def test_a_definition_of_the_users_own_stays_on_the_computer(pc):
    from alice.connect import manifest

    own = manifest.user_dir() / "google_calendar.toml"
    own.parent.mkdir(parents=True)
    own.write_bytes((manifest.BUILTIN_DIR / "google_calendar.toml").read_bytes())
    assert "google_calendar" not in cn.here()


def test_choosing_refuses_anything_else(pc):
    for name in ("spotify", "gmail:", "gmail:../x", "GEMINI_API_KEY", ""):
        with pytest.raises(ValueError):
            cn.choose(pc, "acc", name, True)


def test_the_page_never_gets_a_token(pc):
    io = items.MemoryIO("cloud")
    cn.choose(pc, "acc", "gmail:own", True)
    push(io, pc)
    rows = cn.overview(io, pc, "acc", cn.here())
    assert [(r["name"], r["email"], r["marked"], r["in_cloud"]) for r in rows] == [
        ("gmail:own", "own@example.com", True, True), ("gmail:school", "school@example.com", False, False),
        ("google_calendar", "", False, False)]
    assert "rt-" not in json.dumps(rows) and "shh" not in json.dumps(rows)


def test_a_cloud_chat_gets_only_the_tools_of_what_is_on_and_never_sends_mail(monkeypatch, tmp_path):
    from alice import workspace

    assert cn.cloud_tools(set()) == []
    tools = {t.name: t for t in cn.cloud_tools({"gmail:own", "google_calendar"})}
    assert set(tools) == {"gmail", "google_calendar"} <= placement.CONNECTIONS == cn.TOOLS
    assert all(t.cloud_only for t in tools.values()) and not gmail.TOOLS[0].cloud_only
    with pytest.raises(ToolError, match="account process"):
        tools["gmail"].run(None, action="accounts")
    monkeypatch.setattr(workspace, "active", lambda: True)
    monkeypatch.setattr(workspace, "account", lambda: "acc")
    monkeypatch.setattr(gmail, "accounts", lambda: ["own"])
    monkeypatch.setattr(gmail, "_request", lambda *a, **k: pytest.fail("mail went out"))
    with pytest.raises(ToolError, match="never sends"):
        tools["gmail"].run(None, action="send", to="a@example.com", body="hi")
