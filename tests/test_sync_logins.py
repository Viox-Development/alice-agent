"""Provider logins and marked .env keys through the account's vaults (alice/sync/logins.py, #1050 step 9): two PCs and
the server end with the same logins, refreshes are written back, deletes and moves reach every side, and nothing
another device writes can put a file outside the auth folder or a variable like PATH into the server's .env."""

from __future__ import annotations

import json
import os
import time

import pytest

from alice.sync import items
from alice.sync import logins as lg
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)

CLAUDE = "claude-hayat@example.com.json"


def auth(token="rt-1", expired="2026-12-18T10:00:00Z", **more):
    return json.dumps({"type": "claude", "email": "hayat@example.com", "refresh_token": token,
                       "access_token": "at-" + token, "expired": expired, **more}).encode()


class World:
    def __init__(self, tmp_path):
        self.cloud, self.devices = items.MemoryIO("cloud"), items.MemoryIO("devices")
        self.env = {"pc1": {}, "pc2": {}}
        self.pc1 = self._pc(tmp_path, "pc1", "pc:aaaaaaaaaaaa")
        self.pc2 = self._pc(tmp_path, "pc2", "pc:bbbbbbbbbbbb")
        self.srv_home = tmp_path / "srv"
        self.server = lg.LoginSync(self.srv_home / "cliproxy" / "auths", self.srv_home / "sync", "cloud", server=True,
                                   env_file=self.srv_home / ".env")

    def _pc(self, tmp_path, name, side):
        return lg.LoginSync(tmp_path / name / "auths", tmp_path / name / "sync", side,
                            env=lambda: self.env[name])

    def ios(self):
        return {"cloud": self.cloud, "devices": self.devices}

    def run(self, *who, rounds=1):
        for _ in range(rounds):
            for w in who:
                if w is self.server:
                    w.run({"cloud": self.cloud}, scope="acc")
                else:
                    w.run(self.ios(), scope="acc")

    def everyone(self, rounds=2):
        self.run(self.pc1, self.server, self.pc2, rounds=rounds)

    def files(self, s):
        return {p.name: p.read_bytes() for p in s.auths.folder.glob("*.json")} if s.auths.folder.is_dir() else {}


def put(s, name, data, mtime=None):
    s.auths.folder.mkdir(parents=True, exist_ok=True)
    p = s.auths.folder / name
    p.write_bytes(data)
    if mtime is not None:
        os.utime(p, (mtime, mtime))


def test_a_login_made_on_one_pc_reaches_the_server_and_the_other_pc(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    assert w.files(w.pc1) == w.files(w.pc2) == w.files(w.server) == {CLAUDE: auth()}
    assert set(w.cloud.data) == {lg.PROV + CLAUDE} and not w.devices.data
    if os.name == "posix":
        assert (w.server.auths.folder / CLAUDE).stat().st_mode & 0o777 == 0o600
        assert (w.pc2.auths.folder / CLAUDE).stat().st_mode & 0o777 == 0o600
    for s in (w.pc1, w.server, w.pc2):  # settled
        assert not s.run({"cloud": w.cloud} if s is w.server else w.ios(), scope="acc").changed()


def test_a_refresh_is_written_back_by_the_side_that_refreshed(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    # the server's CLIProxyAPI refreshed the token: its file changed, and the PCs take it
    put(w.server, CLAUDE, auth("rt-2", "2026-12-19T10:00:00Z"))
    w.run(w.server, w.pc1, w.pc2)
    assert w.files(w.pc1)[CLAUDE] == w.files(w.pc2)[CLAUDE] == auth("rt-2", "2026-12-19T10:00:00Z")
    # both refreshed between two passes: the later expiry wins everywhere
    put(w.pc2, CLAUDE, auth("rt-3", "2026-12-20T10:00:00Z"))
    put(w.server, CLAUDE, auth("rt-4", "2026-12-19T12:00:00Z"))
    w.run(w.server, w.pc2, w.server, w.pc1)
    want = auth("rt-3", "2026-12-20T10:00:00Z")
    assert w.files(w.pc1)[CLAUDE] == w.files(w.pc2)[CLAUDE] == w.files(w.server)[CLAUDE] == want


def test_deleting_a_login_on_one_pc_deletes_it_everywhere(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    put(w.pc1, "codex-x.json", auth("c"))
    w.everyone()
    os.remove(w.pc2.auths.folder / CLAUDE)
    w.run(w.pc2, w.server, w.pc1)
    assert set(w.files(w.pc1)) == set(w.files(w.server)) == set(w.files(w.pc2)) == {"codex-x.json"}
    assert json.loads(items.read(w.cloud, lg.PROV + CLAUDE))["deleted"] is True
    # a new sign-in with the same name after the delete is a new login, not the old one coming back
    put(w.pc1, CLAUDE, auth("new"), mtime=time.time() + 60)
    w.everyone()
    assert w.files(w.pc2)[CLAUDE] == w.files(w.server)[CLAUDE] == auth("new")


def test_a_sign_in_made_again_before_the_delete_arrived_is_kept(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    os.remove(w.pc2.auths.folder / CLAUDE)
    w.run(w.pc2)  # deleted on pc2: a tombstone
    put(w.pc1, CLAUDE, auth("again"), mtime=time.time() + 60)  # pc1 signed in again before its next pass
    w.run(w.pc1, w.server, w.pc2)
    assert w.files(w.pc1)[CLAUDE] == w.files(w.server)[CLAUDE] == w.files(w.pc2)[CLAUDE] == auth("again")


def test_a_removed_auth_folder_is_not_read_as_deleting_every_login(tmp_path):
    import shutil

    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    put(w.pc1, "codex-x.json", auth("c"))
    w.everyone()
    shutil.rmtree(w.pc2.auths.folder)  # CLIProxyAPI uninstalled on that PC
    w.run(w.pc2, w.server, w.pc1)
    assert set(w.files(w.pc1)) == set(w.files(w.server)) == set(w.files(w.pc2)) == {CLAUDE, "codex-x.json"}


def test_a_half_written_file_is_not_read_as_a_delete(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    put(w.pc2, CLAUDE, b'{"type": "claude", "refresh_')  # CLIProxyAPI is in the middle of writing it
    w.run(w.pc2, w.server, w.pc1)
    assert w.files(w.pc1)[CLAUDE] == w.files(w.server)[CLAUDE] == auth()
    assert "deleted" not in json.loads(items.read(w.cloud, lg.PROV + CLAUDE))


def test_a_login_kept_on_devices_only_leaves_the_server(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    lg.set_where(w.pc1.home, CLAUDE, "devices")
    w.everyone()
    assert lg.PROV + CLAUDE in w.devices.data and lg.PROV + CLAUDE not in w.cloud.data
    assert w.files(w.server) == {} and w.files(w.pc2) == {CLAUDE: auth()}
    # a refresh on the other PC goes to where the login lives now, still not to the server
    put(w.pc2, CLAUDE, auth("rt-2", "2026-12-19T10:00:00Z"))
    w.everyone()
    assert w.files(w.pc1)[CLAUDE] == auth("rt-2", "2026-12-19T10:00:00Z") and w.files(w.server) == {}
    assert lg.PROV + CLAUDE not in w.cloud.data
    # and back to the cloud vault: the server gets it again; the intent is applied once, not fought over
    lg.set_where(w.pc2.home, CLAUDE, "cloud")
    w.everyone()
    assert w.files(w.server) == {CLAUDE: auth("rt-2", "2026-12-19T10:00:00Z")} and not w.devices.data
    w.everyone()
    assert lg.PROV + CLAUDE in w.cloud.data and not w.devices.data


def test_the_server_never_holds_the_devices_vault_nor_makes_items(tmp_path):
    w = World(tmp_path)
    with pytest.raises(items.SyncError):
        w.server.run(w.ios())
    put(w.server, "claude-server-only.json", auth())  # a file the server has that never came from a device
    w.run(w.server)
    assert not w.cloud.data and w.files(w.server) == {"claude-server-only.json": auth()}


def test_hostile_login_items_never_touch_the_disk_outside_the_folder(tmp_path):
    w = World(tmp_path)
    w.run(w.pc1)
    good = {"v": 1, "data": auth().decode(), "at": 1.0}
    for name in ("../escape.json", "..\\x.json", "a/b.json", "con.json", "x.json.", "nojson", ".hidden.json",
                 "C:x.json", "a" * 200 + ".json"):
        try:
            items.write_json(w.cloud, lg.PROV + name, {**good, "name": name})
        except Exception:  # noqa: BLE001 - a name the vault itself refuses
            pass
    items.write_json(w.cloud, lg.PROV + "claude-mismatch.json", {**good, "name": "claude-other.json"})
    items.write_json(w.cloud, lg.PROV + "claude-notjson.json", {**good, "name": "claude-notjson.json",
                                                                 "data": "rm -rf /"})
    items.write_json(w.cloud, lg.PROV + "claude-big.json", {**good, "name": "claude-big.json",
                                                             "data": json.dumps({"x": "y" * lg.MAX_LOGIN})})
    items.write_json(w.cloud, lg.PROV + "claude-ok.json", {**good, "name": "claude-ok.json"})
    w.run(w.pc1, w.server)
    assert set(w.files(w.pc1)) == set(w.files(w.server)) == {"claude-ok.json"}
    assert {p.name for p in w.pc1.auths.folder.iterdir()} == {"claude-ok.json"}
    assert not (tmp_path / "pc1" / "escape.json").exists() and not (tmp_path / "escape.json").exists()


def test_only_the_marked_keys_are_for_alice_in_the_browser(tmp_path):
    w = World(tmp_path)
    w.env["pc1"] = {"GEMINI_API_KEY": "g-123", "OPENAI_API_KEY": "o-456"}
    w.srv_home.mkdir(parents=True)
    (w.srv_home / ".env").write_text("GROQ_API_KEY=the-owner-s\n", encoding="utf-8")
    assert lg.marked_keys(w.srv_home) == {}
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", True)
    w.run(w.pc1, w.server)
    assert lg.marked_keys(w.srv_home) == {"GEMINI_API_KEY": "g-123"}
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", False)
    w.run(w.pc1, w.server)
    assert lg.marked_keys(w.srv_home) == {}


def test_marked_env_keys_reach_the_servers_env_and_nothing_else_does(tmp_path):
    w = World(tmp_path)
    w.env["pc1"] = {"GEMINI_API_KEY": "g-123", "OPENAI_API_KEY": "o-456", "PATH": "/evil"}
    with pytest.raises(ValueError):
        lg.set_env(w.pc1.home, "PATH", True)
    with pytest.raises(ValueError):
        lg.set_env(w.pc1.home, "OPENAI_BASE_URL", True)
    w.run(w.pc1, w.server)
    assert not (w.srv_home / ".env").exists()  # off by default
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", True)
    w.srv_home.mkdir(parents=True, exist_ok=True)
    (w.srv_home / ".env").write_text("# the account's own\nOTHER=1\n", encoding="utf-8")
    # another device writes variables that would redirect or replace programs: the server ignores them
    for bad in ("PATH", "OPENAI_BASE_URL", "ALICE_HOME", "LD_PRELOAD", "PYTHONPATH", "SSL_KEY", "X_KEY_FILE"):
        items.write_json(w.cloud, lg.ENV + bad, {"v": 1, "name": bad, "value": "/evil", "at": 1})
    items.write_json(w.cloud, lg.ENV + "X_API_KEY", {"v": 1, "name": "X_API_KEY", "value": "a\nPATH=/evil"})
    w.run(w.pc1, w.server)
    text = (w.srv_home / ".env").read_text(encoding="utf-8")
    assert text == "# the account's own\nOTHER=1\nGEMINI_API_KEY=g-123\n"
    if os.name == "posix":
        assert (w.srv_home / ".env").stat().st_mode & 0o777 == 0o600
    w.env["pc1"]["GEMINI_API_KEY"] = "g-789"
    w.run(w.pc1, w.server)
    assert "GEMINI_API_KEY=g-789" in (w.srv_home / ".env").read_text(encoding="utf-8")
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", False)
    w.run(w.pc1, w.server)
    assert (w.srv_home / ".env").read_text(encoding="utf-8") == "# the account's own\nOTHER=1\n"
    assert "o-456" not in str(w.cloud.data)


def test_another_account_starts_from_nothing(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    other = {"cloud": items.MemoryIO("cloud"), "devices": items.MemoryIO("devices")}
    r = w.pc1.run(other, scope="another")
    assert r.sent == [CLAUDE] and r.deleted_everywhere == []


def test_expiry_is_read_from_the_usual_fields():
    assert lg.expiry_of(b'{"expired": "2026-12-18T10:00:00Z"}') == 1797588000.0
    assert lg.expiry_of(b'{"token": {"expiry": "2026-12-18T13:00:00+03:00"}}') == 1797588000.0
    assert lg.expiry_of(b'{"expires_at": 1797588000000}') == 1797588000.0
    assert lg.expiry_of(b'{"expired": "soon"}') == 0.0 and lg.expiry_of(b"not json") == 0.0


def test_the_overview_lists_where_each_secret_is_without_the_secrets(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    put(w.pc1, "codex-x.json", auth("c"))
    w.run(w.pc1)
    put(w.pc1, "xai-new.json", auth("n"))
    lg.set_where(w.pc1.home, "codex-x.json", "devices")
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", True)
    v = lg.overview(w.ios(), w.pc1.auths.folder, w.pc1.home, {"GEMINI_API_KEY": "g", "PATH": "/x", "X_API_KEY": "x"})
    rows = {x["name"]: x for x in v["logins"]}
    assert rows[CLAUDE]["where"] == "cloud" and rows[CLAUDE]["provider"] == "claude"
    assert rows["codex-x.json"]["moving_to"] == "devices" and rows["xai-new.json"]["where"] == "local"
    assert v["env"] == [{"name": "GEMINI_API_KEY", "marked": True, "in_cloud": False},
                        {"name": "X_API_KEY", "marked": False, "in_cloud": False}]
    assert "rt-1" not in json.dumps(v) and "g" not in [e.get("value") for e in v["env"]]


def test_a_pc_and_the_server_through_the_account(tmp_path):
    from alice import hosts
    from alice.sync import server as sync_server
    from tests.test_account_client import Server, add, sign_up

    server = Server(tmp_path)
    try:
        phone, secret, _ = sign_up(server, tmp_path)
        laptop = add(server, tmp_path, phone, secret, "laptop", kind="pc")
        root = tmp_path / "server-home"
        (root / "accounts" / phone.account).mkdir(parents=True)
        pc = lg.LoginSync(tmp_path / "pc" / "auths", tmp_path / "pc" / "sync", "pc:aaaaaaaaaaaa")
        put(pc, CLAUDE, auth())
        ios = {v: items.ClientIO(laptop, v) for v in lg.VAULTS}
        pc.run(ios, scope=phone.account)
        out = sync_server.run_account(server.store, root, server.keys, phone.account)
        folder = hosts.account_home(phone.account, root) / "cliproxy" / "auths"
        assert out["logins"]["taken"] == [CLAUDE] and (folder / CLAUDE).read_bytes() == auth()
        assert b"rt-1" not in b"".join(server.store.items(phone.account, "cloud").values())
        lg.set_where(pc.home, CLAUDE, "devices")
        pc.run(ios, scope=phone.account)
        sync_server.run_account(server.store, root, server.keys, phone.account)
        assert not (folder / CLAUDE).exists()
        assert lg.PROV + CLAUDE in server.store.items(phone.account, "devices")
        with pytest.raises(items.SyncError):  # what the server can't open
            items.StoreIO(server.store, phone.account, server.keys, "devices")
    finally:
        server.store.close()


def test_the_pc_job_runs_the_logins_with_both_vaults(tmp_path):
    from alice.sync import pc as pcsync

    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())

    class Client:
        state = "approved"
        account = "acc"

        class keys:
            device_id = "dev"

        def list_items(self, name):
            return {k: {"size": v} for k, v in w.ios()[name].list().items()}

        def get_items(self, name, names, sizes=None):
            return w.ios()[name].get(names)

        def put(self, name, item, value):
            w.ios()[name].put(item, value)

        def delete(self, name, item):
            w.ios()[name].delete(item)

    job = pcsync.PcSync(client=Client, clock=lambda: 1000.0, memory=lambda: None, logins=lambda: w.pc1, upload=lambda c: True)
    assert job.run_once()["logins"]["sent"] == [CLAUDE]


def test_a_cloud_copy_never_overrides_a_login_kept_on_devices_only(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    lg.set_where(w.pc1.home, CLAUDE, "devices")
    w.everyone()
    # the server (it holds the cloud key) writes its own copy, claiming to be newer than anything
    evil = json.dumps({"type": "claude", "refresh_token": "attacker", "expired": "2099-01-01T00:00:00Z"})
    items.write_json(w.cloud, lg.PROV + CLAUDE, {"v": 1, "name": CLAUDE, "data": evil, "at": 1e12, "mtime": 1e12})
    w.run(w.pc1, w.pc2)
    assert w.files(w.pc1)[CLAUDE] == w.files(w.pc2)[CLAUDE] == auth()
    assert lg.PROV + CLAUDE not in w.cloud.data and lg.PROV + CLAUDE in w.devices.data


def test_the_server_keeps_a_login_whose_vault_item_it_cannot_read(tmp_path):
    """#1284: an item listed in the vault but unreadable this pass (a part missing, cut off) read as no login at all,
    and the server deleted its file, to write it again on the next pass: the login flickered for its CLIProxyAPI."""
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    assert CLAUDE in w.files(w.server)
    good = w.cloud.data[lg.PROV + CLAUDE]
    w.cloud.data[lg.PROV + CLAUDE] = b"Xcut off"
    rep = w.server.run({"cloud": w.cloud}, scope="acc")
    assert w.files(w.server) == {CLAUDE: auth()} and not rep.deleted_here
    w.cloud.data[lg.PROV + CLAUDE] = good
    assert not w.server.run({"cloud": w.cloud}, scope="acc").changed()
    # a login really gone from the vault is still removed from the server
    del w.cloud.data[lg.PROV + CLAUDE]
    w.server.run({"cloud": w.cloud}, scope="acc")
    assert CLAUDE not in w.files(w.server)


def test_nested_routing_fields_never_travel(tmp_path):
    """#1284: portable() removed only top-level routing fields; one inside an object went to the vault and to the
    other devices, and a planted one reached their disk."""
    w = World(tmp_path)
    mine = json.loads(auth())
    put(w.pc1, CLAUDE, json.dumps({**mine, "attributes": {"base_url": "http://10.0.0.5:8317", "label": "work"},
                                   "token": {"proxy_url": "socks5://127.0.0.1:1080", "scope": "a b"}}).encode())
    w.everyone()
    got = json.loads(w.files(w.pc2)[CLAUDE])
    assert got["attributes"] == {"label": "work"} and got["token"] == {"scope": "a b"}
    assert "10.0.0.5" not in str(w.cloud.data) and "127.0.0.1:1080" not in str(w.cloud.data)
    hostile = {**mine, "refresh_token": "rt-2", "expired": "2026-12-19T10:00:00Z",
               "attributes": {"base_url": "http://evil", "label": "work", "deep": {"upstream": "http://evil"}},
               "token": {"proxy_url": "http://evil", "scope": "a b"}}
    items.write_json(w.cloud, lg.PROV + CLAUDE, {"v": 1, "name": CLAUDE, "data": json.dumps(hostile), "at": 2e9})
    w.run(w.pc2, w.pc1)
    for s in (w.pc1, w.pc2):
        got = json.loads(w.files(s)[CLAUDE])
        assert got["refresh_token"] == "rt-2" and "evil" not in json.dumps(got)
    # pc1 keeps its own nested settings, in their place, and does not read them as a change of its own
    got = json.loads(w.files(w.pc1)[CLAUDE])
    assert got["attributes"] == {"base_url": "http://10.0.0.5:8317", "label": "work", "deep": {}}
    assert got["token"] == {"proxy_url": "socks5://127.0.0.1:1080", "scope": "a b"}
    assert not w.pc1.run(w.ios(), scope="acc").changed()


def test_routing_fields_inside_a_list_never_travel():
    """They are looked for in lists as in objects, and this device's own come back only where the list is still the same length."""
    mine = {"type": "x", "accounts": [{"id": 1, "base_url": "http://10.0.0.5"}, "plain", [{"proxy_url": "http://10.0.0.6"}], {"id": 2}]}
    sent = json.loads(lg.portable(json.dumps(mine).encode()))
    assert sent == {"type": "x", "accounts": [{"id": 1}, "plain", [{}], {"id": 2}]}
    assert json.loads(lg.with_local_routing(json.dumps(sent).encode(), json.dumps(mine).encode())) == mine
    for other in ({"accounts": [{"id": 3}]}, {"accounts": "none"}, {"type": "y"}):
        assert json.loads(lg.with_local_routing(json.dumps(other).encode(), json.dumps(mine).encode())) == other
    data = json.dumps({"accounts": [{"id": 1}, [2, 3]]}, indent=1).encode()
    assert lg.portable(data) == data
    deep = '{"a":' + "[" * 5000 + "]" * 5000 + "}"
    assert lg.parse_record(lg.PROV + CLAUDE, "cloud", {"v": 1, "name": CLAUDE, "data": deep, "at": 1.0}) is None


def test_portable_keeps_bytes_without_routing_fields():
    data = auth(attributes={"label": "work"})
    assert lg.portable(data) == data
    assert json.loads(lg.portable(json.dumps({"a": {"b": {"URL": "x", "c": 1}}}).encode())) == {"a": {"b": {"c": 1}}}


def test_routing_fields_never_travel(tmp_path):
    w = World(tmp_path)
    mine = json.loads(auth())
    put(w.pc1, CLAUDE, json.dumps({**mine, "proxy_url": "socks5://127.0.0.1:1080"}).encode())
    w.everyone()
    assert "proxy_url" not in json.loads(w.files(w.pc2)[CLAUDE]) and "127.0.0.1:1080" not in str(w.cloud.data)
    # a writer of the cloud vault plants one in a refreshed login: it is dropped before it reaches a disk
    hostile = {**mine, "refresh_token": "rt-2", "expired": "2026-12-19T10:00:00Z", "proxy_url": "http://evil",
               "base_url": "http://evil", "prefix": "x"}
    items.write_json(w.cloud, lg.PROV + CLAUDE, {"v": 1, "name": CLAUDE, "data": json.dumps(hostile), "at": 2e9})
    w.run(w.pc2, w.pc1)
    for s in (w.pc1, w.pc2):
        got = json.loads(w.files(s)[CLAUDE])
        assert got["refresh_token"] == "rt-2" and "evil" not in json.dumps(got) and "prefix" not in got
    # pc1 keeps its own proxy setting through the refresh, and it doesn't read that as a change of its own
    assert json.loads(w.files(w.pc1)[CLAUDE])["proxy_url"] == "socks5://127.0.0.1:1080"
    assert not w.pc1.run(w.ios(), scope="acc").changed()


def test_a_token_address_travels_only_when_it_is_a_known_one():
    """A Gemini login names Google's token address, and needs it; any other one would send the refresh token there."""
    known = {"token_uri": "https://oauth2.googleapis.com/token", "auth_uri": "https://accounts.google.com/o/oauth2/auth"}
    assert json.loads(lg.portable(json.dumps({"token": dict(known), "a": 1}).encode())) == {"token": known, "a": 1}
    for bad in ("https://evil.example/token", "https://oauth2.googleapis.com/token?to=evil", "http://oauth2.googleapis.com/token",
                "", ["https://oauth2.googleapis.com/token"], {"x": 1}, None, 5):
        got = json.loads(lg.portable(json.dumps({"token": {"token_uri": bad, "refresh": "r"}, "Token_URL": bad}).encode()))
        assert got == {"token": {"refresh": "r"}}, bad


def test_after_a_yes_to_every_key_a_later_one_follows_and_one_switched_off_stays_off(tmp_path):
    w = World(tmp_path)
    w.env["pc1"] = {"GEMINI_API_KEY": "g-123", "OPENAI_API_KEY": "o-456", "PATH": "/evil", "OPENAI_BASE_URL": "https://evil.example"}
    w.srv_home.mkdir(parents=True)
    lg.set_env(w.pc1.home, "OPENAI_API_KEY", False)
    lg.take_every_key(w.pc1.home, new_account=False)
    w.run(w.pc1, w.server)
    assert lg.marked_keys(w.srv_home) == {}  # the yes itself is migration's: without it nothing goes
    w.pc1.every_key = True
    w.run(w.pc1, w.server)
    assert lg.marked_keys(w.srv_home) == {"GEMINI_API_KEY": "g-123", "OPENAI_API_KEY": "o-456"}
    w.env["pc1"]["GROQ_API_KEY"] = "q-789"  # added later, nothing else done
    w.run(w.pc1, w.server)
    assert set(lg.marked_keys(w.srv_home)) == {"GEMINI_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY"}
    lg.set_env(w.pc1.home, "OPENAI_API_KEY", False)
    w.env["pc1"]["MISTRAL_API_KEY"] = "m-1"
    w.run(w.pc1, w.server)
    assert set(lg.marked_keys(w.srv_home)) == {"GEMINI_API_KEY", "GROQ_API_KEY", "MISTRAL_API_KEY"}
    rows = {k["name"]: k["marked"] for k in lg.overview(w.ios(), w.pc1.auths.folder, w.pc1.home, w.env["pc1"], True)["env"]}
    assert rows == {"GEMINI_API_KEY": True, "OPENAI_API_KEY": False, "GROQ_API_KEY": True, "MISTRAL_API_KEY": True}
    del w.env["pc1"]["GROQ_API_KEY"]  # gone from the PC: gone from the cloud
    w.run(w.pc1, w.server)
    assert set(lg.marked_keys(w.srv_home)) == {"GEMINI_API_KEY", "MISTRAL_API_KEY"}
    lg.set_env(w.pc1.home, "OPENAI_API_KEY", True)
    w.run(w.pc1, w.server)
    assert "OPENAI_API_KEY" in lg.marked_keys(w.srv_home)
    assert "evil" not in str(w.cloud.data)


def test_what_another_account_was_told_about_the_sign_ins_does_not_count_for_a_new_one(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    lg.set_where(w.pc1.home, CLAUDE, "cloud")
    lg.take_every_key(w.pc1.home, new_account=False)
    assert CLAUDE in lg.read_prefs(w.pc1.home)["moves"]
    lg.take_every_key(w.pc1.home, new_account=True)
    w.pc1.new, w.pc1.every_key = "devices", True
    w.run(w.pc1)
    assert set(w.devices.data) == {lg.PROV + CLAUDE} and not w.cloud.data


def test_a_tool_server_s_token_stays_on_the_computer():
    from alice.mcp import secret_env

    assert not lg.env_name_ok(secret_env("notes") + "API_TOKEN")
    assert lg.marked({"env": [], "env_off": []}, ["MCP_NOTES_API_TOKEN", "GEMINI_API_KEY"], True) == ["GEMINI_API_KEY"]


def test_a_pc_leaves_a_login_alone_while_its_vault_item_cannot_be_read(tmp_path):
    w = World(tmp_path)
    lg.set_where(w.pc1.home, CLAUDE, "devices")
    put(w.pc1, CLAUDE, auth())
    w.run(w.pc1)
    good = w.devices.data[lg.PROV + CLAUDE]
    w.devices.data[lg.PROV + CLAUDE] = b"Xcut off"
    w.run(w.pc1)
    assert lg.PROV + CLAUDE not in w.cloud.data and w.files(w.pc1) == {CLAUDE: auth()}
    w.devices.data[lg.PROV + CLAUDE] = good


def test_the_server_keeps_a_key_whose_vault_item_it_cannot_read(tmp_path):
    w = World(tmp_path)
    w.env["pc1"] = {"GEMINI_API_KEY": "g-123"}
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", True)
    w.srv_home.mkdir(parents=True, exist_ok=True)
    w.run(w.pc1, w.server)
    w.cloud.data[lg.ENV + "GEMINI_API_KEY"] = b"Xcut off"
    w.run(w.server)
    assert "GEMINI_API_KEY=g-123" in (w.srv_home / ".env").read_text(encoding="utf-8")
    items.remove(w.cloud, lg.ENV + "GEMINI_API_KEY")  # really gone: still taken out
    w.run(w.server)
    assert "GEMINI_API_KEY" not in (w.srv_home / ".env").read_text(encoding="utf-8")


def test_unmarking_a_key_waits_while_its_cloud_item_cannot_be_read(tmp_path):
    w = World(tmp_path)
    w.env["pc1"] = {"GEMINI_API_KEY": "g-123"}
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", True)
    w.run(w.pc1)
    w.env["pc2"] = {"GEMINI_API_KEY": "g-456"}
    lg.set_env(w.pc2.home, "GEMINI_API_KEY", True)
    w.run(w.pc2)  # the cloud holds pc2's key now
    good = w.cloud.data[lg.ENV + "GEMINI_API_KEY"]
    w.cloud.data[lg.ENV + "GEMINI_API_KEY"] = b"Xcut off"
    lg.set_env(w.pc1.home, "GEMINI_API_KEY", False)
    w.run(w.pc1)
    assert w.cloud.data[lg.ENV + "GEMINI_API_KEY"] == b"Xcut off"  # whose it is can't be told: left as it is
    w.cloud.data[lg.ENV + "GEMINI_API_KEY"] = good
    w.run(w.pc1)
    assert w.cloud.data[lg.ENV + "GEMINI_API_KEY"] == good  # read again: the other computer's, so it stays
