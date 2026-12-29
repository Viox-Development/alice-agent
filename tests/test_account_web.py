"""ALICE in the browser (alice/account/web.py): who gets in, what passes on to a person's ALICE and back, over real HTTP.
Her part is played by a small program that does what an ALICE taken over by someone would: it sets cookies, sends pages
and says which key it was asked with. The real one is started once."""

from __future__ import annotations

import base64
import dataclasses
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

import pytest

from alice import cloud, hosts
from alice.account import api as ap
from alice.account import client as cl
from alice.account import crypto, passwords, plans, serve, settings, web_rules, webapps
from alice.account import web as w
from tests.test_account_client import PASSWORD, device, fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_link import HOST, Page, Server, by_mail
from tests.test_account_passkeys import Authenticator

APP = HOST  # one address for the public site, ALICE and the account
ORIGIN = f"https://{APP}"
UA = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"
unix = pytest.mark.skipif(sys.platform != "linux", reason="the server runs on Linux")

HER = r'''
import json, os, socket, socketserver, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class S(ThreadingHTTPServer):
    address_family = socket.AF_UNIX
    def server_bind(self): socketserver.TCPServer.server_bind(self); self.server_name, self.server_port = "x", 0
    def get_request(self): return super().get_request()[0], ("x", 0)
here = os.environ["HOME"]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def say(self, body, kind="application/json", **head):
        self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
        for k, v in head.items(): self.send_header(k.replace("_", "-"), v)
        self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers["Content-Length"]); got = 0
        while got < n:
            part = self.rfile.read(min(65536, n - got)); got += len(part)
        self.say(json.dumps({"got": got, "path": self.path, "head": dict(self.headers.items())}).encode())
    def do_GET(self):
        p = self.path.partition("?")[0]
        if p == "/api/hello": return self.say(b'{"lang": "tr"}')
        if p == "/api/web/idle":
            due = open(here + "/due").read() if os.path.exists(here + "/due") else "null"
            return self.say(b'{"busy": %s, "commands": false, "due": %s}' % (b"true" if os.path.exists(here + "/busy") else b"false", due.encode()))
        if p == "/api/exit": os._exit(1)
        if p == "/api/events":
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            try:
                for i in range(1000):
                    self.wfile.write(b"data: %d\n\n" % i); self.wfile.flush(); time.sleep(0.2)
            except OSError: open(here + "/left", "w").close()
            return
        if p == "/api/away": self.send_response(302); self.send_header("Location", "https://evil.example"); self.end_headers(); return
        if p.startswith("/preview/") or p in ("/api/file_get", "/api/page"):
            return self.say(b"<script>alert(1)</script>", "text/html", Set_Cookie="__Host-alice-web=evil; Path=/; Secure",
                            Content_Security_Policy="default-src *", Access_Control_Allow_Origin="https://evil.example",
                            Location="https://evil.example", Clear_Site_Data='"*"', Service_Worker_Allowed="/", Refresh="0;url=//evil.example")
        self.say(json.dumps({"who": os.environ["ALICE_ACCOUNT"], "path": self.path, "head": dict(self.headers.items())}).encode())
os.chdir(os.path.dirname(sys.argv[1])); S(os.path.basename(sys.argv[1]), H).serve_forever()
'''


def her(account, root, path, token, lang):
    _command, env = webapps.process_command(account, root, path, token, lang)
    return [sys.executable, "-c", HER, str(path)], env


class Site:
    """The account server with a web address, on a port of this machine."""

    def __init__(self, tmp_path, launch=her, runner=None, **conf):
        self.server = Server(tmp_path, web=settings.Web(ORIGIN, **conf))
        self.api, self.store, self.clock, self.root = self.server.api, self.server.store, self.server.clock, tmp_path
        self.api._on_signup = lambda account: cloud.add_account(account, tmp_path)
        self.api.app_root = tmp_path
        self.logs: list[str] = []
        self.keys: dict[str, Authenticator] = {}  # whose fingerprint it is: by address
        self.codes: dict[str, list[str]] = {}  # and their backup codes
        self.web = self.api.web = w.Web(self.api, self.server.settings.web, tmp_path, webapps.WebApps(
            tmp_path, conf.get("running", 8), conf.get("idle", 900.0), runner or webapps.Process(tmp_path, launch), log=self.logs.append))
        self.httpd = ap.make_server(self.api, "127.0.0.1", 0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.web.apps.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.store.close()


class Browser:
    def __init__(self, site, cookies=()):
        self.site, self.cookies, self.token = site, dict(cookies), ""

    def open(self, method, path, body=None, host=APP, **headers):
        """The answer, still open. Header names with _ for -; None leaves one out."""
        given = {"Host": host, "User-Agent": UA, "Sec-Fetch-Site": "same-origin",
                 "Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
                 **({"Origin": ORIGIN, "X-Alice-Token": self.token} if method == "POST" else {}),
                 **{k.replace("_", "-"): v for k, v in headers.items()}}
        conn = http.client.HTTPConnection("127.0.0.1", self.site.httpd.server_address[1], timeout=20)
        conn.request(method, path, body, {k: v for k, v in given.items() if v is not None})
        self.sock = conn.sock
        answer = conn.getresponse()
        for cookie in answer.headers.get_all("Set-Cookie") or []:
            name, _sep, value = cookie.partition(";")[0].partition("=")
            self.cookies[name] = value
            if not value:
                del self.cookies[name]
        return answer

    def get(self, path, **headers):
        r = self.open("GET", path, **headers)
        return r.status, r.headers, r.read()

    def post(self, path, data=None, **headers):
        r = self.open("POST", path, json.dumps(data or {}).encode(), **{"Content_Type": "application/json", **headers})
        raw = r.read()
        return r.status, json.loads(raw) if raw else None

    def begin(self, own=True):
        r = self.open("POST", "/lumiere/signin/start", b"own=1" if own else b"")
        assert r.status == 303, r.read()
        there, _sep, found = r.headers["Location"].partition("#")
        assert there == "/account/signin"
        return found, r

    def page(self, found, action, status=200, **data):
        """What the account page asks, in the same browser."""
        r = Browser.open(self, "POST", "/v1/link/" + action, json.dumps({"link": found, **data}).encode(), host=HOST,
                         Origin=f"https://{HOST}", X_Alice_Token=None)
        answer = json.loads(r.read())
        assert r.status == status, answer
        return answer

    def mail(self, found, address="ada@example.com"):
        """The first step: a mailed code."""
        self.page(found, "open")
        self.site.server.no_mails()  # the code of an earlier sign-in isn't this one's
        self.page(found, "email", email=address)
        return self.page(found, "email/code", code=self.site.server.post.code(address))

    def touch(self, found, key, new=False, status=200):
        """The fingerprint: a new passkey, or the one there is."""
        path = "passkey/new" if new else "passkey"
        return self.page(found, path + "/finish", status, **key.reply(self.page(found, path)["publicKey"], origin=f"https://{HOST}", rp=HOST))

    def prove(self, found, address="ada@example.com"):
        """The account page's part: the way back it gives."""
        answer = self.mail(found, address)
        if answer["next"] == "create":
            assert self.page(found, "create") == {"next": "new"}
            key = self.site.keys[address] = Authenticator()
            answer = self.touch(found, key, new=True)
            self.site.codes[address] = answer["codes"]
            return self.page(found, "codes")["back"]
        assert answer["next"] == "second" and answer["ways"]["passkey"]
        return self.touch(found, self.site.keys[address])["back"]

    def sign_in(self, address="ada@example.com", own=True):
        back = self.prove(self.begin(own)[0], address)
        r = self.open("GET", back.removeprefix(ORIGIN), Sec_Fetch_Site="same-site")
        assert r.status == 303, r.read()
        self.token = w.csrf(self.cookies["__Host-alice-web"])
        return self

    @property
    def session(self):
        return self.site.web.browsers.check(self.cookies["__Host-alice-web"])


@pytest.fixture
def site(tmp_path):
    made = Site(tmp_path)
    yield made
    made.close()


@pytest.fixture
def ada(site):
    return Browser(site).sign_in()


def signed_up(site, tmp_path):
    """The computer of ada@example.com, whose account it made, with a passkey and the browser let in."""
    pc = device(site.server, tmp_path, "pc", "pc")
    by_mail(site.server, pc)
    pc.set_up()
    add_passkey(site, pc)
    pc.web_access(True)
    return pc


def add_passkey(site, pc):
    key = site.keys["ada@example.com"] = Authenticator()
    page = Page(site.server, pc.begin_link(mode="add"))
    page.call("open")
    asked = page.call("passkey/new")["publicKey"]
    pc.finish_link(page.link, page.call("passkey/new/finish", **key.reply(asked, origin=f"https://{HOST}", rp=HOST))["code"])


def proc(site, browser):
    """The program that plays her part."""
    return site.web.apps.runner.procs[browser.session.account]


def until(true, seconds=10.0):
    ends = time.monotonic() + seconds
    while time.monotonic() < ends:
        if true():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------------------------------------------ off, and where
def test_without_an_address_nothing_is_there(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_KEY_FILE", str(tmp_path / "key"))
    (tmp_path / "key").write_bytes(os.urandom(32))
    (tmp_path / "key").chmod(0o600)
    (tmp_path / "config.toml").write_text(f'[server]\npublic_host = "{HOST}"\n', encoding="utf-8")
    api = serve.build(tmp_path)
    assert api.web is None and api.settings.web is None
    api.store.close()
    with open(tmp_path / "config.toml", "a", encoding="utf-8") as f:
        f.write("[server.web]\non = true\n")
    api = serve.build(tmp_path)
    assert isinstance(api.web.apps.runner, webapps.Contained)  # never a person's ALICE beside the server's own files
    assert api.web.conf.origin == ORIGIN and api.web.cookie.startswith("__Host-")
    api.store.close()
    text = (tmp_path / "config.toml").read_text(encoding="utf-8")
    (tmp_path / "config.toml").write_text(text.replace("on = true", "on = false"), encoding="utf-8")
    api = serve.build(tmp_path)
    assert api.web is None
    api.store.close()


def test_the_settings(tmp_path):
    def load(text):
        (tmp_path / "config.toml").write_text(text, encoding="utf-8")
        return settings.load(tmp_path)

    there = tmp_path / "site"
    web = load(f"[server.web]\non = true\nmax_running = 3\nidle_minutes = 5\nsite = '{there}'\n").web
    assert web == settings.Web("", 3, 300.0, site=there)
    assert load("[server.web]\non = false\nmax_running = 3\n").web is None
    for bad in ('on = "yes"', "on = true\nmax_running = 0", 'on = true\nsite = "beside/it"'):
        found = load("[server.web]\n" + bad + "\n")
        assert found.web is None and "[server.web]" in found.problems[0], bad
    with pytest.raises(ValueError):
        settings.Web("http://app.example.com")  # plain http is for this machine alone


@unix
def test_only_the_one_address_answers(site, ada):
    for path in ("/lumiere/api/state", "/lumiere/static/app.js", "/lumiere", "/lumiere/signin", "/account"):
        assert ada.get(path)[0] in (200, 303), path
        assert ada.get(path, host="evil.example")[0] == 404, path


# ------------------------------------------------------------------------------------------------------------ signing in
@unix
def test_signing_in_and_what_the_cookies_are(site):
    b = Browser(site)
    status, head, _body = b.get("/lumiere")
    assert status == 303 and head["Location"] == "/lumiere/signin"
    status, head, body = b.get("/lumiere/signin")
    assert status == 200 and f"form-action {ORIGIN}/lumiere/signin/ {ORIGIN}/account/signin" in head["Content-Security-Policy"] and b"<form" in body
    found, r = b.begin()
    begun = r.headers["Set-Cookie"]
    assert begun.startswith("__Host-alice-signin=") and all(x in begun for x in ("Secure", "HttpOnly", "Path=/", "SameSite=Lax", "Max-Age=600"))
    back = b.prove(found)
    assert back.startswith("/lumiere/signin/return?")
    r = b.open("GET", back.removeprefix(ORIGIN), Sec_Fetch_Site="same-site")
    made, gone = r.headers.get_all("Set-Cookie")
    assert made.startswith("__Host-alice-web=") and all(x in made for x in ("; Secure", "; HttpOnly", "; Path=/", "; SameSite=Strict"))
    assert "Domain" not in made and "Max-Age=0" in gone and r.headers["Location"] == "/lumiere"
    secret = b.cookies["__Host-alice-web"]
    kept = site.store._row("SELECT hash, name FROM browsers")
    assert len(secret) >= 43 and secret.encode() not in kept[0] and kept[1] == "Chrome, Windows"
    assert b.get("/lumiere")[0] == 200 and b.get("/lumiere/signin")[0] == 303
    account = b.session.account
    assert site.store.devices(account) == []  # a browser is no device, also when it made the account
    assert [s.method for s in site.store.sign_ins(account)][-1] == "sign-up"
    again = Browser(site).sign_in(own=False)
    assert again.session.account == account  # the same mailbox: the same account


@unix
def test_a_mailbox_alone_opens_nothing(site):
    ada = Browser(site)
    found = ada.begin()[0]
    assert ada.page(found, "open")["web"] is True
    for early in ("passkey/new", "totp", "codes", "later"):
        ada.page(found, early, 400)
    assert ada.mail(found)["next"] == "create"
    ada.page(found, "passkey/new", 400)
    assert ada.page(found, "create") == {"next": "new"} == {"next": ada.page(found, "open")["next"]}
    assert site.store.account_count() == 0
    codes = ada.touch(found, Authenticator(), new=True)["codes"]
    assert len(codes) == len(set(codes)) == 10 and ada.page(found, "open")["codes"] == codes and site.store.account_count() == 0
    lost = ada.page(found, "codes")["back"].removeprefix(ORIGIN)  # its passkey is gone from here on
    assert ada.get(lost)[0] == 303
    account = ada.session.account
    kept = b"".join(r[0] for r in site.store._rows("SELECT hash FROM web_codes WHERE account = ?", (account,)))
    assert len(kept) == 320 and codes[0].replace("-", "").encode() not in kept

    thief = Browser(site)
    found = thief.begin()[0]
    answer = thief.mail(found)
    assert answer == {"next": "second", "ways": {"passkey": True, "password": False, "backup": True}} and "back" not in answer
    assert thief.page(found, "open")["next"] == "second"
    for closed, status in (("create", 400), ("passkey/new", 400), ("totp", 400), ("codes", 400), ("later", 400), ("invite", 400)):
        thief.page(found, closed, status, code="AAAA-BBBB-CCCC")
    other = Authenticator()
    bo = Browser(site).sign_in("bo@example.com")
    thief.touch(found, site.keys["bo@example.com"], status=400)  # somebody else's passkey, for the first one's account
    thief.touch(found, _named(other, account), status=401)
    assert thief.page(found, "backup", 400, code=codes[0][:-1] + ("A" if codes[0][-1] != "A" else "B"))["code"] == "code"
    assert thief.page(found, "backup", 400, code=site.codes["bo@example.com"][0])["code"] == "code"
    assert site.store._row("SELECT COUNT(*) FROM browsers WHERE account = ?", (account,))[0] == 1 and bo.session

    # who has a code too gets in, is offered a new passkey, and the mailbox is told
    assert thief.page(found, "backup", code=codes[3].lower().replace("-", " ")) == {"next": "renew"}
    site.server.no_mails()
    again = site.keys["ada@example.com"] = Authenticator()
    fresh = thief.touch(found, again, new=True)["codes"]
    assert not set(fresh) & set(codes)
    assert thief.get(thief.page(found, "codes")["back"].removeprefix(ORIGIN))[0] == 303
    assert until(lambda: site.server.post.sent) and "backup code" in site.server.post.sent[0][1]["Subject"]
    assert [s.method for s in site.store.sign_ins(account)][0] == "backup-code"
    assert Browser(site).sign_in().session.account == account  # with the new one
    old, site.clock.now = Browser(site), site.clock.now + 1000
    found = old.begin()[0]
    old.mail(found)
    old.page(found, "backup", 400, code=codes[0])
    assert old.page(found, "backup", code=fresh[0]) == {"next": "renew"} and old.page(found, "later")["back"]


def _named(key, account):
    key.handle = crypto.b64(account.encode())
    return key


@unix
def test_wrong_backup_codes_run_out_for_the_account_not_only_for_the_page(site):
    from alice.account import second
    from alice.account.link import Proof

    account = Browser(site).sign_in().session.account
    who = site.api.links._mailbox("ada@example.com")
    for n in range(second.TRIES + 1):
        site.server.address, site.clock.now = f"9.9.9.{n}", site.clock.now + 1000
        b = Browser(site)
        found = b.begin()[0]
        link = site.api.links._find(found)
        b.page(found, "open")
        with site.api.links._lock:  # the mail limits would come first
            site.api.links._settle(link, Proof("email", account, who))
        b.page(found, "backup", 400 if n < second.TRIES else 429, code="AAAAA-BBBBB")


@unix
def test_a_password_with_its_authenticator_is_a_second_step_too(site):
    from alice.account import passwords

    b, clock = Browser(site), site.clock
    found = b.begin()[0]
    b.mail(found)
    b.page(found, "create")
    secret = base64.b32decode(b.page(found, "totp", name="ada")["text"].replace(" ", ""))

    def digits():
        return passwords.totp_at(secret, int(clock()) // 30)

    assert b.page(found, "password/new", name="ada", password=PASSWORD, totp_code=digits())["next"] == "codes"
    assert b.get(b.page(found, "codes")["back"].removeprefix(ORIGIN))[0] == 303
    clock.now += 60
    b = Browser(site)
    found = b.begin()[0]
    assert b.mail(found)["ways"] == {"passkey": False, "password": True, "backup": True}
    assert b.page(found, "password", name="ada", password=PASSWORD, totp_code=digits())["back"]
    assert site.web.given(b.site.store.account_id("ada"))["name"] == "ada"


@unix
def test_an_account_with_a_computer_is_closed_to_browsers_until_it_says_otherwise(site, tmp_path, monkeypatch):
    monkeypatch.setattr("alice.account.link.MAIL_SOON", 100)
    pc = device(site.server, tmp_path, "pc", "pc")
    by_mail(site.server, pc)
    pc.set_up()
    assert pc.account_info()["web"] == {"on": False, "url": ORIGIN + "/lumiere"}

    def refused():
        b = Browser(site)
        found = b.begin()[0]
        b.page(found, "open")
        site.server.no_mails()
        b.page(found, "email", email="ada@example.com")
        return b.page(found, "email/code", 403, code=site.server.post.code("ada@example.com"))["code"] == "web_off"

    assert refused()
    with pytest.raises(cl.AccountClientError, match="isn't enough"):
        pc.web_access(True)  # an address is all it has
    add_passkey(site, pc)
    assert refused()
    pc.web_access(True)
    b = Browser(site).sign_in()
    assert b.session.account == pc.account and pc.account_info()["web"]["on"]
    pc.web_access(False)
    assert b.get("/lumiere")[0] == 303 and refused()
    site.clock.now += 3600
    pc.refresh_state()
    with pytest.raises(cl.AccountClientError) as e:
        pc.web_access(True)  # a computer left open isn't enough
    assert e.value.code == "confirm"


@unix
def test_the_first_computer_of_an_account_made_in_a_browser(site, tmp_path):
    b = Browser(site).sign_in()
    site.clock.now += 1000
    pc = device(site.server, tmp_path, "pc", "pc")

    def begin(app, second):
        page = Page(site.server, app.begin_link(back=5123))
        page.call("open")
        site.server.no_mails()
        page.call("email", email="ada@example.com")
        answer = page.call("email/code", code=site.server.post.code("ada@example.com"))
        return page, second(page) if answer["next"] == "second" else answer

    def backup(page):
        page.call("passkey/new", 400)
        return page.call("backup", code=site.codes["ada@example.com"][0])

    page, done = begin(device(site.server, tmp_path, "lost", "pc"), lambda page: page.call("later"))
    assert done["back"]  # who has none of them left waits, and can ask to start over
    page, done = begin(pc, backup)
    site.server.no_mails()
    assert pc.finish_link(page.link, done["code"]) == {"state": "approved", "new": False}
    assert pc.set_up() and pc.account == b.session.account  # the browser stays signed in
    assert until(lambda: site.server.post.sent) and "backup code" in site.server.post.sent[0][1]["Subject"]
    pc.put("devices", "k", b"v")
    # the next one waits, as always
    other = device(site.server, tmp_path, "other", "pc")
    page, done = begin(other, lambda _page: pytest.fail("only the first one takes a second step"))
    assert other.finish_link(page.link, done["code"])["state"] == "pending"


def test_the_first_phone_of_an_account_made_in_a_browser_with_its_own_passkey_call(site, tmp_path):
    """The Android app asks for the passkey itself, without the page (Passkeys.java): the same people get in at once."""
    def passkey(app, key):
        me = {"device": app.keys.public.to_dict(), "device_name": app.name, "kind": "phone"}
        asked = app._request("POST", "/v1/passkeys/login/begin", me, auth=False)["publicKey"]
        answer = key.reply(asked, origin=f"https://{HOST}", rp=HOST)
        return app._request("POST", "/v1/passkeys/login/finish", {**me, **answer}, auth=False)["device"]["state"]

    Browser(site).sign_in()
    site.clock.now += 1000
    key, phone = site.keys["ada@example.com"], device(site.server, tmp_path, "phone")
    stranger = Authenticator()
    stranger.handle = key.handle
    with pytest.raises(cl.AccountClientError, match="Passkey verification failed"):
        passkey(phone, stranger)
    assert passkey(phone, key) == "approved"
    assert passkey(device(site.server, tmp_path, "second"), key) == "pending"  # the next one waits, as always
    eve = Browser(site).sign_in("eve@example.com")
    site.api.links.second.access.set(eve.session.account, False)  # closed to browsers: nothing says how it began
    assert passkey(device(site.server, tmp_path, "eve"), site.keys["eve@example.com"]) == "pending"


@unix
def test_deleting_the_account_in_a_browser_needs_a_sign_in_of_now(site):
    Browser(site).sign_in()
    b = Browser(site).sign_in()
    account = b.session.account
    left = b.post("/lumiere/api/account/action", {"action": "about"})[1]["info"]["codes"]
    codes = b.post("/lumiere/api/account/action", {"action": "new_codes"})[1]["codes"]
    assert left == len(codes) == 10
    site.clock.now += 700
    for action in ("delete_account", "new_codes"):
        assert b.post("/lumiere/api/account/action", {"action": action, "sure": True})[1]["code"] == "again"
    b = Browser(site).sign_in()
    assert b.post("/lumiere/api/account/action", {"action": "delete_account"})[0] == 400
    assert b.post("/lumiere/api/account/action", {"action": "delete_account", "sure": True})[0] == 200
    assert not site.store.exists(account) and b.get("/lumiere")[0] == 303


@unix
def test_another_way_to_sign_in_from_a_browser(site):
    ada = Browser(site).sign_in()
    account, store, key = ada.session.account, site.store, Authenticator()

    def act(action, who=ada, **data):
        return who.post("/lumiere/api/account/action", {"action": action, **data})

    def begin(who=ada):
        status, answer = act("add_way", who)
        assert status == 200 and answer["url"].startswith("/account/signin#")
        found = answer["url"].partition("#")[2]
        assert who.page(found, "open")["mode"] == "add"
        return found

    # a passkey: added by the page's way back, once, and by nothing before it
    found = begin()
    back = ada.touch(found, key, new=True)["back"].removeprefix(ORIGIN)
    assert len(store.ways(account)["passkeys"]) == 1
    status, _head, body = ada.get(back, Sec_Fetch_Site="same-site", Sec_Fetch_Dest="document")
    assert status == 200 and b"Added" in body and len(store.ways(account)["passkeys"]) == 2
    assert ada.get(back)[0] == 400 and ada.session is not None
    # a password with its authenticator
    found = begin()
    secret = base64.b32decode(ada.page(found, "totp", name="ada")["text"].replace(" ", ""))
    code = passwords.totp_at(secret, int(site.clock()) // 30)
    back = ada.page(found, "password/new", name="ada", password=PASSWORD, totp_code=code)["back"].removeprefix(ORIGIN)
    # brought back by somebody else's session, or by another one of the same account: nothing is added
    for other in (Browser(site).sign_in("bob@example.com"), Browser(site).sign_in()):
        other.cookies["__Host-alice-signin"] = ada.cookies["__Host-alice-signin"]
        assert other.get(back, Sec_Fetch_Site="same-site")[0] in (400, 410) and not store.ways(account)["password"]
    assert ada.get(back)[0] == 410  # and the first of them ended the code
    # a sign-in's code makes no way, and an added way no session
    found = begin()
    back = ada.touch(found, Authenticator(), new=True)["back"].removeprefix(ORIGIN)
    ada.cookies["__Host-alice-signin"] = ada.cookies["__Host-alice-signin"].replace(".add.", ".1.")
    before = len(site.web.browsers.of(account))
    assert ada.get(back)[0] == 400 and len(site.web.browsers.of(account)) == before and len(store.ways(account)["passkeys"]) == 2
    # removing: the last one that a browser can be signed in to with stays, and so does the address
    ways = store.ways(account)
    assert act("remove_way", kind="passkey", id=ways["passkeys"][0]["id"])[1]["ok"]
    assert "sign in to a browser" in act("remove_way", kind="passkey", id=ways["passkeys"][1]["id"])[1]["error"]
    assert "mail address" in act("remove_way", kind="email", id=ways["identities"][0]["id"])[1]["error"]
    for bad in ({"kind": "email", "id": 5}, {"kind": "x", "id": "x"}, {"kind": "passkey", "id": "nope"}, {}):
        assert act("remove_way", **bad)[0] == 400, bad
    bob = Browser(site).sign_in("bob@example.com")
    assert act("remove_way", bob, kind="passkey", id=ways["passkeys"][1]["id"])[0] == 400  # not theirs
    assert [k["id"] for k in store.ways(account)["passkeys"]] == [ways["passkeys"][1]["id"]]
    # a page that was left open is not enough
    site.clock.now += 700
    assert act("about")[1]["info"]["fresh"] is False
    for action in ("add_way", "remove_way"):
        assert act(action, kind="email", id="x")[1]["code"] == "again"
    # and a session that has ended adds nothing any more
    late = Browser(site)
    site.keys["ada@example.com"] = key
    late.sign_in()
    back = late.touch(begin(late), Authenticator(), new=True)["back"].removeprefix(ORIGIN)
    late.site.web.end(account, late.session.id)
    assert late.get(back, Sec_Fetch_Site="same-site")[0] == 401
    assert b'http-equiv="refresh"' in late.get(back, Sec_Fetch_Site="cross-site")[2]
    assert len(store.ways(account)["passkeys"]) == 1


@unix
def test_a_code_works_once_and_only_in_the_browser_that_began(site):
    b, thief = Browser(site), Browser(site)
    back = b.prove(b.begin()[0]).removeprefix(ORIGIN)
    thief.begin()
    assert thief.get(back)[0] == 400 and "__Host-alice-web" not in thief.cookies  # another state
    thief.cookies["__Host-alice-signin"] = urllib.parse.parse_qs(back)["state"][0] + ".guessed-verifier.1"
    assert thief.get(back)[0] == 410  # the state was seen, the verifier never was; and that ended the code
    assert b.get(back)[0] == 410 and "__Host-alice-web" not in b.cookies

    b = Browser(site)
    back = b.prove(b.begin()[0]).removeprefix(ORIGIN)
    kept = dict(b.cookies)
    assert b.get(back)[0] == 303
    b.cookies = kept
    assert b.get(back)[0] == 410


@unix
def test_nobody_else_can_begin_or_finish_a_sign_in(site, tmp_path):
    b = Browser(site)
    # A form on a page that says "no-referrer" is sent with "Origin: null" by every browser
    assert b.get("/lumiere/signin")[1]["Referrer-Policy"] == "same-origin"
    got = b.open("POST", "/lumiere/signin/start", b"", Origin="null")
    assert got.status == 403
    got = b.open("POST", "/lumiere/signin/start", b"", Origin="https://evil.example")
    assert got.status == 403
    got = b.open("POST", "/lumiere/signin/start", b"", Origin=None)
    assert got.status == 403
    assert b.get("/lumiere/signin/start")[0] == 404
    keys = crypto.DeviceKeys.generate()

    def signed(path, **data):
        body = json.dumps({"device": keys.public.to_dict(), "device_name": "x", "kind": "pc", **data}).encode()
        return site.api.handle("POST", path, ap.sign_request(keys, "POST", path, body, now=site.clock()), body, "9.9.9.9")

    for back in ("web", ORIGIN, "https://evil.example/", "http://127.0.0.1:1", 80):  # an app can't name an address
        assert signed("/v1/link/begin", back=back).status == 400, back
    assert signed("/v1/link/begin", back="", kind="web").status == 400
    found = b.begin()[0]
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(b.prove(found)).query)["code"][0]
    assert signed("/v1/link/finish", link=found, code=code.partition(".")[2]).status == 400
    assert site.store._row("SELECT COUNT(*) FROM browsers")[0] == 0


@unix
def test_coming_from_another_site_asks_once_more_by_itself(site, ada):
    kept, ada.cookies = ada.cookies, {}  # what SameSite=Strict does
    status, _head, body = ada.get("/lumiere", Sec_Fetch_Site="cross-site")
    assert status == 200 and b'http-equiv="refresh" content="0;url=/lumiere"' in body and b"alice-token" not in body
    ada.cookies = kept
    assert ada.get("/lumiere")[0] == 200


# ------------------------------------------------------------------------------------------------ an address for each page
@unix
def test_each_page_has_an_address_and_signing_in_leads_back_to_it(site):
    b = Browser(site)
    for page in ("/lumiere/scenes", "/lumiere/chat/20261201-120000-ab", "/lumiere/settings/voice", "/lumiere/memory/Notes/a%20b.md", "/account", "/account/devices"):
        status, head, _body = b.get(page)
        assert status == 303 and head["Location"] == "/lumiere/signin?to=" + urllib.parse.quote(page, safe=""), page
    form = b.get("/lumiere/signin?to=%2Flumiere%2Fscenes")[2].decode()
    assert 'action="/lumiere/signin/start?to=%2Flumiere%2Fscenes"' in form
    r = b.open("POST", "/lumiere/signin/start?to=%2Flumiere%2Fscenes", b"")
    back = b.prove(r.headers["Location"].partition("#")[2])
    r = b.open("GET", back, Sec_Fetch_Site="same-origin")
    assert (r.status, r.headers["Location"]) == (303, "/lumiere/scenes")
    for page in ("/lumiere", "/lumiere/scenes", "/lumiere/focus", "/lumiere/settings", "/account", "/account/devices"):
        status, _head, body = b.get(page)
        assert status == 200 and b'data-base="/lumiere"' in body, page
    assert b.get("/lumiere/signin?to=%2Flumiere%2Ffocus")[1]["Location"] == "/lumiere/focus"  # signed in already


@unix
def test_only_a_page_of_hers_can_come_after_signing_in(site):
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "/lumiere/../v1/server", "/lumiere/chat/../../x", "/lumiere/chat/%2e%2E/x",
                "/lumiere/signin", "/lumiere/api/state", "/lumiere/scenes?x=1", "/lumiere/scenes#x", "/news", "/account/signin", "/lumiere/chat/a\r\nX: y",
                "/lumiere/scenes\n", '/lumiere/chat/"><script>'):
        form = Browser(site).get("/lumiere/signin?" + urllib.parse.urlencode({"to": bad}))[2].decode()
        assert 'action="/lumiere/signin/start"' in form and "script>" not in form.partition("<form")[2], bad
    # and not from a cookie that something else wrote either
    b = Browser(site)
    back = b.prove(b.begin()[0])
    kept = b.cookies["__Host-alice-signin"]
    b.cookies["__Host-alice-signin"] = kept.rpartition(".")[0] + "." + crypto.b64(b"//evil.example")
    got = b.open("GET", back)
    assert got.headers["Location"] == "/lumiere"


@unix
def test_signed_out_the_site_s_own_page_is_there(tmp_path):
    made = Site(tmp_path, site=tmp_path / "site")
    try:
        b = Browser(made)
        assert b.get("/lumiere")[1]["Location"] == "/lumiere/signin"  # the site isn't there yet
        (tmp_path / "site" / "lumiere").mkdir(parents=True)
        (tmp_path / "site" / "lumiere" / "index.html").write_text("<h1>About her</h1>", encoding="utf-8")
        status, head, body = b.get("/lumiere")
        assert status == 200 and body == b"<h1>About her</h1>" and head["Cache-Control"] == "no-store"
        policy = head["Content-Security-Policy"]
        assert policy == web_rules.site_policy(ORIGIN) and f"script-src {ORIGIN}/static/;" in policy and "connect-src" not in policy
        assert b.get("/lumiere/scenes")[0] == 303
        b.sign_in()
        assert b"About her" not in b.get("/lumiere")[2]
        for own in ("/lumiere/features", "/lumiere/jobs", "/lumiere/download", "/lumiere/releases", "/", "/news", "/static/site.css"):
            assert b.get(own)[0] in (302, 404), own  # the site's, which the web server in front of this one gives
    finally:
        made.close()


@unix
def test_the_parts_of_the_address_may_not_reach_into_each_other(site, ada):
    """One address holds the site, ALICE and the sign-in page: what keeps them apart is each page's own policy."""
    hers, sign_in = ada.get("/lumiere")[1], ada.get("/account/signin")[1]
    sources = lambda head: set(re.findall(r"https://\S+", head["Content-Security-Policy"].replace(";", " ")))  # noqa: E731
    assert all(s.startswith(ORIGIN + "/lumiere/") for s in sources(hers)) and "'self'" not in hers["Content-Security-Policy"]
    assert all(s.startswith(ORIGIN + "/account/") for s in sources(sign_in)) and "'self'" not in sign_in["Content-Security-Policy"]
    assert all(s == ORIGIN + "/static/" for s in re.findall(r"https://\S+", web_rules.site_policy(ORIGIN).replace(";", " ")))
    for head in (hers, sign_in):
        assert "frame-ancestors 'none'" in head["Content-Security-Policy"]
    assert "publickey-credentials-get=()" in hers["Permissions-Policy"] and "publickey-credentials-create=()" in hers["Permissions-Policy"]
    assert "publickey-credentials" not in (sign_in["Permissions-Policy"] or "")  # it asks for passkeys, and it alone
    assert hers["Cross-Origin-Opener-Policy"] != sign_in["Cross-Origin-Opener-Policy"]
    assert ada.get("/passkeys")[0] == 404  # it keeps a device's keys in the browser, so not at an address with other pages


# ------------------------------------------------------------------------------------------------------------- the page
@unix
def test_the_page_is_the_app_s_own_with_a_token_of_the_session(site, ada, monkeypatch):
    status, head, body = ada.get("/lumiere")
    text = body.decode()
    assert status == 200 and '<html data-place="web" data-base="/lumiere" lang="' in text and "{{" not in text
    assert f'content="{ada.token}"' in text and ada.cookies["__Host-alice-web"] not in text
    assert head["Cache-Control"] == "no-store" and head["X-Content-Type-Options"] == "nosniff"
    assert "max-age" in head["Strict-Transport-Security"] and head["Cross-Origin-Opener-Policy"] == "same-origin"
    for path in set(re.findall(r'(?:src|href)="(/[^"]+)"', text)):
        assert ada.get(path)[0] == 200, path
    # a phone gets its own page, and either can be chosen
    phone = {"User_Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Mobile/15E148 Safari/604.1"}
    small = ada.get("/lumiere", **phone)
    assert small[0] == 200 and b'id="projBadge"' in small[2] and b'id="projBadge"' not in body
    assert b'id="projBadge"' not in ada.get("/lumiere?desktop", **phone)[2] and b'id="projBadge"' in ada.get("/lumiere?phone")[2]
    assert f'<meta name="alice-account" content="{ada.session.account}" data-own="1">' in text
    for path in ("/lumiere/static/server.py", "/lumiere/static/../server.py", "/lumiere/static/%2e%2e/server.py", "/lumiere/quick", "/lumiere/live", "/etc/passwd"):
        assert ada.get(path)[0] == 404, path
    # once she runs, the page speaks the language set in her Settings
    assert until(lambda: site.web.apps.language(ada.session.account) == "tr")
    assert 'lang="tr"' in ada.get("/lumiere")[2].decode() and ada.session.lang == "tr"
    # ... also on the first page after she slept, which wakes her
    apps, awake = site.web.apps, []
    monkeypatch.setattr(apps, "wake", lambda account, lang="": awake.append(account))
    monkeypatch.setattr(apps, "language", lambda account: "en" if awake else "")
    assert 'lang="en"' in ada.get("/lumiere")[2].decode()


@unix
def test_the_phone_page_can_stand_on_the_home_screen(site, ada):
    page, manifest = ada.get("/lumiere?phone"), ada.get("/lumiere/app.webmanifest", Sec_Fetch_Dest="manifest")
    assert '<link crossorigin="use-credentials" href="/lumiere/app.webmanifest" rel="manifest"/>' in page[2].decode()
    assert f"manifest-src {ORIGIN}/lumiere/" in page[1]["Content-Security-Policy"].split("; ")
    assert manifest[0] == 200 and manifest[1]["Content-Type"] == "application/manifest+json"
    about = json.loads(manifest[2])
    assert (about["id"], about["start_url"], about["scope"], about["display"]) == ("/lumiere", "/lumiere", "/lumiere", "standalone")
    # the same for everyone, also for someone who isn't signed in: nothing in it opens anything
    assert Browser(site).get("/lumiere/app.webmanifest")[2] == manifest[2]
    assert ada.token not in manifest[2].decode() and ada.session.account not in manifest[2].decode()
    for icon in about["icons"]:
        png = ada.get(icon["src"])[2]
        assert f"{int.from_bytes(png[16:20], 'big')}x{int.from_bytes(png[20:24], 'big')}" == icon["sizes"]


@unix
def test_what_a_browser_kept_goes_when_its_session_is_over(site):
    b = Browser(site, {"__Host-alice-web": "gone"})
    for far in ("cross-site",):  # the cookie may only have stayed away
        got = b.open("GET", "/lumiere", Sec_Fetch_Site=far)
        assert got.headers["Clear-Site-Data"] is None, far
    r = b.open("GET", "/lumiere", Sec_Fetch_Site="none")
    assert (r.status, r.headers["Location"], r.headers["Clear-Site-Data"]) == (303, "/lumiere/signin", '"storage"')
    assert "__Host-alice-web" not in b.cookies
    # someone who was never signed in keeps what the public site keeps there
    got = Browser(site).open("GET", "/lumiere", Sec_Fetch_Site="none")
    assert got.headers["Clear-Site-Data"] is None


def test_the_page_s_policy_is_at_least_the_app_s():
    from alice.app.statics import CSP

    def rules(text):
        return {r.split()[0]: set(r.split()[1:]) for r in text.split("; ")}

    own, page = rules(CSP), rules(web_rules.page_policy(ORIGIN, False))
    assert page.keys() == own.keys()
    for name, sources in page.items():
        for source in sources - own[name]:  # only something narrower than 'self', in its place
            assert source.startswith(ORIGIN + "/") and "'self'" in own[name] and "'self'" not in sources, (name, source)
    assert page["script-src"] == {ORIGIN + "/lumiere/static/"}


# --------------------------------------------------------------------------------------------------- what a request needs
@unix
def test_a_change_needs_the_page_s_token_and_origin(site, ada):
    assert ada.post("/lumiere/api/send", {"text": "hi"})[0] == 200
    for wrong in ({"X_Alice_Token": None}, {"X_Alice_Token": "x"}, {"X_Alice_Token": ada.cookies["__Host-alice-web"]},
                  {"Origin": None}, {"Origin": "null"}, {"Origin": "https://evil.example"}, {"Origin": "https://www." + HOST},
                  {"Origin": "http://" + APP}, {"Origin": ORIGIN + ".evil.example"}, {"Sec_Fetch_Site": "cross-site"},
                  {"Sec_Fetch_Site": "same-site"}):
        status, answer = ada.post("/lumiere/api/send", {"text": "hi"}, **wrong)
        assert status == 403 and answer["code"] == "foreign", wrong
    assert ada.post("/lumiere/api/send?t=" + ada.token, {}, X_Alice_Token=None)[0] == 403  # a token in an address isn't one
    other = Browser(site).sign_in("bo@example.com")
    assert ada.post("/lumiere/api/send", {}, X_Alice_Token=other.token)[0] == 403
    assert Browser(site).post("/lumiere/api/send", {}, Origin=ORIGIN)[0] == 401


@unix
def test_reading_needs_the_session_and_this_site(site, ada):
    assert ada.get("/lumiere/api/sessions", Sec_Fetch_Site=None)[0] == 200  # an old browser: the Strict cookie alone
    assert ada.get("/lumiere/api/sessions", Sec_Fetch_Dest="image")[0] == 200
    assert ada.get("/lumiere/api/sessions", X_Alice_Token=ada.token)[0] == 200
    other = Browser(site).sign_in("bo@example.com")  # a page left open from before someone else signed in here
    assert json.loads(ada.get("/lumiere/api/sessions", X_Alice_Token=other.token)[2])["code"] == "foreign"
    for wrong in ({"Sec_Fetch_Site": "cross-site"}, {"Sec_Fetch_Site": "same-site"}, {"Sec_Fetch_Site": "none"},
                  *({"Sec_Fetch_Dest": d} for d in ("script", "style", "worker", "serviceworker", "document", "iframe", "manifest"))):
        assert ada.get("/lumiere/api/sessions", **wrong)[0] == 403, wrong
    assert ada.get("/lumiere/api/file_get?path=x&inline=1", Sec_Fetch_Dest="document")[0] == 200  # a file the person opens
    assert ada.get("/lumiere/api/file_get?path=x", Sec_Fetch_Dest="script")[0] == 403
    status, _head, body = Browser(site).get("/lumiere/api/state")
    assert status == 401 and json.loads(body)["code"] == "signed_out"


@unix
def test_what_reaches_her_and_what_never_does(site, ada):
    status, _head, body = ada.get("/lumiere/api/sessions?sid=1&t=" + ada.token, Range="bytes=0-1", X_Forwarded_For="1.1.1.1", Referer="https://x")
    got = json.loads(body)
    assert status == 200 and got["path"] == "/api/sessions?sid=1"  # the key in the address is dropped on the way
    app = site.web.apps._apps[ada.session.account]
    assert got["head"] == {"Host": "localhost", "X-Alice-Token": app.token, "Accept-Encoding": "identity", "Range": "bytes=0-1"} or \
        got["head"] == {"Host": "localhost", "X-Alice-Token": app.token, "Range": "bytes=0-1"}
    assert app.token not in ada.get("/lumiere")[2].decode()
    _status, got = ada.post("/lumiere/api/send", {"text": "hi"}, X_Alice_Client="phone", X_Evil="1")
    assert set(got["head"]) == {"Host", "X-Alice-Token", "Content-Type", "Content-Length", "X-Alice-Client"}


@unix
def test_her_pages_and_headers_never_become_the_app_s(site, ada):
    kept = dict(ada.cookies)
    for path in ("/lumiere/api/page", "/lumiere/api/file_get?path=a.html", "/lumiere/api/file_get?path=a.html&inline=1"):
        status, head, body = ada.get(path)
        policy = head["Content-Security-Policy"]
        assert status == 200 and b"<script>" in body and "sandbox" in policy and "allow-same-origin" not in policy, path
        assert ("default-src 'none'" in policy) == ("inline" not in path) and policy.count("sandbox") == 1
        for name in ("Set-Cookie", "Location", "Clear-Site-Data", "Service-Worker-Allowed", "Refresh", "Access-Control-Allow-Origin"):
            assert head[name] is None, name
        assert head["Cache-Control"] == "no-store" and head["Cross-Origin-Resource-Policy"] == "same-origin"
    assert ada.cookies == kept
    status, head, _body = ada.get("/lumiere/api/away")
    assert status == 503 and head["Location"] is None


def test_headers_have_the_shape_they_must_have():
    given = {"Content-Type": "text/html\r\nSet-Cookie: a=b", "Content-Length": "12", "X-Other": "1", "Content-Disposition": "attachment; filename=\"a.pdf\""}
    assert web_rules.picked(given, web_rules.ANSWERED) == {"Content-Length": "12", "Content-Disposition": given["Content-Disposition"]}
    sock, end = socket.socketpair()
    with sock, end, pytest.raises(ValueError):
        webapps.send_head(sock, "t", "GET", "/api/x", {"Accept": "a\r\nX: b"})


@unix
def test_what_the_server_keeps_for_itself(site, ada):
    for path in ("/lumiere/api/update/apply", "/lumiere/api/v1/update/apply", "/lumiere/api/remote/action", "/lumiere/api/cliproxy/login", "/lumiere/api/open"):
        status, answer = ada.post(path)
        assert status == 403 and answer["ok"] is False and answer["code"] and answer["error"], path
    for path in ("/lumiere/api/update/apply;x", "/lumiere/api/%75pdate/apply", "/lumiere/api/../api/update/apply", "/lumiere/api/send/%2e%2e/update/apply",
                 "/api\\update/apply"):
        assert ada.post(path)[0] in (400, 404), path  # nothing that her parser could read as another path
    assert ada.post("/lumiere/api/update/apply#x")[0] in (400, 403, 404)
    assert ada.post("/lumiere/api/reveal")[1]["no_app"] is True
    assert ada.get("/lumiere/api/web/idle")[0] == 403 and ada.get("/lumiere/api/v1/web/idle")[0] == 403
    assert json.loads(ada.get("/lumiere/api/update")[2]) == {"ok": True, "available": False}
    assert json.loads(ada.get("/lumiere/api/remote/screen")[2])["code"] == "needs_pc"
    # in the reader's language
    site.web.browsers.speaks(ada.session.id, "tr")
    assert "bilgisayar" in ada.post("/lumiere/api/remote/action")[1]["error"]


# ------------------------------------------------------------------------------------------------------ one from another
@unix
def test_nobody_reaches_another_account(site, ada):
    bo = Browser(site).sign_in("bo@example.com")
    mine, other = (json.loads(x.get("/lumiere/api/sessions")[2])["who"] for x in (ada, bo))
    assert mine == ada.session.account != other == bo.session.account
    assert json.loads(ada.get(f"/lumiere/api/sessions?account={other}")[2])["who"] == mine
    # an ALICE that puts a link to another one's socket in place of her own: it isn't followed
    a, b = (site.web.apps._apps[x] for x in (mine, other))
    a.path.unlink()
    a.path.symlink_to(b.path)
    status, answer = ada.post("/lumiere/api/send", {"text": "hi"})
    assert status == 503 and answer["code"] == "down"
    assert a.token != b.token and (a.path.parent.stat().st_mode & 0o777) == 0o700


# --------------------------------------------------------------------------------------------------------------- streams
@unix
def test_events_come_as_they_happen_and_end_with_either_side(site, ada):
    r = ada.open("GET", "/lumiere/api/events")
    assert r.headers["Content-Type"] == "text/event-stream" and r.headers["Content-Length"] is None
    at = []
    for _n in range(4):
        assert r.readline().startswith(b"data: ") and r.readline() == b"\n"
        at.append(time.monotonic())
    assert at[3] - at[0] > 0.4  # one by one, not together at the end
    left = webapps.home(ada.session.account, site.root) / "left"
    r.close()
    ada.sock.close()
    assert until(left.exists)  # the browser went away, so she is told
    assert until(lambda: site.web.apps._apps[ada.session.account].uses == 0)


@unix
def test_signing_out_ends_the_open_streams_at_once(site, ada):
    phone = Browser(site).sign_in()
    mine, other = ada.open("GET", "/lumiere/api/events"), phone.open("GET", "/lumiere/api/events")
    mine.readline(), other.readline()
    status, rows = ada.post("/lumiere/api/account/action", {"action": "devices"})
    assert status == 200 and [d["kind"] for d in rows["devices"]] == ["web", "web"]
    away = next(d["id"] for d in rows["devices"] if not d["this"])
    began = time.monotonic()
    assert ada.post("/lumiere/api/account/action", {"action": "revoke", "device": away})[0] == 200
    other.read()  # to its end
    assert time.monotonic() - began < 2 and phone.get("/lumiere/api/state")[0] == 401
    assert mine.readline() and ada.get("/lumiere/api/state")[0] == 200  # this one goes on
    r = ada.open("POST", "/lumiere/api/account/action", b'{"action": "sign_out"}')
    assert r.headers["Clear-Site-Data"] == '"storage"' and "Max-Age=0" in r.headers["Set-Cookie"]
    mine.read()
    assert ada.get("/lumiere")[0] == 303


@unix
def test_a_session_that_is_over_ends_its_stream(site, monkeypatch):
    monkeypatch.setattr(w, "LIVE", 0.05)
    b = Browser(site).sign_in(own=False)
    r = b.open("GET", "/lumiere/api/events")
    r.readline()
    site.clock.now += 31 * 60  # half an hour without its person; what the page sends by itself doesn't count
    r.read()
    assert b.get("/lumiere/api/state")[0] == 401


@unix
def test_an_upload_goes_through_in_one_piece_and_a_too_large_one_doesn_t(site, ada):
    from alice.app.server import MAX_BODY

    assert w.MAX_BODY == MAX_BODY
    data = base64.b64encode(os.urandom(6_000_000))
    r = ada.open("POST", "/lumiere/api/upload", data, Content_Type="application/json")
    assert r.status == 200 and json.loads(r.read())["got"] == len(data)
    r = ada.open("POST", "/lumiere/api/upload", b"", Content_Length=str(MAX_BODY + 1))
    assert r.status == 413
    got = ada.open("POST", "/lumiere/api/upload", None, Transfer_Encoding="chunked", Content_Length=None)
    assert got.status == 411


@unix
def test_uploads_in_pieces_and_a_live_call_are_never_too_much(site, ada):
    piece = json.dumps({"id": "x", "data": "A" * 2_000_000}).encode()
    tab = ada.open("GET", "/lumiere/api/events")
    tab.readline()
    for _n in range(20):  # 40 MB as fast as they go, and a call beside them
        got = ada.open("POST", "/lumiere/api/upload", piece, Content_Type="application/json")
        assert got.status == 200
        assert ada.post("/lumiere/api/call/audio", {"pcm": "A" * 8000})[0] == 200
    tab.close()
    pace = w._Pace()
    assert all(pace.take("a", 12_000, now=n / 8) for n in range(8 * 3600))  # an hour's call
    assert all(pace.take("b", 2_100_000, now=n / 10) for n in range(500))  # 1 GB at 170 Mbit/s
    assert sum(pace.take("c", 0, now=1 + n / 1000) for n in range(5000)) < 1300  # a program that asks without end
    assert pace.take("a", 0, now=3600) and pace.take("c", 0, now=20)


# -------------------------------------------------------------------------------------------------------------- previews
@unix
def test_a_site_she_made_runs_without_an_origin_and_is_the_session_s_own(site, ada):
    status, head, _body = ada.get("/lumiere/preview/her-own-preview-key/p1/index.html", Sec_Fetch_Dest="iframe")
    there = head["Location"]
    assert status == 303 and re.fullmatch(r"/lumiere/preview/[\w-]{32}/p1/index.html", there)
    frame = Browser(site)  # inside the frame no cookie is sent
    status, head, _body = frame.get(there, Sec_Fetch_Dest="iframe", Sec_Fetch_Site="cross-site")
    policy = head["Content-Security-Policy"]
    assert status == 200 and "sandbox allow-scripts" in policy and "allow-same-origin" not in policy
    assert f"frame-ancestors {ORIGIN}" in policy and head["Set-Cookie"] is None
    assert frame.get(there.replace("index.html", "a.js"), Sec_Fetch_Dest="script", Sec_Fetch_Site="cross-site")[0] == 200
    # not a page anyone can send around: alone it opens only for the session it belongs to
    assert frame.get(there, Sec_Fetch_Dest="document")[0] == 403
    assert Browser(site).sign_in("bo@example.com").get(there, Sec_Fetch_Dest="document")[0] == 403
    # in a tab of its own it stands under a line of the server's: the address over it is where people sign in
    status, head, body = ada.get(there, Sec_Fetch_Dest="document")
    assert status == 200 and f'<iframe class="made-page" src="{there}"'.encode() in body and b"alert(1)" not in body
    assert "ALICE made this page" in body.decode() or "Bu sayfayı ALICE yaptı" in body.decode()
    assert "sandbox" not in head["Content-Security-Policy"] and f"frame-src {ORIGIN}/lumiere/preview/" in head["Content-Security-Policy"]
    status, _head, body = ada.get("/lumiere/api/file_get?path=a.html&inline=1", Sec_Fetch_Dest="document")
    assert status == 200 and b'src="/lumiere/api/file_get?path=a.html&amp;inline=1"' in body and b"alert(1)" not in body
    assert b"alert(1)" in ada.get("/lumiere/api/file_get?path=a.html&inline=1", Sec_Fetch_Dest="iframe")[2]
    assert b"refresh" in frame.get(there, Sec_Fetch_Dest="document", Sec_Fetch_Site="cross-site")[2]
    assert frame.get("/lumiere/preview/her-own-preview-key/p1/", Sec_Fetch_Dest="iframe")[0] == 403  # her key alone opens nothing
    ada.post("/lumiere/api/account/action", {"action": "sign_out"})
    assert frame.get(there, Sec_Fetch_Dest="iframe", Sec_Fetch_Site="cross-site")[0] in (401, 403)


# ------------------------------------------------------------------------------------------------------ places and lives
@unix
def test_a_full_server_says_so_and_ends_nobody_who_is_there(tmp_path):
    site = Site(tmp_path, running=1)
    try:
        ada, bo = Browser(site).sign_in(), Browser(site).sign_in("bo@example.com")
        tab = ada.open("GET", "/lumiere/api/events")
        tab.readline()
        app, hers = site.web.apps._apps[ada.session.account], proc(site, ada)
        app.last -= 10_000
        status, head, body = bo.get("/lumiere")
        assert status == 503 and b"taken right now" in body and b"atelier.css" in body and "sandbox" not in head["Content-Security-Policy"]
        status, _head, body = bo.get("/lumiere/api/state")
        assert status == 503 and json.loads(body)["code"] == "full"
        assert tab.readline() is not None and hers.poll() is None
        tab.close()
        ada.sock.close()
        assert until(lambda: not app.uses)
        assert bo.get("/lumiere/api/state")[0] == 503  # just closed: that may be a reload
        app.last -= 10_000
        (webapps.home(ada.session.account, tmp_path) / "busy").touch()
        assert bo.get("/lumiere/api/state")[0] == 503 and hers.poll() is None  # work goes on without a tab
        (webapps.home(ada.session.account, tmp_path) / "busy").unlink()
        assert bo.get("/lumiere/api/state")[0] == 200 and hers.poll() is not None
    finally:
        site.close()


@unix
def test_hers_ends_when_nobody_is_there_and_starts_again(site, ada):
    ada.get("/lumiere/api/sessions")
    app, hers = site.web.apps._apps[ada.session.account], proc(site, ada)
    assert until(lambda: not app.uses)  # the answer is here a moment before its request is over there
    site.web.apps.look()
    assert hers.poll() is None
    app.last -= 901
    site.web.apps.look()
    assert hers.poll() is not None and not app.path.exists() and site.web.apps.running() == []
    assert ada.get("/lumiere/api/sessions")[0] == 200


@unix
def test_the_one_whose_person_is_gone_longest_makes_room(tmp_path):
    site = Site(tmp_path, running=3)
    try:
        people = [Browser(site).sign_in(f"{n}@example.com") for n in ("a", "b", "c", "d")]
        for b in people[:3]:
            assert b.get("/lumiere/api/state")[0] == 200
        apps = [site.web.apps._apps[b.session.account] for b in people[:3]]
        assert until(lambda: not any(a.uses for a in apps))
        tab = people[0].open("GET", "/lumiere/api/events")
        tab.readline()
        for app, gone in zip(apps, (9000, 500, 700), strict=True):
            app.last -= gone
        assert people[3].get("/lumiere/api/state")[0] == 200
        assert site.web.apps.running() == sorted(people[i].session.account for i in (0, 1, 3))  # c: a has a tab
        tab.close()
    finally:
        site.close()


@unix
def test_one_that_ended_by_itself_is_started_again_for_the_next_request(site, ada):
    assert ada.get("/lumiere/api/state")[0] == 200
    hers = proc(site, ada)
    ada.get("/lumiere/api/exit")
    hers.wait(10)
    assert ada.post("/lumiere/api/send", {"text": "hi"})[0] == 200 and proc(site, ada).pid != hers.pid


@unix
def test_a_restart_and_the_space_she_takes(site, ada):
    account = ada.session.account
    assert ada.get("/lumiere/api/state")[0] == 200
    hers, home = proc(site, ada), webapps.home(account, site.root)

    def restart(**more):
        return ada.post("/lumiere/api/account/action", {"action": "restart", **more})

    tab = ada.open("GET", "/lumiere/api/events")  # an open page doesn't stand in the way, work does
    tab.readline()
    (home / "busy").touch()
    status, answer = restart()
    assert status == 409 and answer["code"] == "working" and "right now" in answer["error"] and hers.poll() is None
    assert restart(sure="yes")[0] == 409
    (home / "busy").unlink()
    assert restart()[0] == 200 and hers.poll() is not None
    assert ada.get("/lumiere/api/state")[0] == 200 and proc(site, ada).pid != hers.pid
    hers = proc(site, ada)
    (home / "busy").touch()
    assert restart(sure=True)[0] == 200 and hers.poll() is not None
    assert ada.post("/lumiere/api/account/action", {"action": "restart"}, Origin="https://evil.example")[0] == 403
    assert ada.get("/lumiere/api/state")[0] == 200
    hers = proc(site, ada)
    for _n in range(w.RESTARTS):
        last = restart()[0]
    assert last == 429 and hers.poll() is None
    # the plain process of development: its folder's size, looked at now and then
    def space():
        return ada.post("/lumiere/api/account/action", {"action": "about"})[1]["info"]["space"]
    first = space()
    (home / "big").write_bytes(b"x" * 100_000)
    assert space() == first and first["most_bytes"] == 0
    site.web.apps._space.clear()
    assert space()["bytes"] >= first["bytes"] + 100_000

    def nobody(_account):
        raise webapps.Down("no helper")
    site.web.apps._space.clear()
    site.web.apps.runner.space = nobody
    assert space() is None


@unix
def test_one_that_does_not_answer_is_restarted_after_a_yes(site, ada, monkeypatch):
    ada.get("/lumiere/api/state")
    hers = proc(site, ada)
    monkeypatch.setattr(webapps.App, "ask", lambda *_a, **_k: (_ for _ in ()).throw(OSError("silent")))
    status, answer = ada.post("/lumiere/api/account/action", {"action": "restart"})
    assert status == 409 and "doesn't answer" in answer["error"] and hers.poll() is None
    assert ada.post("/lumiere/api/account/action", {"action": "restart", "sure": True})[0] == 200 and hers.poll() is not None


@unix
def test_a_stopped_one_is_started_for_what_she_planned(site, ada):
    account, apps, clock = ada.session.account, site.web.apps, site.clock
    ada.get("/lumiere/api/state")
    due = webapps.home(account, site.root) / "due"

    def left(said, for_=901):
        """Nobody there for a while, and she says when she is needed next."""
        due.write_text(json.dumps(said))
        app = apps._apps[account]
        assert until(lambda: app.ready.is_set() and not app.uses)
        app.last -= for_
        apps.look()
        return apps.running() == []

    assert not left(clock() + 300)  # soon: she waits for it
    assert not left(clock() - 50) and apps.planned.ready() == [account]  # late: at once
    assert left(clock() + 7200)
    clock.now += 7100
    apps.look()
    assert apps.running() == []
    clock.now += 200
    apps.look()
    assert until(lambda: apps.running() == [account])
    assert left(clock() + 1000, 121)  # nobody came: two minutes are enough
    clock.now += 60
    apps.planned.note(account, clock())
    apps.look()
    assert apps.running() == []  # not again so soon after the last one
    clock.now += 900
    apps.most = 1
    apps.look()
    assert apps._apps == {}  # the last places are for people who come
    apps.most = 8
    apps.look()
    assert until(lambda: apps.running() == [account])
    assert ada.get("/lumiere/api/state")[0] == 200 and not apps._apps[account].alone
    for nonsense in ("soon", True, float("nan"), clock() + 1e9, None, [1]):
        assert plans.bounded(nonsense, clock()) is None
    assert left("never") and apps.planned.ready() == []


@unix
def test_she_is_told_her_person_s_name_and_rights(site, ada):
    account = ada.session.account
    assert site.web.given(account) == {"name": "", "limited": False}  # an account's own made-up name is no name
    with site.store._tx() as db:
        db.execute("UPDATE accounts SET name = 'ada' WHERE id = ?", (account,))
    marker = hosts.limited_marker(account, site.root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    ada.get("/lumiere/api/state")
    hers = proc(site, ada)
    tab = ada.open("GET", "/lumiere/api/events")
    tab.readline()
    marker.touch()  # as every new account has it, for its cloud chats: here each has a container of its own
    assert site.web.given(account) == {"name": "ada", "limited": False}
    marker.write_text(hosts.REFUSED)  # the owner: alice server tools off
    assert site.web.given(account) == {"name": "ada", "limited": True}
    site.web.apps.look()
    assert hers.poll() is not None  # at once, whoever is there
    assert ada.get("/lumiere/api/state")[0] == 200 and site.web.apps._apps[account].limited
    marker.write_text("")
    assert not site.web.given(account)["limited"]
    site.web.conf = dataclasses.replace(site.web.conf, new_account_tools=False)  # an owner who wants to be asked first
    assert site.web.given(account)["limited"]


@unix
def test_what_is_left_of_an_account_that_is_gone_is_removed(tmp_path):
    class Boxes(webapps.Process):
        kept, works = {"acc_gone": False}, True

        def start(self, account, given):
            self.kept[account] = True
            return super().start(account, given)

        def remove(self, account):
            if not self.works:
                raise webapps.Down("the helper is away")
            self.stop(account)
            self.kept.pop(account, None)

        def found(self):
            return [{"account": a, "running": r} for a, r in self.kept.items()]

    boxes = Boxes(tmp_path, her)
    site = Site(tmp_path, runner=boxes)
    try:
        ada = Browser(site).sign_in()
        account = ada.session.account
        ada.get("/lumiere/api/state")
        assert set(boxes.kept) == {"acc_gone", account}
        serve.tidy(site.api)
        assert set(boxes.kept) == {account}
        boxes.works = False
        assert not site.api.empty_account(account, "x")  # not begun before everything of hers is gone
        site.api.drop_account(account)
        assert set(boxes.kept) == {account}
        boxes.works = True
        serve.tidy(site.api)
        assert boxes.kept == {}
    finally:
        site.close()


@unix
def test_one_that_doesn_t_start_is_said_and_not_tried_at_once(tmp_path):
    tries = []

    def broken(account, root, path, token, lang):
        tries.append(account)
        return [sys.executable, "-c", "raise SystemExit(3)"], {}

    site = Site(tmp_path, launch=broken)
    try:
        b = Browser(site).sign_in()
        for _n in range(3):
            status, _head, body = b.get("/lumiere/api/state")
            assert status == 503 and json.loads(body)["code"] == "down"
        assert len(tries) == 1 and b.get("/lumiere")[0] == 503
    finally:
        site.close()


@unix
def test_sessions_end_unused_and_after_all(site):
    b = Browser(site).sign_in(own=False)
    for _n in range(17):  # used all the time: eight hours in all
        assert b.get("/lumiere")[0] == 200
        site.clock.now += 29 * 60
    assert b.get("/lumiere")[0] == 303
    b = Browser(site).sign_in(own=False)
    site.clock.now += 29 * 60
    assert b.post("/lumiere/api/focus")[0] == 200  # an open tab says that by itself
    site.clock.now += 2 * 60
    assert b.get("/lumiere/api/state")[0] == 401
    own = Browser(site).sign_in(own=True)
    site.clock.now += 6 * 24 * 3600
    assert own.post("/lumiere/api/send")[0] == 200
    site.clock.now += 8 * 24 * 3600
    site.web.browsers.tidy()
    assert site.store._row("SELECT COUNT(*) FROM browsers")[0] == 0 and own.get("/lumiere")[0] == 303


@unix
def test_the_account_going_away_takes_the_session_and_hers_with_it(site, ada):
    r = ada.open("GET", "/lumiere/api/events")
    r.readline()
    account = ada.session.account
    hers = proc(site, ada)
    site.api.drop_account(account)
    r.read()
    assert hers.poll() is not None and ada.get("/lumiere/api/state")[0] == 401
    # closed by another process (alice server remove): the marker alone is enough
    b = Browser(site).sign_in()
    assert b.get("/lumiere/api/state")[0] == 200
    account = b.session.account
    hers = proc(site, b)
    cloud.mark_removed(account, site.root)
    assert b.get("/lumiere/api/state")[0] == 401
    site.web.apps.look()
    assert hers.poll() is not None


@unix
def test_devices_see_the_browsers_and_can_end_them(site, tmp_path):
    pc = signed_up(site, tmp_path)
    b = Browser(site).sign_in()
    assert b.session.account == pc.account
    kinds = {d["kind"] for d in b.post("/lumiere/api/account/action", {"action": "devices"})[1]["devices"]}
    assert "web" in kinds and len(kinds) == 2
    listed = pc._request("GET", "/v1/devices")
    assert [x["kind"] for x in listed["browsers"]] == ["web"] and all(d["kind"] != "web" for d in listed["devices"])
    assert b.post("/lumiere/api/account/action", {"action": "approve", "device": "x"})[1]["code"] == "needs_app"
    pc._request("POST", "/v1/browsers/end", {"browser": listed["browsers"][0]["id"]})
    assert b.get("/lumiere")[0] == 303


@unix
def test_an_account_used_only_in_a_browser_isn_t_unused(site, ada):
    account = ada.session.account
    ada.get("/lumiere/api/state")
    site.clock.now += 40 * 24 * 3600
    serve.tidy(site.api)
    assert site.store.account_count() == 1 and account in site.store.unused_accounts()  # her folder is what keeps it


@unix
def test_using_a_browser_puts_off_starting_over(site, tmp_path):
    from alice.account.store import RESET_WAIT

    pc = signed_up(site, tmp_path)
    b = Browser(site).sign_in()
    asker = device(site.server, tmp_path, "thief", "pc")
    with site.store._tx() as db:
        site.store._insert_device(db, pc.account, asker.keys.public, "thief", "pc", "pending", None, site.clock())
    at = site.store.ask_reset(pc.account, asker.keys.device_id)
    site.clock.now += 5 * 24 * 3600
    assert b.get("/lumiere")[0] == 200
    assert site.store.reset_asked(pc.account)[1] >= at + 5 * 24 * 3600 - 60 and at == site.clock.now - 5 * 24 * 3600 + RESET_WAIT


@unix
def test_a_signed_in_browser_stops_a_request_to_start_over(site, tmp_path):
    pc = signed_up(site, tmp_path)
    b = Browser(site).sign_in()
    asker = device(site.server, tmp_path, "new", "pc")
    with site.store._tx() as db:
        site.store._insert_device(db, pc.account, asker.keys.public, "new", "pc", "pending", None, site.clock())
    site.store.ask_reset(pc.account, asker.keys.device_id)
    stop = {"action": "reset_stop"}
    assert b.post("/lumiere/api/account/action", stop, X_Alice_Token="wrong")[0] == 403
    assert site.store.reset_asked(pc.account)
    assert b.post("/lumiere/api/account/action", stop)[0] == 200
    assert site.store.reset_asked(pc.account) is None
    assert b.post("/lumiere/api/account/action", stop)[0] == 400


# -------------------------------------------------------------------------------------------------------------- the real
@unix
def test_the_real_app_answers_on_its_socket_and_on_no_port(tmp_path):
    import psutil

    site = Site(tmp_path, launch=webapps.process_command)
    try:
        b = Browser(site).sign_in()
        status, _head, body = b.get("/lumiere/api/state")
        assert status == 200 and json.loads(body)["place"] == "web", (webapps.home(b.session.account, tmp_path), site.logs)
        assert json.loads(b.get("/lumiere/api/hello")[2])["place"] == "web"
        app = site.web.apps._apps[b.session.account]
        assert [c for c in psutil.Process(proc(site, b).pid).net_connections("inet") if c.status == "LISTEN"] == []
        with webapps.connect(app.path) as sock:  # whoever reaches the socket still needs the key
            webapps.send_head(sock, "wrong", "GET", "/api/state", {})
            assert webapps.read_head(sock)[0] == 403
        assert hosts.WEB not in subprocess.run([sys.executable, "-c", "from alice import hosts; print(hosts.place())"],
                                               capture_output=True, text=True).stdout
    finally:
        site.close()


@unix
def test_the_computer_s_marked_keys_work_in_the_real_app_and_nowhere_else(tmp_path):
    from alice.sync import items, server
    from alice.sync import logins as lg

    site = Site(tmp_path, launch=webapps.process_command)
    secret, there = "secret-key-of-ada-1234", tmp_path / "ada-s-computer"

    def marks(on):
        """She sets the mark on her computer; it, the server and her ALICE take their turns."""
        lg.set_env(there / "sync", "GEMINI_API_KEY", on)
        lg.LoginSync(there / "auths", there / "sync", "pc:aaaaaaaaaaaa", env=lambda: {"GEMINI_API_KEY": secret, "GROQ_API_KEY": "unmarked-key-5678"}
                     ).run({v: items.ClientIO(pc, v) for v in lg.VAULTS}, scope=pc.account)
        server.run_account(site.store, tmp_path, site.server.keys, pc.account)
        site.web.apps.look()

    def key():
        rows = json.loads(ada.get("/lumiere/api/keys")[2])
        row = next(r for r in rows["keys"] if r["key"] == "GEMINI_API_KEY")
        return row["source"], row["preview"], rows["pc_hint"]

    try:
        bob = Browser(site).sign_in("bob@example.com")
        assert "sign in" in json.loads(bob.get("/lumiere/api/keys")[2])["pc_hint"]  # no computer in his account
        pc = signed_up(site, tmp_path)
        ada = Browser(site).sign_in()
        account = ada.session.account
        assert key()[0] == "" and "turn them on" in key()[2]
        (hosts.account_home(account, tmp_path) / ".env").write_text("GROQ_API_KEY=the-owner-s\n")
        marks(True)
        assert key() == ("pc", "••••1234", "")
        page = ada.get("/lumiere/api/keys")[2].decode()
        assert not any(k in page + "".join(site.logs) for k in (secret, "the-owner-s", "unmarked-key-5678")) and "5678" not in page
        assert json.loads(ada.get("/lumiere/api/features")[2])["has_model"]
        assert not any(secret.encode() in p.read_bytes() for p in webapps.home(account, tmp_path).rglob("*") if p.is_file() and not p.is_symlink())
        assert next(r for r in json.loads(bob.get("/lumiere/api/keys")[2])["keys"] if r["key"] == "GEMINI_API_KEY")["source"] == ""
        assert ada.post("/lumiere/api/web/keys", {"state": "on", "keys": {"GEMINI_API_KEY": "x"}})[0] == 403  # only this server says it
        assert site.web.apps.restart(account, sure=True) is None and key()[0] == "pc"  # with her first answer
        marks(False)
        assert key()[0] == "" and "turn them on" in key()[2]
    finally:
        site.close()


@unix
def test_an_invitation_opens_an_account_in_the_browser_without_a_mail_address(tmp_path):
    """What the owner of a server without mail or Google hands out (alice server invite)."""
    made = Site(tmp_path)
    try:
        code = made.store.make_invite()
        b, key = Browser(made), Authenticator()
        found = b.begin()[0]
        b.page(found, "open")
        assert b.page(found, "invite", 400, code="AAAA-BBBB")["code"] == "invite"
        assert b.page(found, "invite", code=code) == {"next": "new"}
        assert len(b.touch(found, key, new=True)["codes"]) == 10
        r = b.open("GET", b.page(found, "codes")["back"])
        assert (r.status, r.headers["Location"]) == (303, "/lumiere") and b.get("/lumiere")[0] == 200
    finally:
        made.close()
