"""The PC's chat list in the account's devices vault (alice/sync/chats.py, items.py, pc.py; #1050 step 7)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from alice import hosts
from alice import session as sess
from alice.account import store as st
from alice.account import vault as vt
from alice.app import account_panel as ap_
from alice.sync import chats, items, pc
from tests.test_account_client import Server, add, sign_up
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


class Counted:
    """The account API, counting the paths asked for."""

    def __init__(self, server):
        self.server, self.calls = server, []

    def __call__(self, method, path, headers, body):
        self.calls.append(path)
        return self.server.transport(method, path, headers, body)


class Old(Counted):
    """An account server from before /v1/vaults/list and /v1/vaults/get."""

    def __call__(self, method, path, headers, body):
        if path in ("/v1/vaults/list", "/v1/vaults/get"):
            self.calls.append(path)
            return 404, {"error": "not found"}
        return super().__call__(method, path, headers, body)


def save_chat(sid, prompt, answer="ok", title=None):
    sess.save(sid, [{"role": "system", "content": "s"}, {"role": "user", "content": prompt},
                    {"role": "assistant", "content": answer}], Path("."))
    if title:
        sess.set_meta(sid, title=title)


# ---------------------------------------------------------------------------------------------------- items
def test_a_large_value_is_split_into_parts_and_a_new_one_removes_the_old_parts():
    io = items.MemoryIO("devices")
    big = os.urandom(2 * items.CHUNK)  # doesn't compress: three parts
    written = items.write(io, "x", big)
    assert written == 4 and all(len(v) <= vt.MAX_ITEM for v in io.data.values())
    assert items.read(io, "x") == big
    old_parts = items.parts_of("x", io.data)
    items.write(io, "x", b"small now")
    assert items.read(io, "x") == b"small now" and not items.parts_of("x", io.data) and old_parts
    items.write(io, "x", big)
    part = items.parts_of("x", io.data)[0]
    io.data[part] = b"P" + b"\0" * 10  # a part of another write: refused, not returned half-made
    assert items.read(io, "x") is None
    items.remove(io, "x")
    assert io.data == {}


def test_item_names_that_would_clash_with_parts_are_refused():
    with pytest.raises(items.SyncError):
        items.write(items.MemoryIO(), "a~b", b"")


# ---------------------------------------------------------------------------------------------------- client
def test_the_client_gets_only_the_items_it_asks_for_in_batches(server, tmp_path, monkeypatch):
    phone, _, _ = sign_up(server, tmp_path)
    paged = Counted(server)
    phone._call = paged
    for i in range(70):
        phone.put("devices", f"k{i}", b"v%d" % i)
    listed = phone.list_items("devices")
    assert len(listed) == 70 and all(v["size"] > 0 for v in listed.values())
    paged.calls.clear()
    got = phone.get_items("devices", [f"k{i}" for i in range(70)] + ["missing"], {k: v["size"] for k, v in listed.items()})
    assert got == {f"k{i}": b"v%d" % i for i in range(70)}
    assert paged.calls.count("/v1/vaults/get") == 2 and "/v1/vaults/items" not in paged.calls
    assert "/v1/vaults" not in paged.calls  # the vault keys opened for the puts are reused, not fetched again


def test_without_the_new_routes_the_client_falls_back_to_the_whole_vault(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    phone._call = Old(server)
    phone.put("cloud", "a", b"1")
    assert set(phone.list_items("cloud")) == {"a"}
    assert phone.get_items("cloud", ["a", "b"]) == {"a": b"1"}
    assert phone._call.calls.count("/v1/vaults/items") == 2


def test_a_rotated_vault_is_opened_with_its_new_key(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop")
    phone.put("cloud", "k", b"v1")
    assert phone.get("cloud", "k") == b"v1"  # keys cached on the phone now
    third = add(server, tmp_path, laptop, secret, "third")
    laptop.revoke(third.keys.device_id)
    laptop.put("cloud", "k", b"v2")
    assert phone.get("cloud", "k") == b"v2"
    laptop2_key = laptop._vault_keys()["cloud"]
    third = add(server, tmp_path, laptop, secret, "fourth")
    laptop.revoke(third.keys.device_id)
    assert laptop._vault_keys()["cloud"] != laptop2_key
    phone.put("cloud", "k", b"v3")  # its cached key is two generations old now: put again with the current one
    assert laptop.get("cloud", "k") == b"v3"


# ---------------------------------------------------------------------------------------------------- chat list
def test_the_pc_list_reaches_the_phone_and_the_server_cant_read_it(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop", kind="pc")
    save_chat("20261217-170000-aaaa", "Rapor yaz", title="Gizli proje başlığı")
    save_chat("20261217-170100-bbbb", "ikinci sohbet")
    pusher = chats.ChatListPusher(server.clock)
    assert pusher.tick(items.ClientIO(laptop, "devices"), laptop.keys.device_id, "EV-PC")
    lists = chats.read_all(items.ClientIO(phone, "devices"))
    assert len(lists) == 1 and lists[0]["host"] == hosts.this_host() and lists[0]["name"] == "EV-PC"
    rows = {c["id"]: c for c in lists[0]["chats"]}
    assert rows["20261217-170000-aaaa"]["title"] == "Gizli proje başlığı"
    assert rows["20261217-170000-aaaa"]["messages"] == 2 and rows["20261217-170100-bbbb"]["title"] == "ikinci sohbet"
    assert all(c["host"] == hosts.this_host() and c["status"] in ("running", "idle") for c in rows.values())
    # the server stores it but holds no key to the devices vault, and the title is not in anything it saw
    stored = server.store.items(phone.account, "devices")
    assert set(stored) == {chats.item_name(hosts.this_host())}
    assert "devices" not in server.store.vault_keys(phone.account, st.SERVER)
    with pytest.raises(items.SyncError):
        items.StoreIO(server.store, phone.account, server.keys, "devices")
    raw = b"".join(body for _, _, body in server.seen) + b"".join(stored.values())
    assert "Gizli proje".encode() not in raw and b"Rapor" not in raw


def test_the_list_is_written_on_change_and_at_most_every_30_seconds(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    io = items.MemoryIO("devices")
    pusher = chats.ChatListPusher(server.clock)
    save_chat("20261217-170000-aaaa", "bir")
    assert pusher.tick(io, "d", "pc")
    server.clock.now += chats.MIN_INTERVAL + 1
    assert not pusher.tick(io, "d", "pc")  # nothing changed: nothing written
    save_chat("20261217-170200-cccc", "iki")
    server.clock.now += 5  # the last write was 36 s ago: this one goes
    assert pusher.tick(io, "d", "pc")
    save_chat("20261217-170300-dddd", "üç")
    server.clock.now += 5
    assert not pusher.tick(io, "d", "pc")  # changed, but only 5 s after the last write
    server.clock.now += chats.MIN_INTERVAL
    assert pusher.tick(io, "d", "pc")
    assert len(chats.read_all(io)[0]["chats"]) == 3


def test_after_sign_out_the_list_is_written_again_at_the_next_sign_in(server, tmp_path):
    sign_up(server, tmp_path)
    io = items.MemoryIO("devices")
    pusher = chats.ChatListPusher(server.clock)
    save_chat("20261217-170000-aaaa", "bir")
    assert pusher.tick(io, "d", "pc")
    pusher.forget(io)  # signing out removes the list
    assert chats.read_all(io) == []
    assert pusher.tick(io, "d", "pc")  # nothing changed since, but the list is gone: written again at once
    assert len(chats.read_all(io)) == 1


def test_the_newest_chat_is_picked_by_time_within_one_second():
    import os
    import time

    sess.save("20261217-170000-zzzz", [{"role": "user", "content": "eski"}], tmp_cwd := Path("."))
    sess.save("20261217-170000-aaaa", [{"role": "user", "content": "yeni"}], tmp_cwd)
    old = sess.sessions_dir() / "20261217-170000-zzzz.json"
    os.utime(old, (time.time() - 10, time.time() - 10))
    assert sess.load()[0] == "20261217-170000-aaaa"
    assert sess.list_sessions()[0][0] == "20261217-170000-aaaa"


def test_a_list_that_names_another_host_is_dropped():
    io = items.MemoryIO("devices")
    items.write_json(io, "chats.pc:aaaaaaaaaaaa", {"v": 1, "host": "pc:bbbbbbbbbbbb", "chats": [{"id": "x"}]})
    items.write_json(io, "chats.pc:cccccccccccc", {"v": 1, "host": "pc:cccccccccccc", "updated": 5,
                                                   "chats": [{"id": "y", "status": "weird", "extra": 1}, "junk"]})
    lists = chats.read_all(io)
    assert [p["host"] for p in lists] == ["pc:cccccccccccc"]
    assert lists[0]["chats"] == [{"id": "y", "title": "", "host": "pc:cccccccccccc", "status": "idle", "last": 0.0,
                                  "messages": 0, "kind": "chat", "pinned": False}]


def test_new_chat_ids_dont_clash_with_another_host_in_the_same_second():
    from unittest import mock

    with mock.patch.object(sess, "_issued", set()):
        here = sess.new_session_id()
    with mock.patch.object(sess, "_issued", set()):  # another host: knows nothing of the first one's ids
        there = sess.new_session_id()
    assert here != there and len(here) == 20 and here[15] == "-"


# ---------------------------------------------------------------------------------------------------- PC job
def test_the_pc_job_writes_only_when_signed_in_and_approved(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop", kind="pc")
    save_chat("20261217-170000-aaaa", "bir")
    current: dict[str, Any] = {"c": None}
    job = pc.PcSync(client=lambda: current["c"], clock=server.clock)
    assert job.run_once() == {"signed_in": False}
    current["c"] = laptop
    assert job.run_once()["chats"] is True
    assert chats.read_all(items.ClientIO(phone, "devices"))[0]["chats"][0]["id"] == "20261217-170000-aaaa"
    pc.forget(laptop)
    assert chats.read_all(items.ClientIO(phone, "devices")) == []


def test_panels_without_a_test_transport_share_one_client():
    a, b = ap_.AccountPanel(), ap_.shared()
    assert a._h is b._h
    assert ap_.AccountPanel(transport=lambda url: None)._h is not a._h


def test_the_account_page_lists_the_pc_chats(server, tmp_path, monkeypatch):
    from tests.test_account_panel import key_file, panel  # noqa: F401
    from tests.test_account_panel import sign_up as panel_sign_up

    key = tmp_path / "secrets" / "device.key"
    key.parent.mkdir()
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    monkeypatch.setenv("ALICE_KEY_FILE", str(key))
    from alice.account import device

    device.forget_cache()
    try:
        p = panel(server)
        panel_sign_up(server, p)
        save_chat("20261217-170000-aaaa", "bir", title="Başlık")
        c = p.client()
        assert c is not None
        chats.ChatListPusher(server.clock).tick(items.ClientIO(c, "devices"), c.keys.device_id, "EV-PC")
        got = p.action("chats", {})
        assert got["ok"] and got["pcs"][0]["count"] == 1 and got["chats"][0]["title"] == "Başlık"
        assert got["chats"][0]["pc_name"] == "EV-PC"
        assert p.action("sign_out", {})["ok"]
        assert server.store.items(c.account, "devices") == {}  # the PC's list left with it
    finally:
        device.forget_cache()


def test_a_large_value_goes_through_the_real_account_api(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    io = items.ClientIO(phone, "cloud")
    value = os.urandom(1_600_000)  # doesn't compress: three parts of the largest size
    items.write(io, "big", value)
    assert len([n for n in io.list() if n.startswith("big~")]) == 3
    assert items.read(io, "big") == value
