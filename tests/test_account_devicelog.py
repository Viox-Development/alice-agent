"""The account's signed device log (#1108)."""

from __future__ import annotations

import json

import pytest

from alice.account import crypto
from alice.account import devicelog as dl

ACCOUNT = "acc_test"


def start():
    first = crypto.DeviceKeys.generate()
    log = [dl.root(ACCOUNT, first, "phone", now=1)]
    return first, log, dl.replay(ACCOUNT, log)


def test_root_add_revoke_recovery():
    first, log, state = start()
    pc = crypto.DeviceKeys.generate()
    log.append(dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc", now=2))
    state = dl.replay(ACCOUNT, log)
    assert set(state.approved) == {first.device_id, pc.device_id}
    code = crypto.new_key()
    rec = crypto.recovery_signer(code)
    log.append(dl.make(state, pc, pc.device_id, "recovery", keys=rec.public, now=3))
    state = dl.replay(ACCOUNT, log)
    lost = crypto.DeviceKeys.generate()
    log.append(dl.make(state, rec, dl.RECOVERY, "add", lost.device_id, lost.public, "desktop", now=4))
    state = dl.replay(ACCOUNT, log)
    log.append(dl.make(state, lost, lost.device_id, "revoke", first.device_id, now=5))
    state = dl.replay(ACCOUNT, log)
    assert set(state.approved) == {pc.device_id, lost.device_id}
    assert state.revoked == {first.device_id}
    assert state.seq == 5
    assert len(state.fingerprint.replace(" ", "")) == 20


def test_recovery_signer_is_stable():
    code = crypto.new_key()
    a = crypto.recovery_signer(code).public
    b = crypto.recovery_signer(code).public
    c = crypto.recovery_signer(crypto.new_key()).public
    assert a == b
    assert a != c


def test_an_outsider_cannot_add_a_device():
    _, log, state = start()
    outsider = crypto.DeviceKeys.generate()
    with pytest.raises(dl.LogError):
        dl.make(state, outsider, outsider.device_id, "add", outsider.device_id, outsider.public, "pc")
    with pytest.raises(dl.LogError):
        dl.make(state, outsider, dl.RECOVERY, "add", outsider.device_id, outsider.public, "pc")


def test_a_forged_signature_is_refused():
    first, log, state = start()
    pc = crypto.DeviceKeys.generate()
    other = crypto.DeviceKeys.generate()
    entry = json.loads(dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc")["e"])
    text = dl._canonical(entry)
    forged = {"e": text, "s": crypto.b64(other.sign(dl.CONTEXT, text.encode()))}
    with pytest.raises(dl.LogError):
        dl.replay(ACCOUNT, [*log, forged])


def test_entries_cannot_move_between_accounts_or_places():
    first, log, state = start()
    pc = crypto.DeviceKeys.generate()
    add = dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc")
    with pytest.raises(dl.LogError):
        dl.replay("acc_other", [*log, add])
    with pytest.raises(dl.LogError):
        dl.replay(ACCOUNT, [add])
    with pytest.raises(dl.LogError):
        dl.replay(ACCOUNT, [*log, add, add])


def test_a_changed_entry_is_refused():
    first, log, state = start()
    pc = crypto.DeviceKeys.generate()
    add = dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc")
    changed = dict(add, e=add["e"].replace('"pc"', '"phone"'))
    spaced = dict(add, e=add["e"].replace(":", ": ", 1))
    for bad in (changed, spaced, {"e": add["e"]}, [], None):
        with pytest.raises(dl.LogError):
            dl.replay(ACCOUNT, [*log, bad])


def test_revoked_devices_stay_out():
    first, log, state = start()
    pc = crypto.DeviceKeys.generate()
    log.append(dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc"))
    state = dl.replay(ACCOUNT, log)
    log.append(dl.make(state, first, first.device_id, "revoke", pc.device_id))
    state = dl.replay(ACCOUNT, log)
    with pytest.raises(dl.LogError):
        dl.make(state, pc, pc.device_id, "add", pc.device_id, pc.public, "pc")
    with pytest.raises(dl.LogError):
        dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc")


def test_recovery_only_adds():
    first, log, state = start()
    rec = crypto.recovery_signer(crypto.new_key())
    log.append(dl.make(state, first, first.device_id, "recovery", keys=rec.public))
    state = dl.replay(ACCOUNT, log)
    with pytest.raises(dl.LogError):
        dl.make(state, rec, dl.RECOVERY, "revoke", first.device_id)
    old = crypto.recovery_signer(crypto.new_key())
    with pytest.raises(dl.LogError):
        x = crypto.DeviceKeys.generate()
        dl.make(state, old, dl.RECOVERY, "add", x.device_id, x.public, "pc")


def test_pinned_head_stops_rollback_and_forks():
    first, log, state = start()
    pc = crypto.DeviceKeys.generate()
    log.append(dl.make(state, first, first.device_id, "add", pc.device_id, pc.public, "pc"))
    state = dl.replay(ACCOUNT, log)
    pin = (state.seq, state.head)
    with pytest.raises(dl.LogError):
        dl.replay(ACCOUNT, log[:1], pinned=pin)
    fork_state = dl.replay(ACCOUNT, log[:1])
    other = crypto.DeviceKeys.generate()
    fork = [log[0], dl.make(fork_state, first, first.device_id, "add", other.device_id, other.public, "pc")]
    with pytest.raises(dl.LogError):
        dl.replay(ACCOUNT, fork, pinned=pin)
    longer = dl.replay(ACCOUNT, [*log, dl.make(state, pc, pc.device_id, "revoke", first.device_id)], pinned=pin)
    assert longer.seq == 3


def test_root_rules():
    first = crypto.DeviceKeys.generate()
    other = crypto.DeviceKeys.generate()
    with pytest.raises(dl.LogError):
        dl.make(dl.State(ACCOUNT), other, other.device_id, "root", first.device_id, first.public, "phone")
    with pytest.raises(dl.LogError):
        dl.make(dl.State(ACCOUNT), first, first.device_id, "add", first.device_id, first.public, "phone")
    with pytest.raises(dl.LogError):
        dl.replay(ACCOUNT, [])
    _, log, state = start()
    with pytest.raises(dl.LogError):
        dl.make(state, first, first.device_id, "root", first.device_id, first.public, "phone")


# ----------------------------------------------------------------------------------- devices against a bad server
from alice.account import client as cl  # noqa: E402
from tests.test_account_client import PASSWORD, Server, add, device, sign_up  # noqa: E402
from tests.test_account_client import fast_argon as fast_argon  # noqa: E402,F401  (autouse fixture)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


@pytest.fixture
def pair(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    pc = add(server, tmp_path, phone, secret, "pc", kind="pc")
    return phone, pc, secret


def test_every_device_sees_one_account(pair):
    phone, pc, _ = pair
    a = phone.account_fingerprint()
    b = pc.account_fingerprint()
    assert a == b
    state = phone.log_state()
    assert set(state.approved) == {phone.keys.device_id, pc.keys.device_id}


def test_a_device_the_server_approves_on_its_own_is_never_trusted(pair, server, tmp_path):
    phone, pc, secret = pair
    rogue = device(server, tmp_path, "rogue", "desktop")
    rogue.sign_in("hayat", PASSWORD, server.code(secret))
    server.store._db.execute("UPDATE devices SET state = 'approved' WHERE id = ?", (rogue.keys.device_id,))
    listed = {d["id"]: d["state"] for d in phone.devices()}
    assert listed[rogue.keys.device_id] == "unverified"
    with pytest.raises(cl.AccountClientError):
        phone.send(rogue.keys.device_id, "message", b"x")
    rogue.send(pc.keys.device_id, "message", b"x")  # the server lets it through...
    got, refused = pc.receive(wait=0)
    assert got == []  # ...but the PC refuses it: the signed log doesn't know the sender
    assert refused == 1


def test_a_rolled_back_log_is_refused(pair, server):
    phone, pc, _ = pair
    phone.log_state()
    server.store._db.execute("DELETE FROM device_log WHERE seq = (SELECT MAX(seq) FROM device_log)")
    with pytest.raises(cl.AccountClientError, match="trust"):
        phone.log_state()
    with pytest.raises(cl.AccountClientError):
        phone.send(pc.keys.device_id, "message", b"x")


def test_the_pin_survives_a_restart(pair, server, tmp_path):
    phone, _, _ = pair
    phone.log_state()
    again = device(server, tmp_path, "phone", keys=phone.keys)
    server.store._db.execute("DELETE FROM device_log WHERE seq = (SELECT MAX(seq) FROM device_log)")
    with pytest.raises(cl.AccountClientError, match="trust"):
        again.log_state()


def test_recovery_and_removal_go_through_the_log(pair, server, tmp_path):
    phone, pc, secret = pair
    code = phone.new_recovery_code()
    lost = device(server, tmp_path, "lost", "desktop")
    lost.sign_in("hayat", PASSWORD, server.code(secret))
    lost.recover(code)
    state = pc.log_state()
    assert lost.keys.device_id in state.approved
    phone.revoke(lost.keys.device_id, code)
    after = pc.log_state()
    assert lost.keys.device_id in after.revoked
    assert lost.keys.device_id not in after.approved


def test_a_wrong_recovery_code_is_caught_before_the_server(pair, server, tmp_path):
    phone, _, secret = pair
    lost = device(server, tmp_path, "lost", "desktop")
    lost.sign_in("hayat", PASSWORD, server.code(secret))
    with pytest.raises(cl.AccountClientError, match="belong"):
        lost.recover(crypto.recovery_code(crypto.new_key()))
