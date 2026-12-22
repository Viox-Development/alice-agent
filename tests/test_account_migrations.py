"""The account database's numbered schema (alice/account/migrations.py): a database from before there were numbers, made
by the real old code with made-up keys (fixtures/accounts_v0.json), comes up to date with everything in it."""

from __future__ import annotations

import json
import sqlite3
import stat
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from alice.account import api as ap
from alice.account import client as cl
from alice.account import crypto, migrations, passkeys
from alice.account import passwords as pw
from alice.account import store as st
from tests import test_account_passkeys as tp
from tests.test_account_client import PASSWORD, SECRET, URL, Clock, device, fast_argon  # noqa: F401 (autouse fixture)

OLD = json.loads((Path(__file__).parent / "fixtures" / "accounts_v0.json").read_text(encoding="utf-8"))


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "accounts.sqlite3"
    db = sqlite3.connect(file)
    db.executescript("\n".join(OLD["sql"]))
    db.close()
    return file


class Server:
    """The new server on the old database, with the keys it had."""

    def __init__(self, path):
        self.clock = Clock()
        self.clock.now = OLD["now"] + 60
        self.store = st.AccountStore(path, SECRET, clock=self.clock)
        self.keys = crypto.DeviceKeys.from_bytes(bytes.fromhex(OLD["server"]))
        self.api = ap.AccountAPI(self.store, self.keys.public, clock=self.clock)
        self.api.passkeys = passkeys.Passkeys(self.api, tp.HOST, tp.CERT)

    def transport(self, method, path, headers, body):
        r = self.api.handle(method, path, headers, body, "1.2.3.4")
        return r.status, json.loads(json.dumps(r.body))


def old_client(server, tmp_path, name):
    kept = OLD["devices"][name]
    session = tmp_path / name / "session.json"
    session.parent.mkdir()
    session.write_text(kept["session"], encoding="utf-8")
    keys = crypto.DeviceKeys.from_bytes(bytes.fromhex(kept["keys"]))
    return cl.AccountClient(URL, keys, "phone" if name == "phone" else "desktop", name, transport=server.transport,
                            clock=server.clock, path=session)


def test_everyone_stays_signed_in_and_finds_everything(path, tmp_path):
    server = Server(path)
    phone, laptop = old_client(server, tmp_path, "phone"), old_client(server, tmp_path, "laptop")
    assert phone.signed_in and phone.account == OLD["account"]
    assert phone.get("cloud", "openai") == b"sk-1"
    assert phone.items("devices") == {"note": b"local", "from-laptop": b"two"}
    assert laptop.get("devices", "note") == b"local"
    laptop.put("devices", "new", b"three")
    assert phone.get("devices", "new") == b"three"
    assert {d["name"]: d["state"] for d in phone.devices() if d["state"] != "revoked"} == {"phone": "approved", "laptop": "approved"}
    # what the new version adds works on the old account
    info = phone.account_info()
    assert info["ways"]["password"] and [p["id"] for p in info["ways"]["passkeys"]] and info["usage"]["items"] == 4
    assert phone.new_recovery_code()
    server.store.close()


def test_the_password_the_recovery_code_and_the_passkey_still_work(path, tmp_path):
    server = Server(path)
    new = device(server, tmp_path, "new", "desktop")
    server.clock.now += pw.TOTP_STEP * 2
    secret = bytes.fromhex(OLD["secret"])
    assert new.sign_in("hayat", PASSWORD, pw.totp_at(secret, int(server.clock.now // pw.TOTP_STEP))) == "pending"
    new.recover(OLD["recovery"])
    assert new.get("cloud", "openai") == b"sk-1"

    auth = tp.Authenticator()
    auth.key = ec.derive_private_key(int(OLD["passkey"]["key"], 16), ec.SECP256R1())
    auth.id, auth.handle = crypto.unb64(OLD["passkey"]["id"]), OLD["passkey"]["handle"]
    browser = tp.Client(server.api)
    browser.finish(auth.reply(browser.begin()))
    server.store.close()


def test_the_new_tables_are_strict_keep_a_copy_and_drop_what_nobody_owns(path):
    st.AccountStore(path, SECRET).close()
    db = sqlite3.connect(path)
    assert migrations.version(db) == migrations.LATEST == 3
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    made = {r[0]: r[1] for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")}
    assert set(migrations._V2) <= set(made) and not [n for n in made if n.startswith("new_")]
    assert all("STRICT" in made[n] for n in migrations._V2)
    assert db.execute("SELECT count(*) FROM signins WHERE account = 'nobody'").fetchone() == (0,)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO devices (id, account, name, kind, sign, box, state, added, last_seen) "
                   "VALUES ('x', 'a', 'n', 'toaster', zeroblob(32), zeroblob(32), 'approved', 0, 0)")
    # the counters of what a vault holds are what is in it
    for account, vault, items, size in db.execute("SELECT account, vault, items, bytes FROM vaults").fetchall():
        real = db.execute("SELECT count(*), COALESCE(SUM(length(data)), 0) FROM vault_items WHERE account = ? AND vault = ?",
                          (account, vault)).fetchone()
        assert (items, size) == real and items
    db.close()

    copy = path.with_name("accounts.sqlite3.v0.bak")
    assert copy.is_file() and not copy.with_name(copy.name + ".part").exists()
    if sys.platform != "win32":
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    old = sqlite3.connect(copy)
    fresh = sqlite3.connect(":memory:")
    fresh.executescript("\n".join(OLD["sql"]))
    assert list(old.iterdump()) == list(fresh.iterdump())  # going back is putting this file in place
    old.close()
    before = copy.read_bytes()
    st.AccountStore(path, SECRET).close()  # opened again: nothing to do
    assert copy.read_bytes() == before


def test_a_crash_halfway_leaves_the_old_database_and_the_next_start_finishes(path, monkeypatch):
    def breaks(db):
        migrations._strict(db)
        raise KeyboardInterrupt

    monkeypatch.setattr(migrations, "STEPS", (migrations._first, breaks))
    with pytest.raises(KeyboardInterrupt):
        st.AccountStore(path, SECRET)
    db = sqlite3.connect(path)
    assert migrations.version(db) == 1  # step 1 only names what was there
    fresh = sqlite3.connect(":memory:")
    fresh.executescript("\n".join(OLD["sql"]))
    for table in migrations._V2:
        assert db.execute(f"SELECT * FROM {table}").fetchall() == fresh.execute(f"SELECT * FROM {table}").fetchall()
    db.close()
    monkeypatch.undo()
    st.AccountStore(path, SECRET).close()
    db = sqlite3.connect(path)
    assert migrations.version(db) == migrations.LATEST
    db.close()
    assert path.with_name("accounts.sqlite3.v0.bak").is_file()


def test_a_database_from_a_newer_alice_is_left_alone(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode = WAL")  # as the server keeps it
    db.execute("PRAGMA user_version = 99")
    db.close()
    before = path.read_bytes()
    with pytest.raises(migrations.SchemaError, match="newer ALICE"):
        st.AccountStore(path, SECRET)
    assert path.read_bytes() == before


def test_a_new_database_needs_no_copy(tmp_path):
    st.AccountStore(tmp_path / "accounts.sqlite3", SECRET).close()
    assert not list(tmp_path.glob("*.bak*"))
