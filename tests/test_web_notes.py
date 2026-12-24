"""The memory of ALICE in the browser and of her person's other devices is one (alice/app/web_notes.py, alice/account/web_notes.py)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import time

import pytest

from alice import hosts, kasa, kasa_care
from alice.account import web_notes, webapps
from alice.app import web_notes as hers
from alice.sync import items, migration, server
from alice.sync import memory as mem

unix = pytest.mark.skipif(os.name != "posix", reason="Unix sockets")
# The account server runs on Linux only, like test_account_web.py. On macOS the real app's socket sits under pytest's
# long folder, past the 104 bytes an AF_UNIX address may have there, and the app never answers (#1797).
server_linux = pytest.mark.skipif(sys.platform != "linux", reason="the server runs on Linux")
RULES = "🔮 850-Companion/Core.md"


class Dict:
    """A vault in memory."""

    vault = "cloud"

    def __init__(self):
        self.items = {}

    def list(self):
        return {k: len(v) for k, v in self.items.items()}

    def get(self, names, sizes=None):
        return {n: self.items[n] for n in names if n in self.items}

    def put(self, name, value):
        self.items[name] = value

    def delete(self, name):
        self.items.pop(name, None)


def note(folder, rel, text, at=None):
    path = folder / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if at:
        os.utime(path, (at, at))


def test_a_new_memory_s_empty_notes_never_stand_against_a_real_one(tmp_path, monkeypatch):
    empty = "nothing yet"
    monkeypatch.setattr(mem, "STARTING", frozenset({hashlib.sha256(empty.encode()).hexdigest()}))
    vault, folders = Dict(), {s: tmp_path / s.replace(":", "-") for s in ("pc:aaaaaaaaaaaa", "cloud", "web", "pc:bbbbbbbbbbbb")}
    sides = {s: mem.MemorySync(f, tmp_path / f"state-{f.name}", s) for s, f in folders.items()}
    first, web = folders["pc:aaaaaaaaaaaa"], folders["web"]
    note(first, RULES, "call her Ada", at=time.time() - 9000)
    for side in ("web", "pc:bbbbbbbbbbbb"):  # newer folders than hers: they don't count more for that
        note(folders[side], RULES, empty)
    note(web, "empty.md", empty)

    def turns(n=3):
        for _ in range(n):
            for s in sides.values():
                s.run(vault)

    turns()
    assert {(f / RULES).read_text() for f in folders.values()} == {"call her Ada"}
    assert not list(tmp_path.rglob("*.conflict-*")) and (web / "empty.md").exists() and not (first / "empty.md").exists()
    note(web, RULES, "call her Countess")
    turns()
    assert {(f / RULES).read_text() for f in folders.values()} == {"call her Countess"}
    (first / RULES).unlink()
    turns()
    assert not any((f / RULES).exists() for f in folders.values())


def test_the_starting_notes_are_the_engine_s(tmp_path, monkeypatch):
    monkeypatch.delenv("ALICE_KASA", raising=False)
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    assert kasa.ensure()
    found, _large = mem.MemorySync(kasa.vault_dir(), tmp_path / "sync", "cloud").scan()
    assert found and {e[0] for e in found.values()} <= mem.STARTING  # a new engine makes others: add them, and keep the old ones


@pytest.fixture
def mine(tmp_path, monkeypatch):
    """Her end alone, with an engine that needs no program."""
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.setattr(kasa, "enabled", lambda cfg=None: True)
    monkeypatch.setattr(kasa, "ensure", lambda: kasa.vault_dir().mkdir(parents=True, exist_ok=True) or True)
    return hers.WebNotes(None)


def test_her_steps(mine, tmp_path):
    note(kasa.vault_dir(), "mine.md", "from the browser")
    first = mine.take({"do": "look"})
    assert first["on"] and first["rev"] == mine.take({"do": "look"})["rev"]
    data = "from the computer".encode()
    sha = hashlib.sha256(data).hexdigest()
    theirs = {"v": 1, "side": "cloud", "updated": 5.0, "files": {"theirs.md": [sha, len(data), 5.0]}, "hist": {}, "gone": {}}
    said = mine.take({"do": "merge", "account": "acc", "have": [sha], "lists": {"cloud": theirs}, "stamp": None, "notes": {}})
    assert said["ok"] and said["wants"] == [sha]
    assert not (kasa.vault_dir() / "theirs.md").exists()
    said = mine.take({"do": "merge", "account": "acc", "have": [sha], "lists": {"cloud": theirs}, "stamp": None,
                      "notes": {sha: base64.b64encode(data).decode(), "0" * 64: base64.b64encode(b"not that").decode()}})
    listed = json.loads(said["list"])
    assert said["wants"] == [] and set(listed["files"]) == {"mine.md", "theirs.md"} and (kasa.vault_dir() / "theirs.md").read_bytes() == data
    own = listed["files"]["mine.md"][0]
    assert base64.b64decode(mine.take({"do": "send", "of": [own, "f" * 64]})["notes"][own]) == b"from the browser"
    again = {"do": "merge", "account": "acc", "have": [sha, own], "lists": {"cloud": theirs}, "notes": {}}
    assert "list" not in mine.take({**again, "stamp": listed["updated"]})  # the server has it
    assert json.loads(mine.take({**again, "stamp": 1.0})["list"])["files"] == listed["files"]  # it has an older one
    note(kasa_care.backups_dir() / "20261223-030000", "mine.md", "the night care's copy")
    kasa_care.log_path().write_text("[]", encoding="utf-8")
    assert mine.take({"do": "forget"})["ok"] and not list(kasa.vault_dir().rglob("*.md")) and not (tmp_path / "sync" / "memory.json").exists()
    assert not kasa_care.backups_dir().exists() and not kasa_care.log_path().exists()
    for bad in (None, [], {}, {"do": "else"}, {"do": "merge", "lists": 5}, {"do": "merge", "notes": {sha: "%%"}}):
        assert mine.take(bad)["ok"] is False


def test_a_list_of_hers_is_read_as_a_stranger_s():
    sha = "a" * 64
    good = {"v": 1, "side": "web", "updated": 7.5, "files": {"a.md": [sha, 3, 1.0], "../../x": [sha, 3, 1.0], "run.sh": [sha, 3, 1.0]},
            "hist": {"a.md": ["b" * 64, "x"], "c.md": ["b" * 64]}, "gone": {"/etc/x": [sha, 1.0], "b.md": [sha, 1.0]}, "more": "else"}
    assert web_notes.read_list(json.dumps(good), 9.0) == {
        "v": 1, "side": "web", "updated": 7.5, "files": {"a.md": [sha, 3, 1.0]}, "hist": {"a.md": ["b" * 64]}, "gone": {"b.md": [sha, 1.0]}}
    assert web_notes.read_list(json.dumps({**good, "updated": "x"}), 9.0)["updated"] == 9.0
    large = {f"{i}.md": [f"{i:064x}", mem.MAX_FILE, 1.0] for i in range(40)}
    for bad in (None, 5, "", "{", "[" * 200_001, json.dumps({**good, "files": []}), json.dumps({**good, "files": large}), "[" * 5000):
        with pytest.raises(web_notes.Said):
            web_notes.read_list(bad, 9.0)


@server_linux
def test_one_memory_on_the_computer_in_the_cloud_and_in_the_browser(tmp_path, monkeypatch):
    from tests.test_account_web import Browser, Site, signed_up

    monkeypatch.delenv("ALICE_KASA", raising=False)  # the real engine, in the real app
    site = Site(tmp_path, launch=webapps.process_command)
    there = tmp_path / "ada-s-computer"
    try:
        pc = signed_up(site, tmp_path)
        ada, bob = Browser(site).sign_in(), Browser(site).sign_in("bob@example.com")
        account = ada.session.account
        for b in (ada, bob):
            assert b.get("/lumiere/api/state")[0] == 200
        shared = web_notes.WebNotes(site.store, tmp_path, site.server.keys, site.web.apps)
        hers, his = (webapps.home(a, tmp_path) for a in (account, bob.session.account))
        computer = mem.MemorySync(there / "kasa", there / "sync", "pc:aaaaaaaaaaaa")

        def turn():
            for _ in range(2):
                computer.run(items.ClientIO(pc, "cloud"), scope=account)
                server.run_account(site.store, tmp_path, site.server.keys, account)
                shared.run(account)
            shared.run(bob.session.account)

        def found(home, text):
            return [p.relative_to(home).as_posix() for p in home.rglob("*.md") if "memory-trash" not in str(p) and text in p.read_text(encoding="utf-8")]

        note(there / "kasa", "people/kedi.md", "The cat is called Minnoş.", at=time.time() - 5000)
        note(there / "kasa", RULES, "# Ada\n\nCall her Countess.", at=time.time() - 9000)
        turn()
        folder = next(p for p in hers.rglob("kedi.md") if "trash" not in str(p)).parent.parent
        assert (folder / RULES).read_text(encoding="utf-8").endswith("Call her Countess.") and not list(hers.rglob("*.conflict-*"))
        assert "Minnoş" in ada.get("/lumiere/api/kasa/search?q=Minno%C5%9F")[2].decode() or "kedi" in ada.get("/lumiere/api/kasa/tree")[2].decode()
        note(folder, "people/tea.md", "She drinks her tea without sugar.")
        (folder / "people/kedi.md").unlink()
        turn()
        assert (there / "kasa/people/tea.md").exists() and not (there / "kasa/people/kedi.md").exists()
        assert not found(his, "sugar") and not found(his, "Countess")
        assert shared.run(account) is False  # nothing new on either side
        assert ada.post("/lumiere/api/web/notes", {"do": "look"})[0] == 403  # only this server asks that
        # her folder is lost: no other side loses a note, and her page asks
        for i in range(30):
            note(there / "kasa", f"people/{i}.md", f"person {i}")
        turn()
        assert len(list((folder / "people").glob("*.md"))) == 31
        for p in (folder / "people").glob("*.md"):
            p.unlink()
        turn()
        assert len(list((there / "kasa/people").glob("*.md"))) == 31
        asked = json.loads(ada.get("/lumiere/api/kasa/tree")[2])["asked"]
        assert asked["n"] == 31
        assert ada.post("/lumiere/api/kasa/asked", {"id": "else", "keep": True})[0] == 409
        assert ada.post("/lumiere/api/kasa/asked", {"id": asked["id"], "keep": True})[0] == 200
        turn()
        assert len(list((folder / "people").glob("*.md"))) == 31
        assert json.loads(ada.get("/lumiere/api/kasa/tree")[2])["asked"] is None
        assert not any(w in "".join(site.logs) for w in ("tea", "sugar", "kedi", "Countess"))
        # the notes in the cloud are deleted: hers too, also when she wasn't running then
        items.write_json(items.ClientIO(pc, "cloud"), migration.FORGET, {"v": 1, "at": time.time()})
        assert shared.run(account) is False
        server.run_account(site.store, tmp_path, site.server.keys, account)
        site.web.apps.restart(account, sure=True)
        shared.run(account)
        assert not found(hers, "sugar") and not (hosts.account_home(account, tmp_path) / "sync" / migration.WEB_FORGET).exists()
        assert (there / "kasa/people/tea.md").exists()
    finally:
        site.close()


@unix
def test_what_she_sends_is_checked_before_it_reaches_the_vault(tmp_path):
    from tests.test_account_web import Browser, Site, signed_up

    site = Site(tmp_path)
    try:
        signed_up(site, tmp_path)
        account = Browser(site).sign_in().session.account
        io = items.StoreIO(site.store, account, site.server.keys, "cloud")
        said, notes = {}, web_notes.WebNotes(site.store, tmp_path, site.server.keys, site.web.apps)
        app = type("App", (), {"account": account, "limited": False, "path": None, "token": ""})()
        notes.apps = type("Apps", (), {"peek": lambda self, a: app, "log": print})()
        notes._ask = lambda app, ends, d: {"ok": True, **said[d["do"]]}
        good, evil = b"fine", b"something else"
        sha, other = (hashlib.sha256(x).hexdigest() for x in (good, evil))
        listed = {"v": 1, "side": "web", "updated": 3.0, "files": {"a.md": [sha, 4, 1.0]}, "hist": {}, "gone": {}}
        said.update(look={"on": True, "rev": "1"}, merge={"wants": ["../x", 5, sha], "list": json.dumps(listed), "rev": "1"},
                    send={"notes": {sha: base64.b64encode(evil).decode(), other: base64.b64encode(evil).decode(), "mem.m.cloud": "eA=="}})
        assert notes.run(account) is False and not any(n.startswith("mem.") for n in io.list())  # not what its name says, or not in her list
        said["send"] = {"notes": {sha: base64.b64encode(good).decode()}}
        assert notes.run(account) is True and set(io.list()) >= {mem.BLOB + sha, mem.MANIFEST + "web"}
        assert items.read(io, mem.BLOB + sha) == good and notes.run(account) is False
        notes._put[account] = (int(time.time() // 86400), web_notes.DAY)
        listed["files"]["b.md"] = [other, len(evil), 1.0]
        said.update(look={"on": True, "rev": "2"}, merge={"wants": [], "list": json.dumps(listed), "rev": "2"},
                    send={"notes": {other: base64.b64encode(evil).decode()}})
        with pytest.raises(web_notes.Said, match="a day"):
            notes.run(account)
        assert mem.BLOB + other not in io.list()
        app.limited = True
        assert notes.run(account) is False
    finally:
        site.close()
