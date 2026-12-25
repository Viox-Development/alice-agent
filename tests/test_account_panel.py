"""Settings → Account on the PC (alice/app/account_panel.py): sign up, approve a phone, sign in a second PC,
recovery, and the phone server refusing the routes."""

from __future__ import annotations

import os
import re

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
    """This PC in a new account with a password, as if it had come back from the sign-in page."""
    secret = pw.new_totp_secret()
    client = p._make(URL)
    code = client.sign_up("hayat", PASSWORD, secret, server.code(secret))
    p._client = client
    return secret, p._made(code)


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
    assert r["ok"] and opened == [r["url"]] and re.fullmatch(r"https://alicelabs\.app/account(/signin)?#[\w-]+", r["url"])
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
    calls = len(browser.seen) if hasattr(browser, "seen") else 0
    assert come_back(p, out)  # the page's button and its own timer both come back: the same answer, nothing done twice
    assert not hasattr(browser, "seen") or len(browser.seen) == calls
    assert p.action("connect_state", {})["state"] == "none"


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


def test_the_name_of_the_usual_server_is_not_a_server_of_ones_own(browser):
    asked = []
    for typed in ("alicelabs.app", "https://alicelabs.app", "https://account.alicelabs.app", ""):
        p = ap_.AccountPanel(transport=lambda url: asked.append(url) or browser.transport, clock=browser.clock)
        p.open_url = lambda url: None
        r = p.action("connect", {"url": typed})
        assert r["ok"] and r["server"] == cl_default() == asked[-1], typed
    r = p.action("connect", {"url": "https://alice.example.com"})
    assert r["server"] == asked[-1] == "https://alice.example.com" and r["url"].startswith("https://alice.example.com/account")
    assert p.action("server", {"url": "alice.example.com"})["ok"] and asked[-1] == "https://alice.example.com"
    r = p.action("connect", {"url": "my server"})
    assert not r["ok"] and "must look like" in r["error"]


def test_a_pc_signed_in_at_a_former_address_finds_itself_signed_in_at_the_new_one(server):
    from alice.account import client

    for was in client.FORMER_SERVERS:
        p = panel(server)
        c = p._make("https://other.example")
        c.url = was
        secret = pw.new_totp_secret()
        c.sign_up("ada" + was[8:11], PASSWORD, secret, server.code(secret))
        view = panel(server).view()  # ALICE after its update
        assert view["signed_in"] and view["state"] == "approved" and view["url"] == cl_default() and not view["own_server"]
        assert panel(server).action("devices", {})["ok"]
        client.session_file().unlink()
        device.info_file().unlink()  # the next address with a PC of its own
        device.forget_cache()


def test_the_phone_and_the_pc_use_the_same_server_by_default():
    from pathlib import Path

    from alice.account import client

    java = Path(__file__).parent.parent / "android/app/src/main/java/com/hayatexe/alice/account/AccountClient.java"
    text = java.read_text(encoding="utf-8")
    found, former = re.search(r'DEFAULT_SERVER = "([^"]+)"', text), re.search(r"FORMER_SERVERS = \{([^}]*)\}", text)
    assert found and found.group(1) == client.DEFAULT_SERVER
    assert former and tuple(re.findall(r'"([^"]+)"', former.group(1))) == client.FORMER_SERVERS
    assert client.DEFAULT_SERVER not in client.FORMER_SERVERS


# What the app does when a step is cut off, the server is slow or old, or this PC was taken out ------------------------
from alice.account import client as cl_  # noqa: E402


def signed_in(browser, address="ada@example.com"):
    p = link_panel(browser, [])
    out = prove(browser, p.action("connect", {})["url"], address)
    assert come_back(p, out)
    p.action("connect_state", {})
    return p


def other_pc(browser, tmp_path, p, name="Laptop", kind="pc"):
    """Another device of the same account, let in by this PC."""
    from alice.account import crypto

    c = cl_.AccountClient(cl_default(), crypto.DeviceKeys.generate(), kind, name, clock=browser.clock,
                          transport=browser.transport, path=tmp_path / f"{name}.json")
    lk.by_mail(browser, c)
    shown = c.approval_text()
    assert p.action("approve", {"device": c.keys.device_id, "code": shown["code"], "fingerprint": shown["fingerprint"]})["ok"]
    assert c.refresh_state() == "approved"
    return c


def test_the_browser_coming_back_while_the_server_is_away_is_tried_again(browser):
    down = {"on": False}

    def transport(method, path, headers, body):
        if down["on"]:
            raise cl_.AccountClientError("Can't reach the account server: refused")
        return browser.transport(method, path, headers, body)

    p = ap_.AccountPanel(transport=lambda url: transport, clock=browser.clock)
    p.port, p.open_url = 5123, lambda url: None
    out = prove(browser, p.action("connect", {})["url"])
    down["on"] = True
    assert come_back(p, out)  # the browser shows no error: this app goes on with the code it brought
    asked = p.action("connect_state", {})
    assert not asked["ok"] and asked["code"] == "unreachable" and not p.view()["signed_in"]
    down["on"] = False
    assert come_back(p, out)
    done = p.action("connect_state", {})
    assert done["state"] == "finished" and done["result"]["ok"] and p.view()["signed_in"]


def test_a_code_typed_too_early_does_not_end_the_sign_in(browser):
    p = link_panel(browser, [])
    url = p.action("connect", {})["url"]
    early = p.action("connect_code", {"code": "ABCD-EFGH"})
    assert not early["ok"] and early["code"] in ("not_yet", "code")
    out = prove(browser, url)
    assert p.action("connect_code", {"code": out["code"]})["result"]["ok"]


def test_a_set_up_that_was_cut_off_is_finished_when_the_page_asks_about_the_account(browser, monkeypatch):
    real = cl_.AccountClient.set_up
    monkeypatch.setattr(cl_.AccountClient, "set_up", lambda self: (_ for _ in ()).throw(cl_.AccountClientError("x", 503)))
    p = signed_in(browser)
    assert p.view()["signed_in"] and p.view()["state"] == "approved"
    monkeypatch.setattr(cl_.AccountClient, "set_up", real)
    about = p.action("about", {})
    assert about["ok"] and about["recovery_code"] and p.view()["recovery_unseen"]
    assert "recovery_code" not in p.action("about", {})


def test_a_slow_server_holds_up_nothing_that_does_not_ask_it(browser):
    import threading

    p = signed_in(browser)
    asked, answer = threading.Event(), threading.Event()
    c = p._h.client
    real = c._call

    def slow(method, path, headers, body):
        if path == "/v1/account/reset":
            asked.set()
            assert answer.wait(20)
        return real(method, path, headers, body)

    c._call = slow
    t = threading.Thread(target=p.action, args=("reset_stop", {}))
    t.start()
    try:
        assert asked.wait(10)
        done = []

        def rest():
            done.extend([p.view()["signed_in"], p.client() is c, p.action("connect_cancel", {})["ok"], p.action("check", {})["ok"],
                         p.action("devices", {})["ok"]])

        r = threading.Thread(target=rest)
        r.start()
        r.join(10)
        assert done == [True] * 5
    finally:
        answer.set()
        t.join(20)


def test_a_pc_that_was_removed_gets_new_keys_and_can_ask_to_be_let_in_again(browser, tmp_path):
    p = signed_in(browser)
    before = p.view()["device"]
    laptop = other_pc(browser, tmp_path, p)
    laptop.revoke(before)
    browser.clock.now += 3600  # only so many mailed codes an hour
    assert not p.action("devices", {})["ok"]
    r = p.action("connect", {})
    come_back(p, prove(browser, r["url"], create=False))
    first = p.action("connect_state", {})["result"]
    assert not first["ok"] and first["code"] == "again" and p.view()["device"] != before
    come_back(p, prove(browser, p.action("connect", {})["url"], create=False))
    assert p.action("connect_state", {})["result"]["state"] == "pending"
    view = p.view()
    assert view["signed_in"] and view["state"] == "pending" and view["device"] not in ("", before)


def test_both_screens_show_the_same_account_fingerprint_after_an_approval(browser, tmp_path):
    from alice.account import crypto

    p = signed_in(browser)
    c = cl_.AccountClient(cl_default(), crypto.DeviceKeys.generate(), "phone", "Pixel", clock=browser.clock,
                          transport=browser.transport, path=tmp_path / "p.json")
    lk.by_mail(browser, c)
    shown = c.approval_text()
    a = p.action("approve", {"device": c.keys.device_id, "code": shown["code"], "fingerprint": shown["fingerprint"]})
    c.refresh_state()
    assert a["account_fingerprint"] and a["account_fingerprint"] == c.account_fingerprint()
    assert p.action("check", {})["account_fingerprint"] == a["account_fingerprint"]


def test_a_known_phone_scans_the_code_and_is_simply_back(browser, tmp_path):
    p = signed_in(browser)
    phone = other_pc(browser, tmp_path, p, "Pixel", "phone")
    phone.sign_out()
    texts = []
    c = p._h.client
    c.invite, real = (lambda: texts.append(real()) or texts[-1]), c.invite
    p.action("invite", {})
    assert p.action("invite_state", {})["found"] is None
    assert phone.join(texts[0]["text"]) == "approved"
    assert p.action("invite_state", {})["found"] == {"name": "Pixel", "kind": "phone", "known": True}
    assert not p.action("invite_accept", {})["ok"]


def test_a_removal_that_stopped_halfway_is_shown_and_finished(browser, tmp_path):
    p = signed_in(browser)
    laptop = other_pc(browser, tmp_path, p)
    c = p._h.client
    real, stop = c._call, {"on": True}
    c._call = lambda m, path, h, b: (503, {"error": "busy"}) if stop["on"] and path == "/v1/vaults/rotate" else real(m, path, h, b)
    cut = p.action("revoke", {"device": laptop.keys.device_id})
    assert not cut["ok"] and cut["recovery_code"]
    stop["on"] = False
    listed = p.action("devices", {})
    assert listed["rotate"] is True
    done = p.action("rotate", {})
    assert done["ok"] and done["recovery_code"] != cut["recovery_code"]
    assert p.action("devices", {})["rotate"] is False


def test_an_old_server_answers_about_without_an_error(browser):
    p = signed_in(browser)
    c = p._h.client
    real = c._call
    c._call = lambda m, path, h, b: (404, {"error": "Not found."}) if path == "/v1/account" else real(m, path, h, b)
    assert p.action("about", {}) == {"ok": True, "old": True, "info": {}}


def test_an_old_server_keeps_the_address_that_was_asked_for(browser):
    def old(method, path, headers, body):
        return (404, {"error": "Not found."}) if path.startswith("/v1/link") else browser.transport(method, path, headers, body)

    p = ap_.AccountPanel(transport=lambda url: old, clock=browser.clock)
    p.open_url = lambda url: None
    asked = p.action("connect", {"url": "https://mine.example"})
    assert asked["code"] == "old" and asked["server"] == "https://mine.example"
    assert p.action("connect", {})["server"] == cl_default()


@pytest.mark.parametrize("how", ["give", "give_memory"])
def test_the_notes_in_the_cloud_go_when_the_user_asks_for_it(browser, how):
    from alice.config import alice_home
    from alice.sync import items, migration
    from alice.sync import memory as mem

    p = signed_in(browser)
    io = items.ClientIO(p._h.client, "cloud")
    assert p.action("give", {"logins": [], "keys": [], "memory": True})["ok"]
    assert migration.FORGET not in io.list()
    notes = alice_home() / "kasa"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "a.md").write_text("tea", encoding="utf-8")
    from alice import hosts

    sync = mem.MemorySync(notes, alice_home() / "sync", hosts.this_host())
    sync.run(io), sync.run(io)
    assert migration.cloud_notes(io.list()) == 1
    if how == "give":
        out = p.action("give", {"logins": [], "keys": [], "memory": False, "forget": True})
    else:
        out = p.action("give_memory", {"on": False, "forget": True})
    assert out["ok"] and "kept_by" not in out
    assert migration.FORGET in io.list() and migration.cloud_notes(io.list()) == 0
    assert (notes / "a.md").read_text(encoding="utf-8") == "tea"
    assert not migration.choices(alice_home() / "sync", p._h.client.account)["memory"]


# ------------------------------------------------------------------------- the one question: should it all work there too?
@pytest.fixture
def pc_with_keys(browser, tmp_path, monkeypatch):
    """A PC in a new account, with two keys, two notes and two AI sign-ins; run() is a sync pass, cloud() the vault's items."""
    from types import SimpleNamespace

    from alice import hosts
    from alice.app import cliproxy
    from alice.config import alice_home
    from alice.sync import items, pc
    from alice.sync import memory as mem

    folder, notes, env = cliproxy.home() / "auths", tmp_path / "kasa", alice_home() / ".env"
    folder.mkdir(parents=True)
    for name in ("claude-a.json", "codex-b.json"):
        (folder / name).write_text('{"type": "x"}')
    notes.mkdir()
    (notes / "Core.md").write_text("about ada")
    (notes / "Work.md").write_text("ada paints")
    env.write_text("GEMINI_API_KEY=g-1\nGROQ_API_KEY=q-1\nOPENAI_BASE_URL=https://x.example\n", encoding="utf-8")
    p = link_panel(browser, [])
    come_back(p, prove(browser, p.action("connect", {})["url"]))
    c = p._h.client
    w = SimpleNamespace(p=p, env=env, home=alice_home() / "sync", account=c.account, notes=notes, folder=folder)
    sync = pc.PcSync(client=lambda: c, clock=browser.clock, running=list, memory=lambda: w.memory())
    w.memory = lambda: mem.MemorySync(notes, w.home, hosts.this_host())
    monkeypatch.setattr(pc, "memory_sync", lambda: w.memory())

    def run():
        pc.hurry()  # the notes' first pass only looks, so there are two
        sync.run_once()
        pc.hurry()
        return sync.run_once()

    def cloud():
        io = items.ClientIO(c, "cloud")
        listing = io.list()
        read = items.read_json(io, [n for n in listing if n.startswith(("env.", "prov."))], listing)
        return {n for n in listing if not items.is_part(n) and not (read.get(n) or {}).get("deleted")}

    w.run, w.cloud = run, cloud
    w.keys = lambda: {n[4:] for n in cloud() if n.startswith("env.")}
    return w


def _where(w):
    return {x["name"]: x["moving_to"] or x["where"] for x in w.p.action("secrets", {})["logins"]}


def test_the_question_says_what_would_go_and_nothing_goes_before_the_yes(pc_with_keys):
    w = pc_with_keys
    r = w.p.action("offer", {})
    assert r == {"ok": True, "show": "all", "keys": ["GEMINI_API_KEY", "GROQ_API_KEY"], "memory": True, "notes": 2, "logins": 2}
    assert w.p.action("offer", {})["show"] == "all"  # looking is no answer
    assert w.p.action("offer", {"again": True})["show"] == "all"
    assert w.run()["logins"] == "waiting" and not w.cloud()
    assert w.p.action("offer_seen", {})["ok"]  # "Not now"
    assert w.p.action("offer", {}) == {"ok": True, "show": ""}
    assert w.run()["logins"] == "waiting" and not w.cloud() and w.p.action("upload", {})["state"] == "ask"


def test_yes_to_all_sends_keys_and_notes_leaves_the_sign_ins_and_later_keys_follow(pc_with_keys):
    w = pc_with_keys
    assert w.p.action("give", {"all": True})["ok"]
    assert w.p.action("offer", {})["show"] == ""
    w.run()
    assert w.keys() == {"GEMINI_API_KEY", "GROQ_API_KEY"}
    assert any(n.startswith("mem.") for n in w.cloud())
    assert _where(w) == {"claude-a.json": "devices", "codex-b.json": "devices"}
    w.env.write_text(w.env.read_text(encoding="utf-8") + "MISTRAL_API_KEY=m-1\n", encoding="utf-8")
    w.run()
    assert "MISTRAL_API_KEY" in w.keys()
    up = w.p.action("upload", {"preview": True})
    assert up["all_keys"] and up["preview"]["keys"] == ["GEMINI_API_KEY", "GROQ_API_KEY", "MISTRAL_API_KEY"]


def test_a_google_connection_goes_up_only_by_its_own_switch(pc_with_keys, monkeypatch):
    from alice.connect import store
    from alice.sync import items

    w = pc_with_keys
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    store.save("gmail:own", access_token="at", refresh_token="rt", email="ada@example.com")
    assert w.p.action("give", {"all": True})["ok"]
    w.run()
    io = items.ClientIO(w.p._h.client, "cloud")
    row = {"name": "gmail:own", "label": "Gmail", "email": "ada@example.com"}
    assert w.p.action("secrets", {})["connections"] == [{**row, "marked": False, "in_cloud": False}]
    assert not any(n.startswith("conn.") for n in io.list())  # the yes to every key isn't one to the mailbox
    assert not w.p.action("secret_conn", {"name": "spotify", "on": True})["ok"]
    assert w.p.action("secret_conn", {"name": "gmail:own", "on": True})["connections"] == [{**row, "marked": True, "in_cloud": False}]
    w.run()
    assert w.p.action("secrets", {})["connections"] == [{**row, "marked": True, "in_cloud": True}]
    w.p.action("secret_conn", {"name": "gmail:own", "on": False})
    w.run()
    assert w.p.action("secrets", {})["connections"] == [{**row, "marked": False, "in_cloud": False}]


@pytest.mark.parametrize("how", ["the list", "the switch"])
def test_a_key_taken_back_after_the_yes_stays_off_when_more_are_added(pc_with_keys, how):
    w = pc_with_keys
    w.p.action("give", {"all": True})
    w.run()
    if how == "the list":
        assert w.p.action("give", {"logins": ["claude-a.json"], "keys": ["GEMINI_API_KEY"], "memory": True})["ok"]
    else:
        assert w.p.action("secret_env", {"name": "GROQ_API_KEY", "on": False})["ok"]
    assert w.p.action("give_memory", {"on": False})["ok"]  # another choice changes nothing about the keys
    w.env.write_text(w.env.read_text(encoding="utf-8") + "MISTRAL_API_KEY=m-1\n", encoding="utf-8")
    w.run()
    assert w.keys() == {"GEMINI_API_KEY", "MISTRAL_API_KEY"}


def test_unticking_every_key_ends_the_yes_for_later_ones_too(pc_with_keys):
    w = pc_with_keys
    w.p.action("give", {"all": True})
    w.run()
    assert w.p.action("give", {"logins": ["claude-a.json"], "keys": [], "memory": False})["ok"]
    w.env.write_text(w.env.read_text(encoding="utf-8") + "MISTRAL_API_KEY=m-1\n", encoding="utf-8")
    w.run()
    assert w.keys() == set() and "all_keys" not in w.p.action("upload", {})


def test_a_stop_takes_the_yes_back(pc_with_keys):
    w = pc_with_keys
    w.p.action("give", {"all": True})
    w.run()
    assert w.p.action("upload_stop", {})["state"] == "stopped"
    w.env.write_text(w.env.read_text(encoding="utf-8") + "MISTRAL_API_KEY=m-1\n", encoding="utf-8")
    w.run()
    assert w.keys() == {"GEMINI_API_KEY", "GROQ_API_KEY"}  # what is there stays, as before; nothing follows
    p = w.p.action("upload", {"preview": True})["preview"]
    assert p["keys"] == ["GEMINI_API_KEY", "GROQ_API_KEY"] and p["keys_left"] == ["MISTRAL_API_KEY"]
    assert w.p.action("offer", {})["show"] == ""


def test_a_pc_from_before_the_question_keeps_its_choices_until_it_is_answered(pc_with_keys):
    from alice.sync import migration

    w = pc_with_keys
    w.p.action("give", {"logins": ["claude-a.json"], "keys": ["GEMINI_API_KEY"], "memory": False})
    (w.home / migration.ASKED).unlink()  # the version before had no question
    w.run()
    assert w.p.action("offer", {})["show"] == "all"
    w.run()
    assert w.keys() == {"GEMINI_API_KEY"} and not any(n.startswith("mem.") for n in w.cloud())
    assert w.p.action("give", {"all": True})["ok"]
    w.run()
    assert w.keys() == {"GEMINI_API_KEY", "GROQ_API_KEY"} and any(n.startswith("mem.") for n in w.cloud())
    assert _where(w) == {"claude-a.json": "cloud", "codex-b.json": "devices"}  # where each was


def test_someone_who_gave_everything_or_has_nothing_to_give_is_not_asked(pc_with_keys, monkeypatch):
    from alice.sync import migration, pc

    w = pc_with_keys
    w.p.action("give", {"logins": [], "keys": ["GEMINI_API_KEY", "GROQ_API_KEY"], "memory": True})
    (w.home / migration.ASKED).unlink()
    assert w.p.action("offer", {})["show"] == ""
    w.p.action("give", {"logins": [], "keys": ["GEMINI_API_KEY"], "memory": True})
    (w.home / migration.ASKED).unlink()
    assert w.p.action("offer", {})["show"] == "all"
    monkeypatch.setattr(pc, "memory_sync", lambda: None)
    w.env.write_text("", encoding="utf-8")
    assert w.p.action("offer", {})["show"] == ""
    (w.home / "upload.json").unlink()
    assert w.p.action("offer", {})["show"] == "list"  # just joined: the list, where the sign-ins are


def test_notes_are_not_given_unasked_when_the_memory_is_off(pc_with_keys, monkeypatch):
    from alice.sync import migration, pc

    w = pc_with_keys
    monkeypatch.setattr(pc, "memory_sync", lambda: None)
    r = w.p.action("offer", {})
    assert r["memory"] is False and r["notes"] == 0
    w.p.action("give", {"all": True})
    assert migration.choices(w.home, w.account)["memory"] is False


def test_a_pc_that_is_not_in_an_account_is_not_asked_and_can_give_nothing(server, monkeypatch):
    p = panel(server)
    assert p.action("offer", {}) == {"ok": True, "show": ""} and server.seen == []
    assert not p.action("give", {"all": True})["ok"] and not p.action("offer_seen", {})["ok"]
