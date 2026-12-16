"""Signed, end-to-end encrypted messages between one account's devices (alice/account/envelope.py)."""

from __future__ import annotations

import json

import pytest

from alice.account import crypto
from alice.account import envelope as ev

NOW = 1_800_000_000.0
ACCOUNT = "acct1"


@pytest.fixture
def world():
    phone, pc, other = crypto.DeviceKeys.generate(), crypto.DeviceKeys.generate(), crypto.DeviceKeys.generate()
    registry = {phone.device_id: ev.Sender(phone.public, "phone", "approved"),
                pc.device_id: ev.Sender(pc.public, "pc", "approved")}
    return phone, pc, other, registry


def opened(env, pc, registry, seen=None, now=NOW):
    return ev.open_(env, pc, ACCOUNT, registry.get, seen or ev.Seen(), now=now)


def test_round_trip(world):
    phone, pc, _, registry = world
    env = ev.seal(phone, pc.public, ACCOUNT, "message", b"hello", now=NOW)
    got = opened(env, pc, registry)
    assert got.payload == b"hello"
    assert got.sender == phone.device_id
    assert got.kind == "message"
    wire = json.dumps(env).encode()
    assert b"hello" not in wire
    where = ev.route(env)
    assert where == (ACCOUNT, phone.device_id, pc.device_id)


def test_replay_is_refused(world):
    phone, pc, _, registry = world
    seen = ev.Seen()
    env = ev.seal(phone, pc.public, ACCOUNT, "stop", b"", now=NOW)
    first = opened(env, pc, registry, seen)
    assert first.kind == "stop"
    with pytest.raises(ev.EnvelopeError, match="already"):
        opened(env, pc, registry, seen)


def test_old_and_future_envelopes_are_refused(world):
    phone, pc, _, registry = world
    env = ev.seal(phone, pc.public, ACCOUNT, "message", b"x", now=NOW)
    with pytest.raises(ev.EnvelopeError, match="old"):
        opened(env, pc, registry, now=NOW + ev.WINDOW + 1)
    with pytest.raises(ev.EnvelopeError, match="old"):
        opened(env, pc, registry, now=NOW - ev.WINDOW - 1)


def test_unknown_pending_or_server_senders_are_refused(world):
    phone, pc, other, registry = world
    env = ev.seal(other, pc.public, ACCOUNT, "message", b"x", now=NOW)
    with pytest.raises(ev.EnvelopeError, match="approved"):
        opened(env, pc, registry)
    registry[other.device_id] = ev.Sender(other.public, "phone", "pending")
    with pytest.raises(ev.EnvelopeError, match="approved"):
        opened(env, pc, registry)
    registry[other.device_id] = ev.Sender(other.public, "server", "approved")
    with pytest.raises(ev.EnvelopeError, match="approved"):
        opened(env, pc, registry)


def test_another_device_cant_sign_as_the_phone(world):
    phone, pc, other, registry = world
    env = ev.seal(other, pc.public, ACCOUNT, "message", b"x", now=NOW)
    header = json.loads(crypto.unb64(env["h"]))
    header["from"] = phone.device_id
    forged = dict(env, h=crypto.b64(json.dumps(header, sort_keys=True, separators=(",", ":")).encode()))
    with pytest.raises(ev.EnvelopeError, match="signature"):
        opened(forged, pc, registry)


def test_a_changed_header_or_body_is_refused(world):
    phone, pc, _, registry = world
    env = ev.seal(phone, pc.public, ACCOUNT, "message", b"x", now=NOW)
    header = json.loads(crypto.unb64(env["h"]))
    header["kind"] = "stop"
    changed = dict(env, h=crypto.b64(json.dumps(header, sort_keys=True, separators=(",", ":")).encode()))
    with pytest.raises(ev.EnvelopeError, match="signature"):
        opened(changed, pc, registry)
    body = bytearray(crypto.unb64(env["c"]))
    body[-1] ^= 1
    with pytest.raises(ev.EnvelopeError, match="signature"):
        opened(dict(env, c=crypto.b64(bytes(body))), pc, registry)
    loose = dict(env, h=crypto.b64(json.dumps(json.loads(crypto.unb64(env["h"])), indent=1).encode()))
    with pytest.raises(ev.EnvelopeError, match="damaged"):
        opened(loose, pc, registry)


def test_wrong_recipient_or_account_is_refused(world):
    phone, pc, other, registry = world
    env = ev.seal(phone, other.public, ACCOUNT, "message", b"x", now=NOW)
    with pytest.raises(ev.EnvelopeError, match="not for"):
        opened(env, pc, registry)
    env2 = ev.seal(phone, pc.public, "acct2", "message", b"x", now=NOW)
    with pytest.raises(ev.EnvelopeError, match="not for"):
        opened(env2, pc, registry)


def test_a_failed_envelope_doesnt_use_up_its_id(world):
    phone, pc, _, registry = world
    seen = ev.Seen()
    env = ev.seal(phone, pc.public, ACCOUNT, "message", b"x", now=NOW)
    with pytest.raises(ev.EnvelopeError):
        opened(env, pc, registry, seen, now=NOW + ev.WINDOW + 1)
    got = opened(env, pc, registry, seen)
    assert got.payload == b"x"


def test_bad_input():
    keys = crypto.DeviceKeys.generate()
    with pytest.raises(ev.EnvelopeError):
        ev.seal(keys, keys.public, ACCOUNT, "run-tool", b"")
    for bad in (None, {}, {"v": 2}, {"v": 1, "h": "!", "c": "", "s": ""}):
        with pytest.raises(ev.EnvelopeError):
            ev.route(bad)
