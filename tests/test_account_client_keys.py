"""What a device does for the others' vault keys, and what it does when the server or a step in the middle lets it down
(alice/account/client.py): keys without a signature, removals cut off halfway, a server that hides one, answers of the
moment."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from alice.account import client as cl
from alice.account import crypto
from tests.test_account_client import device, fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_link import by_mail, server  # noqa: F401 (fixture)


@pytest.fixture
def pair(server, tmp_path):  # noqa: F811
    """(server, PC, its recovery code, phone), both approved, one item in each vault."""
    pc, phone = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "phone")
    by_mail(server, pc)
    recovery = pc.set_up()
    pc.put("devices", "k", b"v")
    pc.put("cloud", "k", b"c")
    by_mail(server, phone)
    let_in(pc, phone)
    return server, pc, recovery, phone


def let_in(pc, other):
    shown = other.approval_text()
    pc.approve(other.keys.device_id, shown["code"], shown["fingerprint"])
    assert other.refresh_state() == "approved"


def sql(server, text, *args):  # noqa: F811
    server.store._db.execute(text, args)


def over(client, change):
    """Every answer to this client goes through change(path, status, answer)."""
    real = client._call

    def call(method, path, headers, body):
        status, answer = real(method, path, headers, body)
        return change(path, status, answer) or (status, answer)

    client._call = call


def count(client, *paths):
    seen = []
    real = client._call

    def call(method, path, headers, body):
        if path in paths:
            seen.append((path, json.loads(body or b"{}")))
        return real(method, path, headers, body)

    client._call = call
    return seen


# Keys that came without a signature -----------------------------------------------------------------------------------
def test_a_phone_let_in_before_the_signatures_gets_its_keys_again_from_the_pc(pair):
    server, pc, _, phone = pair  # noqa: F811
    sql(server, "UPDATE vault_keys SET proof = NULL WHERE device = ?", phone.keys.device_id)
    phone._held = None
    with pytest.raises(cl.AccountClientError, match="signed"):  # nothing unsigned is taken, also when it is right
        phone.get("devices", "k")
    pc._shared = ""  # the update that brings share_keys()
    assert pc.share_keys() == 2  # the phone, and this PC's own
    assert phone.get("devices", "k") == b"v" and phone.get("cloud", "k") == b"c"
    sent = count(pc, "/v1/vaults/keys")
    assert pc.share_keys() == 0 and sent == []  # once for these devices and keys


def test_the_keys_go_out_again_when_a_device_or_a_key_changes(pair, tmp_path):
    server, pc, recovery, phone = pair  # noqa: F811
    pc.share_keys()
    laptop = device(server, tmp_path, "laptop", "pc")
    by_mail(server, laptop)
    sent = count(pc, "/v1/vaults/keys")
    let_in(pc, laptop)  # approve() does it by itself
    assert {b["device"] for _, b in sent} == {pc.keys.device_id, phone.keys.device_id, laptop.keys.device_id}
    pc.revoke(laptop.keys.device_id, recovery)
    # an ALICE from before the signatures may have been the one that rotated
    sql(server, "UPDATE vault_keys SET proof = NULL WHERE device = ?", phone.keys.device_id)
    assert pc.share_keys() == 2
    phone._held = None
    assert phone.get("devices", "k") == b"v"
    again = device(server, tmp_path, "pc", "pc", keys=pc.keys)
    assert again.share_keys() == 0  # remembered over a restart


def test_only_the_signed_log_says_who_gets_the_keys(pair):
    server, pc, _, _ = pair  # noqa: F811
    fake = crypto.DeviceKeys.generate()
    server.store.admit(pc.account, "email", fake.public, "phone", "phone", "x")
    sql(server, "UPDATE devices SET state = 'approved' WHERE id = ?", fake.device_id)
    pc._shared = ""
    sent = count(pc, "/v1/vaults/keys")
    pc.share_keys()
    assert sent and fake.device_id not in {b["device"] for _, b in sent}


def test_a_server_that_would_drop_the_signatures_gets_no_keys_again(pair):
    _, pc, _, phone = pair
    pc._shared, pc._info = "", {}
    over(pc, lambda path, status, a: (status, {k: v for k, v in a.items() if k != "link"}) if path == "/v1/server" else None)
    sent = count(pc, "/v1/vaults/keys")
    assert pc.share_keys() == 0 and sent == []


def test_an_old_server_is_said_when_a_key_comes_without_a_signature(pair):
    server, _, _, phone = pair  # noqa: F811
    sql(server, "UPDATE vault_keys SET proof = NULL")
    phone._held, phone._info = None, {}
    over(phone, lambda path, status, a: (status, {k: v for k, v in a.items() if k != "link"}) if path == "/v1/server" else None)
    with pytest.raises(cl.AccountClientError, match="older than your ALICE") as old:
        phone.get("devices", "k")
    assert old.value.code == "old"


# Letting in and removing, cut off in the middle -----------------------------------------------------------------------
def test_a_device_that_cannot_open_the_vaults_lets_nobody_in(pair, tmp_path):
    server, _, _, phone = pair  # noqa: F811
    laptop = device(server, tmp_path, "laptop", "pc")
    by_mail(server, laptop)
    sql(server, "UPDATE vault_keys SET proof = NULL WHERE device = ?", phone.keys.device_id)
    phone._held = None
    shown = laptop.approval_text()
    with pytest.raises(cl.AccountClientError):
        phone.approve(laptop.keys.device_id, shown["code"], shown["fingerprint"])
    assert laptop.refresh_state() == "pending"


def test_a_removal_cut_off_before_the_keys_changed_is_finished_later(pair, tmp_path):
    server, pc, recovery, phone = pair  # noqa: F811
    stop, real = {"on": True}, pc._call

    def before(method, path, headers, body):  # the server never gets the rotation
        return (503, {"error": "busy"}) if stop["on"] and path == "/v1/vaults/rotate" else real(method, path, headers, body)

    pc._call = before
    with pytest.raises(cl.AccountClientError):
        pc.revoke(phone.keys.device_id, recovery)
    assert set(pc.rotation_due()) == {"cloud", "devices"}
    with pytest.raises(cl.AccountClientError) as kept:
        pc.put("devices", "k", b"new")
    assert kept.value.code == "rotate"
    stop["on"] = False
    revokes = count(pc, "/v1/devices/revoke")
    assert pc.revoke(phone.keys.device_id, recovery) == "" and revokes == []  # it is out already: only the rest is done
    assert pc.rotation_due() == [] and server.store.vault_generations(pc.account)["devices"] == (2, False)
    pc.put("devices", "k", b"new")
    assert pc.get("devices", "k") == b"new"


def test_a_server_that_hides_the_rotation_changes_nothing(pair, tmp_path):
    server, pc, recovery, phone = pair  # noqa: F811

    def hide(path, status, answer):
        if path == "/v1/vaults" and status == 200:
            return status, {"vaults": {n: {**v, "rotate": False} for n, v in answer["vaults"].items()}}
        return None

    over(pc, hide)
    assert pc.revoke(phone.keys.device_id, recovery) == ""
    assert {n: g for n, (g, _) in server.store.vault_generations(pc.account).items()} == {"cloud": 2, "devices": 2}


def test_a_server_that_only_says_it_rotated_is_found_out_and_gets_nothing_more(pair, tmp_path):
    server, pc, recovery, phone = pair  # noqa: F811
    real = pc._call
    pc._call = lambda m, path, h, b: (200, {"ok": True}) if path == "/v1/vaults/rotate" else real(m, path, h, b)
    with pytest.raises(cl.AccountClientError, match="didn't change the vault keys"):
        pc.revoke(phone.keys.device_id, recovery)
    again = device(server, tmp_path, "pc", "pc", keys=pc.keys)  # it is remembered over a restart
    with pytest.raises(cl.AccountClientError) as kept:
        again.put("devices", "k", b"secret")
    assert kept.value.code == "rotate"


def test_an_old_server_gets_a_big_vault_in_one_request(pair, monkeypatch):
    server, pc, recovery, phone = pair  # noqa: F811
    monkeypatch.setattr(cl, "ROTATE_AT_ONCE", 1)
    over(pc, lambda path, status, a: (status, {k: v for k, v in a.items() if k != "link"}) if path == "/v1/server" else None)
    staged = count(pc, "/v1/vaults/stage", "/v1/vaults/rotate")
    assert pc.revoke(phone.keys.device_id, recovery) == ""
    assert {p for p, _ in staged} == {"/v1/vaults/rotate"} and not any(b.get("staged") for _, b in staged)
    assert pc.get("devices", "k") == b"v"


# The code for a new phone carries the account's first log entry -------------------------------------------------------
def test_the_code_names_the_account_and_a_phone_put_in_another_one_leaves(server, tmp_path):  # noqa: F811
    pc, other = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "other", "pc")
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, other, "eve@example.com")
    other.set_up()
    text = pc.invite()["text"]
    fields = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(text).query))
    assert crypto.unb64(fields["r"]).hex() == pc.log_state().root and len(crypto.unb64(fields["r"])) == 32
    phone = device(server, tmp_path, "phone")
    without = "alice://join?" + urllib.parse.urlencode({k: v for k, v in fields.items() if k != "r"})
    with pytest.raises(cl.AccountClientError, match="isn't a code from ALICE"):
        phone.join(without)
    # the server answers the scan with a place in eve's account
    theirs = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(other.invite()["text"]).query))
    swapped = "alice://join?" + urllib.parse.urlencode({**fields, "i": theirs["i"]})
    notes = count(phone, "/v1/devices/note")
    with pytest.raises(cl.AccountClientError, match="another account"):
        phone.join(swapped)
    assert not phone.signed_in and notes == []


def test_a_phone_the_account_knows_comes_back_without_a_question(pair):
    server, pc, _, phone = pair  # noqa: F811
    phone.sign_out()
    server.clock.now += 10
    shown = pc.invite()
    since = server.clock.now
    assert pc.joined(shown["key"], since) is None
    assert phone.join(shown["text"]) == "approved"
    assert pc.joined(shown["key"], since) == {"id": phone.keys.device_id, "name": "phone", "kind": "phone", "known": True}
    assert pc.joined(shown["key"], since + 1) is None  # an earlier one's


# Answers of the moment ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_a_server_that_restarts_during_a_refresh_ends_no_sign_in(pair, tmp_path, status):
    server, pc, _, _ = pair  # noqa: F811
    from alice.account import store

    server.clock.now += store.ACCESS_TTL + 1
    real, down = pc._call, {"on": True}
    pc._call = lambda m, path, h, b: (status, {"error": "x"}) if down["on"] and path == "/v1/refresh" else real(m, path, h, b)
    with pytest.raises(cl.AccountClientError, match="Can't reach"):
        pc.devices()
    assert pc.signed_in
    assert device(server, tmp_path, "pc", "pc", keys=pc.keys).signed_in
    down["on"] = False
    assert pc.devices()


def test_trying_another_server_leaves_the_saved_sign_in_alone(pair, tmp_path):
    server, pc, _, _ = pair  # noqa: F811
    path = tmp_path / "pc" / "session.json"
    before = path.read_text()
    trying = cl.AccountClient("https://other.example", pc.keys, "pc", "pc", transport=server.transport, clock=server.clock,
                              path=path)
    trying.begin_link()
    assert path.read_text() == before
