"""What a stranger or a broken program can send the account server without hurting it or anyone else (#1054): requests that
aren't JSON, never end or are too many; limits by network; a device log, queues and vaults that can't grow for ever; keys
that heal old accounts but can't be spoiled. Everything runs on servers made here."""

from __future__ import annotations

import json
import socket
import sqlite3
import threading
import time
from contextlib import contextmanager

import pytest

from alice import cloud, hosts
from alice.account import api as ap
from alice.account import client as cl
from alice.account import crypto, gateway, mailer, serve, vault
from alice.account import devicelog as dl
from alice.account import passwords as pw
from alice.account import store as st
from alice.sync import server as sync_server
from tests.test_account_client import PASSWORD, Server, add, device, fast_argon, sign_up  # noqa: F401 (autouse fixture)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


# --------------------------------------------------------------------------------------------------------- requests
@pytest.mark.parametrize("body", [
    b'{"a":' + b"[" * 100_000, b'{"a":' + b"9" * 5000 + b"}", b'{"a":"\\ud800"}', b'{"a":"\xed\xa0\x80"}', b"[1]", b"nope",
    b'{"a":[' + b"1," * (ap.MAX_VALUES + 1) + b"1]}", "{}".encode("utf-16")],
    # by name: pytest would write the bytes themselves into the id (tests/conftest.py)
    ids=["deep", "long-number", "surrogate-escape", "surrogate-bytes", "list", "not-json", "many-values", "utf-16"])
def test_a_body_that_isnt_plain_json_gets_a_400(server, body):
    with pytest.raises(ValueError) if body != b"[1]" else _nothing():
        ap.load_json(body)
    assert server.api.handle("POST", "/v1/signin", {}, body[:ap.SMALL_BODY], "a").status == 400


@contextmanager
def _nothing():
    yield


def test_odd_headers_and_codes_are_refused_and_a_bug_answers_500(server, capsys, monkeypatch):
    keys = crypto.DeviceKeys.generate()
    fields = {"device": keys.public.to_dict(), "device_name": "x", "kind": "pc"}
    body = json.dumps(fields).encode()
    for stamp in ("\xb2", "9" * 5000, "-1", ""):
        head = {**ap.sign_request(keys, "POST", "/v1/link/begin", body, now=server.clock.now), "X-Alice-Time": stamp}
        assert server.api.handle("POST", "/v1/link/begin", head, body, "a").status == 401
    assert pw.check_totp(b"t" * 20, "１２３４５６") is None and pw.check_totp(b"t" * 20, "²²²²²²") is None

    def broken(*_a):
        raise RuntimeError("someone's secret")

    monkeypatch.setattr(server.api, "_server", broken)
    r = server.api.handle("GET", "/v1/server", {}, b"", "a")
    assert r.status == 500 and "secret" not in json.dumps(r.body) + capsys.readouterr().err


def test_only_a_signed_in_device_may_send_much(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    big = b'{"a":"' + b"x" * ap.SMALL_BODY + b'"}'
    session = {"Authorization": "Bearer " + phone._tokens["access"]}
    assert server.api.handle("POST", "/v1/signin", {}, big, "a").status == 413
    assert server.api.handle("POST", "/v1/vaults/put", {"Authorization": "Bearer x"}, big, "a").status == 401
    assert server.api.handle("POST", "/v1/nothing", session, big, "a").status == 404
    assert server.api.handle("POST", "/v1/nothing", session, b"x" * (ap.MAX_BODY + 1), "a").status == 413


@pytest.mark.parametrize("address, stands_for", [
    ("1.2.3.4", "1.2.3.4"), ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"), ("2001:db8:1:2::9", "2001:db8:1:2::/64"),
    ("2001:db8:1:3::9", "2001:db8:1:3::/64"), ("::ffff:1.2.3.4", "1.2.3.4"), ("::1", "::1"), ("fe80::1%eth0", "fe80::/64"),
    ("odd" * 40, ("odd" * 40)[:64])])
def test_an_ipv6_network_is_one_address(address, stands_for):
    assert ap.network(address) == stands_for


@contextmanager
def serving(server, **kw):
    httpd = ap.make_server(server.api, port=0, **kw)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()


def talk(port, data, wait=10.0):
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
        s.sendall(data)
        got = b""
        while part := s.recv(65536):
            got += part
        return got


def test_the_edge_takes_the_network_of_an_address_from_the_proxy(server, monkeypatch):
    seen = []
    monkeypatch.setattr(server.api, "handle", lambda m, p, h, b, address: seen.append(address) or ap.Response(200, {}))
    with serving(server, trust_proxy=True) as port:
        talk(port, b"GET /v1/server HTTP/1.0\r\nX-Forwarded-For: 9.9.9.9, 2001:db8:1:2:3:4:5:6\r\n\r\n")
    assert seen == ["2001:db8:1:2::/64"]


def test_a_request_that_trickles_in_is_cut_off(server, monkeypatch):
    monkeypatch.setattr(ap, "REQUEST_TIME", 0.6)
    with serving(server) as port:
        for start in (b"POST /v1/signin HTTP/1.0\r\nContent-Length: 1000\r\n\r\n", b"GET /v1/server HT"):
            with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
                s.sendall(start)
                t = time.monotonic()
                try:
                    while time.monotonic() - t < 8:
                        s.sendall(b"x")  # always something, never enough
                        time.sleep(0.05)
                except OSError:
                    pass  # cut off, as it should be
                assert time.monotonic() - t < 5
        assert b" 200 " in talk(port, b"GET /v1/server HTTP/1.0\r\n\r\n")


def test_a_large_request_without_a_session_is_refused_before_it_is_read(server):
    with serving(server) as port:
        head = f"POST /v1/signin HTTP/1.0\r\nContent-Length: {ap.SMALL_BODY + 1}\r\n"
        assert b" 413 " in talk(port, head.encode() + b"\r\n")
        body = b"x" * (ap.SMALL_BODY + 1)  # one whose session ran out sends it all and is told to sign in again
        assert b" 401 " in talk(port, head.encode() + b"Authorization: Bearer old\r\n\r\n" + body)


def test_connections_and_large_bodies_are_capped(server, monkeypatch):
    monkeypatch.setattr(ap, "MAX_CONNECTIONS", 3)
    with serving(server) as port:
        idle = [socket.create_connection(("127.0.0.1", port), timeout=10) for _ in range(3)]
        time.sleep(0.3)
        try:
            assert talk(port, b"GET /v1/server HTTP/1.0\r\n\r\n") == b""
        except OSError:
            pass  # closed at once, too
        for s in idle:
            s.close()
        for _ in range(100):
            time.sleep(0.05)
            try:
                if b" 200 " in talk(port, b"GET /v1/server HTTP/1.0\r\n\r\n"):
                    break
            except OSError:
                pass  # no place free yet: ask again
        else:
            raise AssertionError("the places weren't given back")
    crowd = ap._Crowd()
    monkeypatch.setattr(ap, "BODY_WAIT", 0.05)
    monkeypatch.setattr(ap, "MAX_FROM_ADDRESS", 1)
    with crowd.body(ap.BODIES) as first, crowd.body(ap.SMALL_BODY + 1) as second, crowd.body(10) as small:
        assert (first, second, small) == (True, False, True)
    with crowd.body(ap.BODIES) as again, crowd.place("a") as one, crowd.place("a") as two, crowd.place("b") as other:
        assert (again, one, two, other) == (True, True, False, True)
    assert not crowd._from and not crowd._bytes


# --------------------------------------------------------------------------------------------------------- database
def test_a_busy_database_doesnt_keep_the_lock(server, tmp_path):
    server.store._db.execute("PRAGMA busy_timeout = 10")
    other = sqlite3.connect(tmp_path / "accounts.sqlite3", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    failed = []

    def write():
        try:
            server.store.attempt("x", "y", 1, 60)
        except sqlite3.OperationalError as e:
            failed.append(e)

    t = threading.Thread(target=write)
    t.start()
    t.join(5)
    other.execute("ROLLBACK")
    other.close()
    got = []
    t = threading.Thread(target=lambda: got.append(server.store.attempt("x", "y", 1, 60)), daemon=True)
    t.start()
    t.join(5)
    assert failed and got == [True]


def test_passwords_of_new_accounts_wait_their_turn_too(server, monkeypatch):
    monkeypatch.setattr(st, "HASH_WAIT", 0.05)
    now = pw.totp_at(b"t" * 20, int(server.clock.now // 30))
    with st._hashing(), st._hashing():
        with pytest.raises(st.LimitError, match="busy"):
            server.store.new_password("hayat", PASSWORD, b"t" * 20, now)
    assert server.store.new_password("hayat", PASSWORD, b"t" * 20, now)


def test_a_thief_who_waits_cant_use_up_the_owners_recovery_tries(server, tmp_path):
    _, secret, recovery = sign_up(server, tmp_path)
    thief, owner = device(server, tmp_path, "thief"), device(server, tmp_path, "owner")
    for d in (thief, owner):
        d.sign_in("hayat", PASSWORD, server.code(secret))
    for _ in range(st.APPROVAL_TRIES + 1):
        with pytest.raises(cl.AccountClientError):
            thief._request("POST", "/v1/recovery", {"verifier": crypto.b64(b"0" * 32), "record": {}})
    owner.recover(recovery)
    assert owner.state == "approved"
    owner.new_recovery_code()  # the code itself was the proof
    server.clock.now += 3600
    with pytest.raises(cl.AccountClientError, match="Confirm"):
        owner.new_recovery_code()


# ------------------------------------------------------------------------------------------------------- device log
def test_one_more_entry_costs_one_check_and_the_log_has_an_end(server, tmp_path, monkeypatch):
    phone, _, _ = sign_up(server, tmp_path)
    checks = []
    real = dl.check
    phone.new_recovery_code()

    def appended():
        state = phone.log_state()
        record = phone._entry("recovery", keys=crypto.DeviceKeys.generate().public)
        monkeypatch.setattr(dl, "check", lambda s, r: checks.append(1) or real(s, r))
        checks.clear()
        with server.store._tx() as db:
            server.store._append(db, phone.account, record, "recovery", "", phone.keys.device_id)
        monkeypatch.setattr(dl, "check", real)
        return state.seq

    for _ in range(5):
        appended()
        assert len(checks) <= 2  # the last entry, once, and the new one; not the whole log
    server.store._db.execute("DELETE FROM device_log WHERE seq = (SELECT MAX(seq) FROM device_log)")  # not what was seen
    with server.store._tx() as db:
        assert server.store._log_state(db, phone.account).seq == len(server.store.device_log(phone.account))
    seq = len(server.store.device_log(phone.account))
    monkeypatch.setattr(st, "MAX_LOG", seq)
    phone._pin = None
    with pytest.raises(cl.AccountClientError, match="list of devices is full"):
        phone.new_recovery_code()


def test_the_device_log_grows_only_so_fast(server, tmp_path, monkeypatch):
    phone, secret, _ = sign_up(server, tmp_path)
    late = device(server, tmp_path, "late")
    late.sign_in("hayat", PASSWORD, server.code(secret))
    shown = late.approval_text()
    monkeypatch.setattr(st, "LOG_WRITES", 3)
    with pytest.raises(cl.AccountClientError) as e:
        for _ in range(5):
            phone.new_recovery_code()
    assert e.value.status == 429
    with pytest.raises(cl.AccountClientError) as e:
        phone.approve(late.keys.device_id, shown["code"], shown["fingerprint"])
    assert e.value.status == 429  # said as it is, not as a wrong signature


def test_true_and_a_float_are_not_numbers_in_the_device_log():
    keys = crypto.DeviceKeys.generate()
    entry = json.loads(dl.root("acc_1", keys, "pc")["e"])
    for change in ({"v": True}, {"v": 1.0}, {"seq": False}, {"seq": 0.0}):
        text = dl._canonical({**entry, **change})
        with pytest.raises(dl.LogError):
            dl.check(dl.State("acc_1"), {"e": text, "s": crypto.b64(keys.sign(dl.CONTEXT, text.encode()))})


# ------------------------------------------------------------------------------------------------- devices and vaults
def test_only_so_many_devices_wait_and_the_oldest_makes_room(server, tmp_path, monkeypatch):
    phone, secret, _ = sign_up(server, tmp_path)
    monkeypatch.setattr(st, "MAX_WAITING", 2)
    waiting = []
    for n in range(4):
        d = device(server, tmp_path, f"w{n}")
        d.sign_in("hayat", PASSWORD, server.code(secret))
        waiting.append(d.keys.device_id)
        if n == 1:
            d.ask_reset()  # this one waits for something: it stays
        server.clock.now += 60
    left = {d["id"] for d in phone.devices() if d["state"] == "pending"}
    assert left == {waiting[1], waiting[3]}
    server.clock.now += st.WAITING_KEPT
    server.store.tidy()
    assert [d.state for d in server.store.devices(phone.account)] == ["approved"]


def test_an_account_has_only_so_many_approved_devices(server, tmp_path, monkeypatch):
    phone, secret, _ = sign_up(server, tmp_path)
    monkeypatch.setattr(st, "MAX_DEVICES", 2)
    add(server, tmp_path, phone, secret, "two")
    with pytest.raises(cl.AccountClientError, match="Remove one first"):
        add(server, tmp_path, phone, secret, "three")


def test_nothing_big_hides_beside_the_quota(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    big = crypto.b64(b"x" * (st.MAX_WRAPPED + 1))
    with pytest.raises(cl.AccountClientError, match="wrapped vault key"):
        phone._request("POST", "/v1/vaults/keys", {"device": phone.keys.device_id, "keys": {"cloud": big}})
    record = phone._entry("recovery", keys=crypto.DeviceKeys.generate().public)
    with pytest.raises(cl.AccountClientError, match="wrapped vault key"):
        phone._request("POST", "/v1/recovery/replace", {"recovery": {"cloud": big, "devices": big},
                                                        "verifier": crypto.b64(b"1" * 32), "record": record})


def test_a_full_disk_takes_nothing_new_but_lets_go(server, tmp_path, monkeypatch):
    phone, _, _ = sign_up(server, tmp_path)
    phone.put("cloud", "a", b"1")
    monkeypatch.setattr(st, "DISK_AGE", 0.0)
    monkeypatch.setattr(st.shutil, "disk_usage", lambda _p: type("U", (), {"free": st.DISK_FLOOR - 1}))
    with pytest.raises(cl.AccountClientError) as e:
        phone.put("cloud", "b", b"2")
    assert e.value.status == 507
    phone.delete("cloud", "a")
    assert server.api.links.offered()["signup"] == "full"
    with pytest.raises(st.FullError):
        server.store.create(crypto.DeviceKeys.generate().public, "x", "pc", "a", identities=[st.Identity("email", b"1" * 32, "x")])


def test_an_account_that_signed_up_by_itself_gets_less_room(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    limits = st.VaultLimits.from_table({"new_account_vault_max_bytes": 300})
    small = limits.for_new_account()
    assert small.vault_max_bytes == 300 and small.vault_max_items == 20_000 < limits.vault_max_items
    server.store.limits_for = lambda account: small if account == phone.account else limits
    assert server.store.usage(phone.account)["most_bytes"] == 300 and server.store.usage("acc_x")["most_bytes"] > 300
    with pytest.raises(cl.AccountClientError) as e:
        phone.put("cloud", "a", b"x" * 400)
    assert e.value.status == 507


def test_messages_waiting_are_limited_for_an_account_and_for_all(monkeypatch):
    monkeypatch.setattr(gateway, "ACCOUNT_BYTES", 100)
    monkeypatch.setattr(gateway, "ALL_BYTES", 150)
    monkeypatch.setattr(gateway.ev, "route", lambda e: e)
    now = [0.0]
    g = gateway.Gateway(clock=lambda: now[0], ttl=10)
    g.send("a", "x", ("a", "x", "one"), 60)
    with pytest.raises(gateway.GatewayError):
        g.send("a", "x", ("a", "x", "two"), 60)  # another device of the same account
    g.send("b", "x", ("b", "x", "one"), 60)
    with pytest.raises(gateway.GatewayError):
        g.send("c", "x", ("c", "x", "one"), 60)
    now[0] = 11.0  # what nobody collected no longer counts
    g.send("c", "x", ("c", "x", "one"), 100)
    assert sum(g._sizes.values()) == 100 and set(g._queues) == {("c", "one")}


def test_keys_without_a_signature_are_healed_and_signed_ones_cant_be_spoiled(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop", "pc")
    third = add(server, tmp_path, phone, secret, "third", "pc")
    rows = "SELECT wrapped, by, proof FROM vault_keys WHERE device = ? AND vault = 'cloud'"

    def held():
        return server.store._row(rows, (laptop.keys.device_id,))

    good = held()
    assert good[1] == phone.keys.device_id and good[2]
    junk = {"device": laptop.keys.device_id, "keys": {"cloud": crypto.b64(b"junk")}}
    third._request("POST", "/v1/vaults/keys", junk)  # without a signature, as an ALICE from before would
    assert held() == good
    signed = third.keys.sign("vault-wrap", vault.wrap_message(third.account, "cloud", 1, laptop.keys.device_id, b"junk"))
    third._request("POST", "/v1/vaults/keys", {**junk, "proofs": {"cloud": crypto.b64(signed)}})
    assert held() == good  # signed or not: these keys are fine as they are
    with pytest.raises(cl.AccountClientError, match="signature of a vault key"):
        server.store._db.execute("UPDATE vault_keys SET proof = NULL, by = ''")
        third._request("POST", "/v1/vaults/keys", {**junk, "proofs": {"cloud": crypto.b64(b"0" * 64)}})
    held_keys = {n: vault.unwrap(phone.keys, phone.account, n, g, w)
                 for n, (g, w) in server.store.vault_keys(phone.account, phone.keys.device_id).items()}
    phone._give_keys(laptop.keys.device_id, laptop.keys.public, "pc", held_keys)
    assert held()[1] == phone.keys.device_id and held()[2]


def test_mailboxes_are_counted_as_one_whatever_they_are_called():
    same = {mailer.mailbox(a) for a in ("a.d.a@gmail.com", "ada+x@googlemail.com", "ada@gmail.com")}
    assert same == {"ada@gmail.com"}
    assert mailer.mailbox("a.da+x@example.com") == "a.da@example.com" and mailer.mailbox("+x@example.com") == "+x@example.com"


def test_an_account_nobody_set_up_goes_and_one_that_is_used_stays(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    half = [server.store.create(crypto.DeviceKeys.generate().public, "x", "pc", "a",
                                identities=[st.Identity("email", bytes([n]) * 32, "x")])[0] for n in range(2)]
    server.clock.now += st.UNUSED_KEPT + 1
    server.store._db.execute("UPDATE devices SET last_seen = ? WHERE account = ?", (server.clock.now, half[1]))
    assert server.store.unused_accounts() == [half[0]] and phone.account not in half


# ---------------------------------------------------------------------------------------- the account's folder and rows
def with_folder(server, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    server.api.app_root = root
    server.api._on_remove = lambda a: cloud.mark_removed(a, root)
    server.api._on_empty = lambda a: cloud.empty_account(a, root, wait=0)
    server.api._on_emptied = lambda a: cloud.reopen_account(a, root)
    return root, cloud.Supervisor(root, log=lambda _line: None, idle=600.0)


def test_tidying_removes_what_nobody_set_up_but_never_chats(server, tmp_path):
    root, _ = with_folder(server, tmp_path)
    made = [server.store.create(crypto.DeviceKeys.generate().public, "x", "pc", "a",
                                identities=[st.Identity("email", bytes([n]) * 32, "x")])[0] for n in range(2)]
    for account in made:
        (cloud.add_account(account, root) / "sessions").mkdir()
    (hosts.account_home(made[1], root) / "sessions" / "chat.json").write_text("{}")
    server.clock.now += st.UNUSED_KEPT + 1
    serve.tidy(server.api)
    assert [r[0] for r in server.store._rows("SELECT id FROM accounts")] == [made[1]]
    assert hosts.is_removed(made[0], root) and not hosts.is_closed(made[1], root)


def test_a_start_over_that_stopped_halfway_is_finished(server, tmp_path):
    root, sup = with_folder(server, tmp_path)
    phone, secret, _ = sign_up(server, tmp_path)
    home = cloud.add_account(phone.account, root)
    (home / "chat").write_text("secret")
    late = device(server, tmp_path, "late")
    late.sign_in("hayat", PASSWORD, server.code(secret))
    late.ask_reset()
    server.clock.now += st.RESET_WAIT + 60
    late.sign_in("hayat", PASSWORD, server.code(secret))
    with pytest.raises(cl.AccountClientError) as e:
        late.start_over()
    assert e.value.code == "wait"
    sup.finish_removals(lambda _a: None)
    serve.tidy(server.api)
    assert hosts.is_closed(phone.account, root)  # its device may still ask again
    server.clock.now += serve.HALFWAY + 1
    serve.tidy(server.api)
    assert not hosts.is_closed(phone.account, root) and list(home.iterdir()) == []
    assert [d.state for d in server.store.devices(phone.account)] == ["approved"]
    cloud.empty_account(phone.account, root, wait=0)  # the server stopped between the rows and the folder
    sup.finish_removals(lambda _a: None)
    serve.tidy(server.api)
    assert not hosts.is_closed(phone.account, root)


def test_a_sync_pass_never_writes_into_an_account_that_was_deleted_meanwhile(server, tmp_path, monkeypatch):
    root, sup = with_folder(server, tmp_path)
    phone, _, _ = sign_up(server, tmp_path)
    account = phone.account
    home = cloud.add_account(account, root)
    reading, go = threading.Event(), threading.Event()

    def slow(*_a, **_k):
        reading.set()
        go.wait(10)
        (home / "kasa").mkdir(parents=True, exist_ok=True)
        raise OSError("enough")

    monkeypatch.setattr(sync_server.mem.MemorySync, "run", slow)
    monkeypatch.setattr(sync_server.lg.LoginSync, "run", slow)
    syncing = threading.Thread(target=lambda: sync_server.ServerSync(server.store, root, server.keys).run_once())
    syncing.start()
    assert reading.wait(10)
    deleting = threading.Thread(target=phone.delete_account)
    deleting.start()
    deleting.join(0.3)
    sup.finish_removals(lambda _a: None)
    assert deleting.is_alive() and home.exists()  # the pass goes first
    go.set()
    deleting.join(10)
    syncing.join(10)
    sup.finish_removals(lambda _a: None)
    assert not home.exists() and sync_server.run_account(server.store, root, server.keys, account) == {"skipped": True}
