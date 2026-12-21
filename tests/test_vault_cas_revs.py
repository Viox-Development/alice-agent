"""#1284: conditional vault writes (expect, 409 when the item changed since it was read) and item revisions (a side
refuses an older copy of an item it already saw newer, so the server can't roll an item back)."""

from __future__ import annotations

import hashlib
import json
import zlib

import pytest

from alice.account import store as st
from alice.sync import items
from tests.test_account_client import Server, add, sign_up
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --------------------------------------------------------------------------------------------- server and client
def test_the_server_refuses_a_write_or_delete_based_on_an_old_read(tmp_path):
    server = Server(tmp_path)
    try:
        phone, secret, _ = sign_up(server, tmp_path)
        laptop = add(server, tmp_path, phone, secret, "laptop", kind="pc")
        phone.put("cloud", "x", b"one")
        assert laptop.get("cloud", "x") == b"one"
        seen = laptop.digests[("cloud", "x")]
        phone.put("cloud", "x", b"two")  # another device writes meanwhile
        with pytest.raises(Exception) as e:
            laptop.put("cloud", "x", b"laptop's", expect=seen)
        assert getattr(e.value, "status", None) == 409
        with pytest.raises(Exception) as e:
            laptop.delete("cloud", "x", expect=seen)
        assert getattr(e.value, "status", None) == 409
        assert phone.get("cloud", "x") == b"two"  # untouched
        # read again: the write goes through
        assert laptop.get("cloud", "x") == b"two"
        laptop.put("cloud", "x", b"three", expect=laptop.digests[("cloud", "x")])
        assert phone.get("cloud", "x") == b"three"
        # "" means "must not exist yet"
        laptop.put("cloud", "new", b"n", expect="")
        with pytest.raises(Exception) as e:
            phone.put("cloud", "new", b"m", expect="")
        assert getattr(e.value, "status", None) == 409
        # with no expect a write is as before (older devices keep working)
        phone.put("cloud", "new", b"m")
        assert laptop.get("cloud", "new") == b"m"
    finally:
        server.store.close()


def test_a_malformed_expect_is_a_bad_request(tmp_path):
    server = Server(tmp_path)
    try:
        phone, _secret, _ = sign_up(server, tmp_path)
        for bad in ("zz", "A" * 64, 5):
            with pytest.raises(Exception) as e:
                phone._request("POST", "/v1/vaults/put", {"vault": "cloud", "name": "x", "data": "AAAA",
                                                          "expect": bad})
            assert getattr(e.value, "status", None) == 400
    finally:
        server.store.close()


def test_the_store_checks_expect_inside_the_write(tmp_path):
    server = Server(tmp_path)
    try:
        phone, _secret, _ = sign_up(server, tmp_path)
        io = items.StoreIO(server.store, phone.account, server.keys)
        items.write(io, "a", b"server's")
        other = items.StoreIO(server.store, phone.account, server.keys)  # another pass that read it before
        assert items.read(other, "a") == b"server's"
        items.write(io, "a", b"newer")
        with pytest.raises(items.ConflictError):
            items.write(other, "a", b"older pass")
        with pytest.raises(items.ConflictError):
            items.remove(other, "a")
        assert items.read(io, "a") == b"newer"
        with pytest.raises(st.ConflictError):
            server.store.delete_item(phone.account, st.SERVER, "cloud", "a", expect=_sha(b"not it"))
    finally:
        server.store.close()


# ----------------------------------------------------------------------------------------------- items layer
def test_a_write_after_a_read_is_refused_when_another_side_wrote_meanwhile():
    io = items.MemoryIO()
    items.write(io, "x", b"v1")
    a, b = items.MemoryIO(), items.MemoryIO()
    a.data = b.data = io.data  # two sides of one vault
    assert items.read(a, "x") == items.read(b, "x") == b"v1"
    items.write(b, "x", b"b's")
    with pytest.raises(items.ConflictError):
        items.write(a, "x", b"a's")
    assert items.read(b, "x") == b"b's"
    assert items.read(a, "x") == b"b's"  # the next pass reads and may write again
    items.write(a, "x", b"a's after reading")
    assert items.read(b, "x") == b"a's after reading"


def test_a_refused_large_write_keeps_the_old_value_whole():
    shared: dict[str, bytes] = {}
    a, b = items.MemoryIO(), items.MemoryIO()
    a.data = b.data = shared
    import os

    noise1, noise2 = os.urandom(2 * items.CHUNK), os.urandom(2 * items.CHUNK)  # incompressible: several parts
    items.write(a, "big", noise1)
    assert items.read(b, "big") == noise1 and items.read(a, "big") == noise1
    items.write(b, "big", noise2)
    with pytest.raises(items.ConflictError):
        items.write(a, "big", os.urandom(2 * items.CHUNK))
    assert items.read(b, "big") == noise2  # the refused write's head never went in, the parts it pointed at stay


def test_an_older_copy_handed_back_is_refused():
    io = items.MemoryIO()
    items.write(io, "login", b"old token")
    old = dict(io.data)
    assert items.read(io, "login") == b"old token"
    items.write(io, "login", b"new token")
    assert items.read(io, "login") == b"new token"
    io.data.update(old)  # the server puts the older ciphertext back
    assert items.read(io, "login") is None
    io.data.pop("login")  # deleted and written again later by a side that never saw it: newer by the clock
    fresh = items.MemoryIO()
    fresh.data = io.data
    import time

    time.sleep(0.01)  # later than the copies io saw
    items.write(fresh, "login", b"made again")
    assert items.read(io, "login") == b"made again"


def test_heads_from_before_revisions_still_read_until_a_newer_one_was_seen():
    io = items.MemoryIO()
    io.data["old"] = b"Z" + zlib.compress(b"legacy")
    assert items.read(io, "old") == b"legacy"
    items.write(io, "old", b"with a rev")
    assert items.read(io, "old") == b"with a rev"
    io.data["old"] = b"Z" + zlib.compress(b"legacy")  # a pre-revision copy after a revision was seen: a rollback
    assert items.read(io, "old") is None


def test_the_book_is_kept_per_account_and_skips_untracked_names(tmp_path):
    path = tmp_path / "revs-cloud.json"
    book = items.RevBook(path, "acc1", untracked=("mem.b.",))
    book.see("a", 5)
    book.see("mem.b.123", 9)
    book.save()
    assert json.loads(path.read_text())["revs"] == {"a": 5}
    assert items.RevBook(path, "acc1").get("a") == 5
    assert items.RevBook(path, "acc2").get("a") == 0  # another account: nothing seen yet
    io = items.MemoryIO()
    io.book = items.RevBook(path, "acc1", untracked=("mem.b.",))
    items.write(io, "mem.b.123", b"blob")
    assert items.read(io, "mem.b.123") == b"blob"


def test_a_client_io_turns_the_servers_409_into_a_conflict():
    class Refusing:
        digests = {("cloud", "x"): "d" * 64}

        def put(self, vault, name, value=None, expect=None):
            e = Exception("changed")
            e.status = 409  # type: ignore[attr-defined]
            raise e

        delete = put

    io = items.ClientIO(Refusing(), "cloud")
    assert io.seen("x") == "d" * 64
    with pytest.raises(items.ConflictError):
        io.put("x", b"v", expect="d" * 64)
    with pytest.raises(items.ConflictError):
        io.delete("x", expect="d" * 64)


def test_logins_refreshed_on_two_pcs_still_settle_with_revisions(tmp_path):
    """The login sync over items with revisions and conditional writes: same outcome as before #1284."""
    from tests.test_sync_logins import CLAUDE, World, auth, put

    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth("rt-1"))
    w.everyone()
    put(w.pc1, CLAUDE, auth("rt-pc1", expired="2026-12-19T10:00:00Z"))
    put(w.pc2, CLAUDE, auth("rt-pc2", expired="2026-12-20T10:00:00Z"))
    w.everyone(rounds=3)
    assert w.files(w.pc1) == w.files(w.pc2) == w.files(w.server)
