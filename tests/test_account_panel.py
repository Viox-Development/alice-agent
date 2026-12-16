"""Settings → Account on the PC (alice/app/account_panel.py): sign up, approve a phone, sign in a second PC,
recovery, and the phone server refusing the routes."""

from __future__ import annotations

import base64
import os

import pytest

from alice.account import device
from alice.app import account_panel as ap_
from alice.account import passwords as pw
from tests.test_account_client import PASSWORD, URL, Server
from tests.test_account_client import device as client_device


@pytest.fixture(autouse=True)
def fast_argon(monkeypatch):
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


@pytest.fixture(autouse=True)
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "secrets" / "device.key"
    path.parent.mkdir()
    path.write_bytes(os.urandom(32))
    path.chmod(0o600)
    monkeypatch.setenv("ALICE_KEY_FILE", str(path))
    device.forget_cache()
    yield
    device.forget_cache()


def panel(server):
    return ap_.AccountPanel(transport=lambda url: server.transport, clock=server.clock)


def sign_up(server, p):
    started = p.action("totp", {"url": URL, "name": "hayat"})
    assert started["ok"], started
    assert started["secret"]
    secret = base64.b32decode(started["secret"] + "=" * (-len(started["secret"]) % 8))
    done = p.action("sign_up", {"url": URL, "name": "hayat", "password": PASSWORD, "totp": server.code(secret)})
    assert done["ok"], done
    return secret, done["recovery_code"]


def test_signed_out_view_makes_no_call(server):
    p = panel(server)
    view = p.view()
    assert view["ok"]
    assert not view["signed_in"]
    assert server.seen == []


def test_sign_up_then_approve_a_phone(server, tmp_path):
    p = panel(server)
    secret, code = sign_up(server, p)
    assert code
    view = p.view()
    assert view["signed_in"]
    assert view["state"] == "approved"
    phone = client_device(server, tmp_path, "phone")
    state = phone.sign_in("hayat", PASSWORD, server.code(secret))
    assert state == "pending"
    shown, fp = phone.approval_code()
    listed = p.action("devices", {})
    pending = [d for d in listed["devices"] if d["state"] == "pending"]
    assert [d["id"] for d in pending] == [phone.keys.device_id]
    wrong = p.action("approve", {"device": phone.keys.device_id, "code": shown, "fingerprint": "AAAA BBBB"})
    assert not wrong["ok"]
    right = p.action("approve", {"device": phone.keys.device_id, "code": shown, "fingerprint": fp})
    assert right["ok"], right
    phone.put("devices", "k", b"v")
    removed = p.action("revoke", {"device": phone.keys.device_id})
    assert removed["ok"], removed
    assert removed["recovery_code"] and removed["recovery_code"] != code


def test_a_pending_pc_sees_its_approval(server, tmp_path):
    phone = client_device(server, tmp_path, "phone")
    secret, text = phone.new_totp()
    assert text
    phone.sign_up("hayat", PASSWORD, secret, server.code(secret))
    p = panel(server)
    signed = p.action("sign_in", {"url": URL, "name": "hayat", "password": PASSWORD, "totp": server.code(secret)})
    assert signed["ok"], signed
    assert signed["state"] == "pending"
    still = p.action("check", {})
    assert still["state"] == "pending"
    phone.approve(device.this_device().device_id, signed["code"], signed["fingerprint"])
    now = p.action("check", {})
    assert now["state"] == "approved"
    reopened = ap_.AccountPanel(transport=lambda url: server.transport, clock=server.clock).view()
    assert reopened["state"] == "approved"


def test_recovery_code_approves_a_pending_pc(server, tmp_path):
    phone = client_device(server, tmp_path, "phone")
    secret, text = phone.new_totp()
    assert text
    code = phone.sign_up("hayat", PASSWORD, secret, server.code(secret))
    phone.put("devices", "k", b"v")
    p = panel(server)
    p.action("sign_in", {"url": URL, "name": "hayat", "password": PASSWORD, "totp": server.code(secret)})
    bad = p.action("recover", {"recovery_code": "not a code"})
    assert not bad["ok"]
    good = p.action("recover", {"recovery_code": code})
    assert good["ok"], good
    assert good["state"] == "approved"


def test_sign_up_needs_its_own_totp_step(server):
    p = panel(server)
    out = p.action("sign_up", {"url": URL, "name": "hayat", "password": PASSWORD, "totp": "123456"})
    assert not out["ok"]


def test_actions_need_a_sign_in(server):
    p = panel(server)
    out = p.action("devices", {})
    assert not out["ok"]
    unknown = p.action("nope", {})
    assert not unknown["ok"]


def test_sign_out(server):
    p = panel(server)
    sign_up(server, p)
    out = p.action("sign_out", {})
    assert out["ok"]
    view = p.view()
    assert not view["signed_in"]


def test_phone_server_refuses_account_routes():
    from alice.app.phone import phone_handler
    from alice.app.server import make_handler

    class State:
        token = "t"

    base = make_handler(State())  # type: ignore[arg-type]
    wrapped = phone_handler(base, State())
    assert base.phone is False
    assert wrapped.phone is True


def test_the_gateway_switch_is_off_until_turned_on(server, tmp_path, monkeypatch):
    from alice.app import gatewaybridge as gb

    monkeypatch.setattr(gb, "alice_home", lambda: tmp_path / "home")
    p = panel(server)
    nobody = p.client()
    assert nobody is None
    first = p.action("gateway", {})
    assert first["ok"]
    assert (first["enabled"], first["connected"]) == (False, False)
    on = p.action("gateway_set", {"on": True})
    assert on["enabled"] is True
    not_a_bool = p.action("gateway_set", {"on": "yes"})
    assert not_a_bool["enabled"] is False
    sign_up(server, p)
    signed_in = p.client()
    assert signed_in is not None
