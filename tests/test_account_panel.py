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


# Signing in through the browser (#1054): the panel begins it, the browser comes back to /account/linked -------------

from tests import test_account_link as lk  # noqa: E402


@pytest.fixture
def browser(tmp_path):
    s = lk.Server(tmp_path)
    yield s
    s.store.close()


def link_panel(server, opened):
    p = ap_.AccountPanel(transport=lambda url: server.transport, clock=server.clock)
    p.port, p.open_url = 5123, opened.append
    return p


def prove(server, url, address="ada@example.com", create=True):
    """What a person does on the page; the way back it gives."""
    page = lk.Page(server, {"link": url.split("#")[1]})
    page.call("open")
    page.call("email", email=address)
    out = page.call("email/code", code=server.post.code(address))
    if create and out["next"] == "create":
        out = page.call("create")
    server.post.sent.clear()
    return out


def come_back(p, out):
    from urllib.parse import parse_qs, urlsplit

    q = parse_qs(urlsplit(out["back"]).query)
    return p.linked(q["link"][0], q["code"][0])


def test_continue_with_your_account_from_nothing_to_a_recovery_code(browser):
    opened = []
    p = link_panel(browser, opened)
    r = p.action("connect", {})
    assert r["ok"] and opened == [r["url"]] and r["url"].startswith(cl_default() + "/account#")
    assert p.action("connect_state", {})["state"] == "waiting"
    out = prove(browser, r["url"])
    assert p.action("connect_state", {})["state"] == "done"
    assert not p.linked("another", "AAAA-AAAA") and not p.view()["signed_in"]
    assert come_back(p, out)
    done = p.action("connect_state", {})
    assert done["state"] == "finished" and done["result"]["new"] and done["result"]["recovery_code"]
    assert p.action("connect_state", {})["state"] == "none"  # said once
    view = p.view()
    assert view["signed_in"] and view["state"] == "approved" and not view["own_server"] and view["recovery_unseen"]
    p.action("recovery_seen", {})
    assert not p.view()["recovery_unseen"]
    assert not come_back(p, out)  # the address in the browser's history does nothing


def cl_default():
    from alice.account import client

    return client.DEFAULT_SERVER


def test_the_code_can_be_typed_when_the_browser_cannot_come_back(browser):
    p = link_panel(browser, [])
    out = prove(browser, p.action("connect", {})["url"])
    slip = p.action("connect_code", {"code": "ABCD-EFGH"})
    assert not slip["ok"] and slip["code"] == "code"
    done = p.action("connect_code", {"code": out["code"].lower().replace("-", " ")})
    assert done["ok"] and done["result"]["recovery_code"]


def test_a_phone_is_added_with_a_qr_code_and_one_yes(browser, tmp_path):
    p = link_panel(browser, [])
    come_back(p, prove(browser, p.action("connect", {})["url"]))
    shown = p.action("invite", {})
    assert shown["ok"] and shown["qr"].startswith("<svg") and "key" not in shown
    assert p.action("invite_state", {})["found"] is None
    assert not p.action("invite_accept", {})["ok"]
    from alice.account import client, crypto

    phone = client.AccountClient(cl_default(), crypto.DeviceKeys.generate(), "phone", "phone", clock=browser.clock,
                                 transport=browser.transport, path=tmp_path / "phone.json")
    texts = []
    p._h.client.invite, real = (lambda: texts.append(real()) or texts[-1]), p._h.client.invite
    p.action("invite", {})
    phone.join(texts[0]["text"])
    assert p.action("invite_state", {})["found"] == {"name": "phone", "kind": "phone"}
    assert p.action("invite_accept", {})["ok"]
    assert phone.refresh_state() == "approved"


def test_an_important_step_says_confirm_and_deleting_leaves_a_working_pc(browser):
    p = link_panel(browser, [])
    come_back(p, prove(browser, p.action("connect", {})["url"]))
    browser.clock.now += 3600
    r = p.action("delete_account", {})
    assert not r["ok"] and r["code"] == "confirm" and p.view()["signed_in"]
    come_back(p, prove(browser, p.action("connect", {"mode": "confirm"})["url"], create=False))
    assert p.action("delete_account", {})["ok"]
    assert not p.view()["signed_in"] and browser.store.account_count() == 0


def test_the_cloud_gets_only_the_sign_ins_and_keys_that_were_ticked(browser, monkeypatch):
    from alice.app import cliproxy
    from alice.config import alice_home
    from alice.sync import logins, migration

    folder = cliproxy.home() / "auths"
    folder.mkdir(parents=True)
    for name in ("claude-a.json", "codex-b.json"):
        (folder / name).write_text('{"type": "x"}')
    p = link_panel(browser, [])
    come_back(p, prove(browser, p.action("connect", {})["url"]))
    assert p.action("give", {"logins": ["claude-a.json"], "keys": ["GEMINI_API_KEY"], "memory": False})["ok"]
    home = alice_home() / "sync"
    prefs = logins.read_prefs(home)
    assert {n: m["where"] for n, m in prefs["moves"].items()} == {"claude-a.json": "cloud", "codex-b.json": "devices"}
    assert prefs["env"] == ["GEMINI_API_KEY"]
    account = p._h.client.account
    assert migration.state(home, account) == "on"
    assert migration.choices(home, account) == {"memory": False, "new_logins": "devices"}
    # chosen again: what isn't ticked any more goes off
    assert p.action("give", {"logins": ["codex-b.json"], "keys": ["GROQ_API_KEY"], "memory": True})["ok"]
    prefs = logins.read_prefs(home)
    assert {n: m["where"] for n, m in prefs["moves"].items()} == {"claude-a.json": "devices", "codex-b.json": "cloud"}
    assert prefs["env"] == ["GROQ_API_KEY"] and migration.choices(home, account)["memory"] is True


def test_an_unreachable_server_is_told_apart_from_a_refusal(browser):
    from alice.account import client

    def down(*_args):
        raise client.AccountClientError("Can't reach the account server: refused")

    p = ap_.AccountPanel(transport=lambda url: down, clock=browser.clock)
    p.open_url = lambda url: None
    assert p.action("connect", {})["code"] == "unreachable"


def test_the_phone_and_the_pc_use_the_same_server_by_default():
    import re
    from pathlib import Path

    from alice.account import client

    java = Path(__file__).parent.parent / "android/app/src/main/java/com/hayatexe/alice/Prefs.java"
    found = re.search(r'DEFAULT_SERVER = "([^"]+)"', java.read_text(encoding="utf-8"))
    assert found and found.group(1) == client.DEFAULT_SERVER
