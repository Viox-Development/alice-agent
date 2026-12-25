"""Signing in through the server's page (alice/account/link.py): the app begins a link, a browser proves who the user
is, the app finishes. Google and the mail server are stand-ins; nothing leaves this machine."""

from __future__ import annotations

import json
import re
import time
import urllib.parse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from alice.account import api as ap
from alice.account import client as cl
from alice.account import crypto, google, link, mailer, passkeys, settings
from alice.account import passwords as pw
from alice.account import store as st
from tests.test_account_client import PASSWORD, SECRET, Clock, device, fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_passkeys import Authenticator

HOST = "alice.example"
CLIENT_ID = "1-a.apps.googleusercontent.com"
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Post:
    """Stands in for smtplib's connection; keeps the mails."""

    def __init__(self):
        self.sent = []

    def __call__(self):
        return self

    def send_message(self, message, from_addr="", to_addrs=()):
        self.sent.append((to_addrs[0], message))

    def quit(self):
        pass

    def wait(self, mail):
        """Until the mail thread has nothing left to do."""
        mail._queue.join()

    def code(self, address):
        """The code in the newest mail to the address. A mail without a code (the news that Google was added) can be
        the newest for a moment: the code mail queued after it is still on its way from the mail thread."""
        for _ in range(200):
            if self.sent and self.sent[-1][0] == address:
                found = re.search(r"\n    (\d{6})\n", self.sent[-1][1].get_content())
                if found:
                    return found.group(1)
            time.sleep(0.01)
        raise AssertionError("no mail with a code came")


class Google:
    """Stands in for Google's token endpoint: signs an ID token for whoever is `person`."""

    def __init__(self, clock):
        self.clock, self.person, self.change = clock, {"sub": "g-1", "email": "ada@gmail.com", "email_verified": True}, {}
        self.asked = []

    def visit(self, url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.nonce = q["nonce"]
        assert q["code_challenge_method"] == "S256" and q["redirect_uri"] == f"https://{HOST}/account/google"
        assert q["scope"] == "openid email"
        return urllib.parse.urlencode({"state": q["state"], "code": "4/abc"})

    def post(self, url, fields):
        self.asked.append(fields)
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "iat": now, "exp": now + 3600,
                  "nonce": self.nonce, **self.person, **self.change}
        return {"id_token": jwt.encode(claims, RSA_KEY, "RS256", headers={"kid": "1"})}


class Server:
    def __init__(self, tmp_path, **conf):
        self.clock = Clock()
        self.store = st.AccountStore(tmp_path / "accounts.sqlite3", SECRET, clock=self.clock)
        self.keys = crypto.DeviceKeys.generate()
        self.post, self.google = Post(), Google(self.clock)
        self.removed = []
        mail = settings.Mail("smtp.example", 465, "u", "p", "alice@alice.example", conf.pop("per_day", 90))
        goog = settings.Google(CLIENT_ID, "secret")
        self.settings = settings.Settings(max_accounts=conf.pop("max_accounts", 0), mail=mail, google=goog, **conf)
        self.api = ap.AccountAPI(self.store, self.keys.public, clock=self.clock, settings=self.settings,
                                 on_remove=self.removed.append)
        self.api.passkeys = passkeys.Passkeys(self.api, HOST)
        self.api.links = link.Links(
            self.api, self.settings, HOST, mail=mailer.Mailer(mail, smtp=self.post),
            google_in=google.GoogleSignIn(goog, f"https://{HOST}/account/google", self.google.post,
                                          key=lambda _t: RSA_KEY.public_key()))
        self.address = "1.2.3.4"

    def no_mails(self):
        """Empties the mailboxes once the mail thread is done: a code still on its way would land after this and be
        read as the newer one."""
        self.post.wait(self.api.links.mail)
        self.post.sent.clear()

    def transport(self, method, path, headers, body):
        r = self.api.handle(method, path, headers, body, self.address)
        return r.status, json.loads(json.dumps(r.body))


class Page:
    """A browser on the sign-in page."""

    def __init__(self, server, begun, address="1.2.3.4"):
        self.server, self.link, self.cookie, self.address = server, begun["link"], "", address

    def headers(self):
        return {"Origin": f"https://{HOST}", "Host": HOST, "Cookie": self.cookie}

    def call(self, action, status=200, headers=None, **data):
        body = json.dumps({"link": self.link, **data}).encode()
        r = self.server.api.handle("POST", "/v1/link/" + action, headers or self.headers(), body, self.address)
        for name, value in r.headers:
            if name == "Set-Cookie":
                assert "HttpOnly" in value and "Secure" in value and value.startswith("__Host-") and "Domain" not in value
                self.cookie = value.split(";")[0]
        assert r.status == status, r.body
        return r.body

    def google(self):
        url = self.call("google")["url"]
        return self.server.api.links.google_back(self.server.google.visit(url), {k.lower(): v for k, v in
                                                                                 self.headers().items()}, self.address)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


def test_the_post_waits_past_a_newer_mail_without_a_code(monkeypatch):
    """The news that Google was added goes out before the code asked for after it, from the mail thread: for a moment
    it is the newest mail (#1785)."""
    made = mailer.Mailer(settings.Mail("smtp.example", 465, "u", "p", "alice@alice.example", 90))
    post = Post()
    post.send_message(made.message("ada@example.com", "", "en"), to_addrs=["ada@example.com"])
    waits = []

    def sleep(seconds):  # the mail thread hands the code mail over while the test waits
        waits.append(seconds)
        if len(waits) == 3:
            post.send_message(made.message("ada@example.com", "123456", "en"), to_addrs=["ada@example.com"])

    monkeypatch.setattr(time, "sleep", sleep)
    assert post.code("ada@example.com") == "123456" and len(waits) == 3


def by_mail(server, app, address="ada@example.com", mode="signin"):
    """Sign in with a mailed code; what finish_link says."""
    begun = app.begin_link(back=5123, mode=mode)
    page = Page(server, begun)
    page.call("open")
    page.call("email", email=address)
    out = page.call("email/code", code=server.post.code(address))
    if out["next"] == "create":
        out = page.call("create")
    server.no_mails()
    return app.finish_link(begun["link"], out["code"])


def test_a_mailed_code_makes_the_account_and_the_app_makes_the_vaults(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    begun = app.begin_link(back=5123)
    assert begun["url"] == f"https://{HOST}/account/signin#{begun['link']}"
    assert (begun["google"], begun["email"], begun["passkey"], begun["signup"]) == (True, True, True, "open")
    assert app.link_state(begun["link"]) == "waiting"
    page = Page(server, begun)
    seen = page.call("open")
    assert seen["mode"] == "signin" and seen["logo"] == "" and "device" not in seen
    assert app.link_state(begun["link"]) == "opened"
    assert page.call("email", email=" Ada@Example.com ", lang="tr") == {"next": "code", "address": "ada@example.com"}
    code = server.post.code("ada@example.com")
    mail = server.post.sent[-1][1]
    assert "ALICE Lumière" in mail["Subject"] and "pc" not in mail.get_content()
    assert page.call("email/code", code=code) == {"next": "create", "address": "ada@example.com"}
    assert server.store.account_count() == 0  # nothing is made by the page
    done = page.call("create")
    back = urllib.parse.urlsplit(done["back"])
    assert (back.scheme, back.netloc, back.path) == ("http", "127.0.0.1:5123", "/account/linked")
    assert page.call("picked") == {"picked": False, "failed": ""} and "again" not in done
    assert page.call("open")["again"]  # loaded once more: the way back didn't work
    done = page.call("open")
    assert app.finish_link(begun["link"], done["code"]) == {"state": "approved", "new": True}
    assert page.call("picked") == {"picked": True, "failed": ""} and page.call("open")["next"] == "picked"
    page.call("email", 410, email="ada@example.com")
    recovery = app.set_up()
    assert recovery and app.set_up() == ""  # made once
    app.put("devices", "k", b"v")
    assert app.get("devices", "k") == b"v"
    raw = (tmp_path / "accounts.sqlite3").read_bytes() + (tmp_path / "accounts.sqlite3-wal").read_bytes()
    assert b"ada@example.com" not in raw.lower()  # the address isn't kept, only its keyed hash and a hint
    with pytest.raises(cl.AccountClientError):
        app.finish_link(begun["link"], done["code"])  # once


def test_the_same_mail_signs_a_second_device_in_but_it_waits_for_approval(server, tmp_path):
    first = device(server, tmp_path, "pc", "pc")
    by_mail(server, first)
    first.set_up()
    phone = device(server, tmp_path, "phone")
    assert by_mail(server, phone) == {"state": "pending", "new": False}
    with pytest.raises(cl.AccountClientError):
        phone.get("devices", "k")
    shown = phone.approval_text()
    first.approve(phone.keys.device_id, shown["code"], shown["fingerprint"])
    assert phone.refresh_state() == "approved"
    first.put("cloud", "k", b"v")
    assert phone.get("cloud", "k") == b"v"


def test_the_answer_never_says_whether_an_address_has_an_account(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    by_mail(server, app)
    other = device(server, tmp_path, "other")
    page = Page(server, other.begin_link())
    page.call("open")
    known = page.call("email", email="ada@example.com")
    unknown = page.call("email", email="abc@example.com")
    assert known == {**unknown, "address": "ada@example.com"}


def test_a_code_dies_after_five_tries_ten_minutes_or_one_use(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    page = Page(server, app.begin_link())
    page.call("open")
    page.call("email", email="ada@example.com")
    code = server.post.code("ada@example.com")
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    for _ in range(link.CODE_TRIES - 1):
        assert page.call("email/code", 400, code=wrong)["code"] == "code"
    server.no_mails()
    page.call("email/again")  # a new code brings no new tries
    code = server.post.code("ada@example.com")
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    assert page.call("email/code", 410, code=wrong)["code"] == "tries"
    assert page.call("email/code", 410, code=code)["code"] == "gone"
    server.no_mails()
    page = Page(server, app.begin_link())
    page.call("open")
    page.call("email", email="ada@example.com")
    code = server.post.code("ada@example.com")
    server.clock.now += link.CODE_TTL
    assert page.call("email/code", 410, code=code)["code"] == "gone"  # the whole page ran out with it


def test_mails_are_limited_per_mailbox_per_asker_and_per_day(server, tmp_path):
    def ask(address, status=200, asker="1.2.3.4"):
        server.clock.now += 1
        page = Page(server, device(server, tmp_path, "d").begin_link(), asker)
        page.call("open")
        return page.call("email", status, email=address)

    for _ in range(link.MAIL_SOON):
        ask("ada@example.com")
    assert ask("Ada+again@example.com", 429)["code"] == "limit"  # the same mailbox under another name
    ask("ada@example.com", asker="5.5.5.5")  # someone who asks for codes can't use up the owner's
    ask("eve@example.com", asker="5.5.5.5")
    for n in range(link.MAIL_FROM_ADDRESS):
        ask(f"m{n}@example.com", asker="7.7.7.7")
    ask("last@example.com", 429, "7.7.7.7")


def test_the_server_sends_no_more_than_its_mails_a_day(tmp_path):
    server = Server(tmp_path, per_day=4)
    owner = device(server, tmp_path, "owner")
    by_mail(server, owner)  # 1 of the 2 that are for everyone
    page = Page(server, device(server, tmp_path, "d").begin_link(), "9.9.9.9")
    page.call("open")
    assert "note" not in page.call("email", email="a@example.com")
    server.post.code("a@example.com")
    server.no_mails()
    # The rest is kept for people who have an account, and the answer doesn't say who that is.
    stranger, known = (page.call("email", email=x) for x in ("b@example.com", "ada@example.com"))
    assert stranger == {"next": "code", "address": "b@example.com", "note": link.MAIL_FEW}
    assert known == {"next": "code", "address": "ada@example.com", "note": link.MAIL_FEW}
    server.post.code("ada@example.com")
    assert [to for to, _ in server.post.sent] == ["ada@example.com"]
    # Also when nothing is left at all, the answers are the same: how much is left says who has an account.
    for n, address in enumerate(["ada@example.com"] * 2 + ["b@example.com"] * 2):
        page.address = f"9.9.8.{n}"
        assert page.call("email", email=address) == {"next": "code", "address": address, "note": link.MAIL_FEW}
    server.post.wait(server.api.links.mail)
    assert [to for to, _ in server.post.sent] == ["ada@example.com"] * 2
    # The account's own computer still gets its code, however many mails strangers asked for.
    server.no_mails()
    assert by_mail(server, owner, mode="confirm") == {"state": "approved", "new": False}
    server.store.close()


@pytest.mark.parametrize("text", ["", "ada", "ada@", "@example.com", "a b@example.com", "ada@example.com\nBcc: x@y.z",
                                  "ada@exa_mple.com", ".ada@example.com", "a..b@example.com", "ada@localhost", "x" * 250 + "@a.co", 5])
def test_only_an_address_is_mailed(server, tmp_path, text):
    page = Page(server, device(server, tmp_path, "d").begin_link())
    page.call("open")
    page.call("email", 400, email=text)
    assert not server.post.sent


def test_the_page_belongs_to_the_first_browser_and_to_this_origin(server, tmp_path):
    begun = device(server, tmp_path, "d").begin_link()
    mine, theirs = Page(server, begun), Page(server, begun)
    mine.call("open")
    assert theirs.call("open", 403)["code"] == "elsewhere"
    assert theirs.call("email", 403, email="a@example.com")["code"] == "elsewhere"
    mine.call("open")  # a reload is fine
    for bad in ({"Origin": "https://evil.example"}, {}, {"Origin": f"https://{HOST}", "Sec-Fetch-Site": "cross-site"}):
        mine.call("email", 403, headers={"Host": HOST, "Cookie": mine.cookie, **bad}, email="a@example.com")


def test_a_stolen_link_gives_its_sender_nothing(server, tmp_path):
    """Eve begins a link and gets Ada to sign in on it. The way back goes to Ada's own machine; Eve has no code."""
    ada = device(server, tmp_path, "ada", "pc")
    by_mail(server, ada)
    ada.set_up()
    eve = device(server, tmp_path, "eve", "pc")
    begun = eve.begin_link(back=5123)
    page = Page(server, begun)
    page.call("open")
    page.call("email", email="ada@example.com")
    done = page.call("email/code", code=server.post.code("ada@example.com"))
    assert done["next"] == "done"
    for n in range(link.FINISH_TRIES):
        with pytest.raises(cl.AccountClientError):
            eve.finish_link(begun["link"], f"AAAA-AAA{'BCDEFG'[n]}")
    with pytest.raises(cl.AccountClientError):
        eve.finish_link(begun["link"], done["code"])  # and the guesses ended it, for the right code too
    assert [d["name"] for d in ada.devices()] == ["ada"]


def test_only_the_device_that_began_a_link_finishes_it(server, tmp_path):
    app, other = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "other", "pc")
    begun = app.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.call("email", email="ada@example.com")
    page.call("email/code", code=server.post.code("ada@example.com"))
    done = page.call("create")
    with pytest.raises(cl.AccountClientError):
        other.finish_link(begun["link"], done["code"])
    with pytest.raises(cl.AccountClientError):
        other.link_state(begun["link"])
    assert app.finish_link(begun["link"], done["code"])["new"]


def test_google_makes_an_account_and_signs_in_to_it(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    begun = app.begin_link(back="app")
    page = Page(server, begun)
    page.call("open")
    assert page.google() == f"/account/signin#{begun['link']}"
    seen = page.call("open")
    assert seen["next"] == "create" and seen["address"] == "ada@gmail.com"
    done = page.call("create")
    assert done["back"].startswith("alice://linked?")
    assert app.finish_link(begun["link"], done["code"])["new"]
    app.set_up()
    sent = server.google.asked[-1]
    assert sent["client_secret"] == "secret" and len(sent["code_verifier"]) >= 43
    ways = app.account_info()["ways"]
    assert {w["kind"] for w in ways["identities"]} == {"google", "email"}  # Gmail is Google's: the address is proven too
    again = device(server, tmp_path, "phone")
    begun = again.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.google()
    assert again.finish_link(begun["link"], page.call("open")["code"]) == {"state": "pending", "new": False}
    third = device(server, tmp_path, "third")  # and Gmail reads past dots, so this is the same mailbox and account
    assert by_mail(server, third, "a.da@googlemail.com") == {"state": "pending", "new": False}


def test_a_google_account_with_a_known_address_must_prove_the_mailbox_first(server, tmp_path):
    ada = device(server, tmp_path, "ada", "pc")
    by_mail(server, ada, "ada@work.example")
    ada.set_up()
    server.google.person = {"sub": "g-9", "email": "ada@work.example", "email_verified": True}
    eve = device(server, tmp_path, "eve", "pc")
    begun = eve.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.google()
    assert page.call("open")["next"] == "code"  # Google's word alone opens nothing
    assert server.store.identity_account(st.Identity("google", server.store.subject("google", "g-9"), "")) is None
    done = page.call("email/code", code=server.post.code("ada@work.example"))
    assert eve.finish_link(begun["link"], done["code"]) == {"state": "pending", "new": False}
    assert server.store.identity_account(st.Identity("google", server.store.subject("google", "g-9"), "")) == ada.account
    for _ in range(200):
        if len(server.post.sent) == 3:
            break
        time.sleep(0.01)
    to, news = server.post.sent[-1]  # its owner hears of it
    assert to == "ada@work.example" and "Google" in news["Subject"] and not re.search(r"\d{6}", news.get_content())
    assert "google-added" in {s.method for s in server.store.sign_ins(ada.account)}
    late = Page(server, device(server, tmp_path, "late").begin_link())
    late.call("open")
    late.google()  # known by now: no second code
    assert late.call("open")["next"] == "done"


def test_google_alone_opens_no_account_for_a_mailbox_it_does_not_run(server, tmp_path):
    server.google.person = {"sub": "g-9", "email": "ada@work.example", "email_verified": True}
    app = device(server, tmp_path, "pc", "pc")
    begun = app.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.google()
    assert page.call("open")["next"] == "code" and server.store.account_count() == 0
    server.no_mails()
    page.call("email/again")
    out = page.call("email/code", code=server.post.code("ada@work.example"))
    assert out == {"next": "create", "address": "ada@work.example"}
    assert app.finish_link(begun["link"], page.call("create")["code"])["new"]
    assert sorted(w["kind"] for w in app.account_info()["ways"]["identities"]) == ["email", "google"]
    server.google.person = {"sub": "g-10", "email": "x@work.example", "email_verified": False}
    page = Page(server, device(server, tmp_path, "d").begin_link())
    page.call("open")
    page.google()
    assert "no address" in page.call("open")["error"]


def test_one_mailbox_never_gets_a_second_account_through_another_ones_settings(server, tmp_path):
    ada, eve = device(server, tmp_path, "ada", "pc"), device(server, tmp_path, "eve", "pc")
    by_mail(server, ada, "ada@gmail.com")
    by_mail(server, eve, "eve@example.com")
    page = Page(server, eve.begin_link(mode="add"))
    page.call("open")
    page.google()  # signed in to Google as ada@gmail.com
    seen = page.call("open")
    assert "another ALICE account" in seen["error"] and "next" not in seen


def google_joins(server, app, address):
    """Google says it knows someone with this address, and whoever reads that mailbox typed the code: the way back."""
    server.google.person = {"sub": "g-9", "email": address, "email_verified": True}
    begun = app.begin_link()
    page = Page(server, begun, "6.6.6.6")
    page.call("open")
    page.google()
    server.post.wait(server.api.links.mail)
    return begun, page, page.call("email/code", code=server.post.code(address))


def test_the_mailbox_is_told_that_google_was_added_whatever_happens_on_the_page_after(tmp_path):
    server = Server(tmp_path, per_day=5)
    by_mail(server, device(server, tmp_path, "ada", "pc"), "ada@work.example")
    eve = device(server, tmp_path, "eve", "pc")
    begun, page, done = google_joins(server, eve, "ada@work.example")
    page.call("email", 400, email="eve@evil.example")  # the page is done: nobody else can be told instead
    page.call("google", 400)
    while server.store.attempt("mail-all", "", 5, link.DAY):
        pass  # and a used-up day doesn't silence it
    server.no_mails()
    assert eve.finish_link(begun["link"], done["code"]) == {"state": "pending", "new": False}
    server.post.wait(server.api.links.mail)
    assert [(to, m["Subject"]) for to, m in server.post.sent] == [
        ("ada@work.example", "Google was added to your ALICE Lumière account")]
    server.store.close()


def test_a_proof_ends_with_the_way_it_was_given_with(server, tmp_path):
    """What its owner removes, or changes, opens nothing any more, also not for someone who proved it just before."""
    ada, eve = device(server, tmp_path, "ada", "pc"), device(server, tmp_path, "eve", "pc")
    by_mail(server, ada, "ada@old.example")
    ada.set_up()
    page = Page(server, begun := ada.begin_link(mode="add"))
    page.call("open")
    page.call("email", email="ada@new.example")
    ada.finish_link(begun["link"], page.call("email/code", code=server.post.code("ada@new.example"))["code"])

    begun = eve.begin_link()
    page = Page(server, begun, "6.6.6.6")
    page.call("open")
    page.call("email", email="ada@old.example")
    done = page.call("email/code", code=server.post.code("ada@old.example"))
    old = next(w for w in ada.account_info()["ways"]["identities"] if w["hint"].endswith("old.example"))
    ada.remove_way("email", old["id"])
    with pytest.raises(cl.AccountClientError, match="removed or changed"):
        eve.finish_link(begun["link"], done["code"])
    assert "removed or changed" in page.call("picked")["failed"] and page.call("open")["next"] == "failed"
    page.call("email", 410, email="ada@old.example")
    assert [w["hint"] for w in ada.account_info()["ways"]["identities"]] == ["a•••@new.example"]

    begun, page, done = google_joins(server, eve, "ada@new.example")
    server.clock.now += 1
    ada.delete_account()
    with pytest.raises(cl.AccountClientError, match="removed or changed"):
        eve.finish_link(begun["link"], done["code"])
    assert server.store.account_count() == 0


def test_a_password_changed_meanwhile_ends_the_proof_the_old_one_gave(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    by_mail(server, app)
    account, keys = app.account, app.keys.device_id
    secret = pw.new_totp_secret()

    def step():
        server.clock.now += 30
        return pw.totp_at(secret, int(server.clock.now // 30))

    server.store.set_password(account, keys, "x", "ada", server.store.new_password("ada", PASSWORD, secret, step()))
    eve = device(server, tmp_path, "eve", "pc")
    begun = eve.begin_link()
    page = Page(server, begun)
    page.call("open")
    done = page.call("password", name="ada", password=PASSWORD, totp_code=step())
    server.store.set_password(account, keys, "x", "ada",
                              server.store.new_password("ada", "another long password 9", secret, step()))
    with pytest.raises(cl.AccountClientError, match="removed or changed"):
        eve.finish_link(begun["link"], done["code"])


def test_sign_ins_prepared_together_cannot_pass_the_limits_on_new_accounts(tmp_path):
    server = Server(tmp_path, signups_per_day=3)
    ready = []
    for n in range(5):
        app = device(server, tmp_path, f"d{n}")
        begun = app.begin_link()
        page = Page(server, begun, f"8.8.8.{n}")
        page.call("open")
        page.call("email", email=f"a{n}@example.com")
        page.call("email/code", code=server.post.code(f"a{n}@example.com"))
        ready.append((app, begun["link"], page.call("create")["code"]))
    refused = 0
    for app, begun, code in ready:
        try:
            app.finish_link(begun, code)
        except cl.AccountClientError as e:
            assert e.code == "limit"
            refused += 1
    assert (server.store.account_count(), refused) == (3, 2)
    server.store.close()


def test_an_address_opens_an_account_without_spending_the_owners_invitation(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    begun = app.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.call("invite", code=server.store.make_invite())
    page.call("email", email="ada@example.com")
    assert page.call("email/code", code=server.post.code("ada@example.com"))["next"] == "create"  # asked, as always
    assert app.finish_link(begun["link"], page.call("create")["code"])["new"] and server.store.has_invites()


def test_an_invited_address_gets_in_where_new_accounts_are_closed_and_spends_it(tmp_path):
    server = Server(tmp_path, signup=False)
    app = device(server, tmp_path, "pc", "pc")
    begun = app.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.call("invite", code=server.store.make_invite())
    page.call("email", email="ada@example.com")
    page.call("email/code", code=server.post.code("ada@example.com"))
    assert app.finish_link(begun["link"], page.call("create")["code"])["new"] and not server.store.has_invites()
    server.store.close()


def test_a_page_that_keeps_sending_made_up_passkeys_ends_and_leaves_nothing_behind(server, tmp_path):
    page = Page(server, device(server, tmp_path, "d").begin_link())
    page.call("open")
    for _ in range(link.PAGE_TRIES):
        page.call("passkey/finish", 401, credential={})
    page.call("passkey/finish", 410, credential={})
    assert not server.store._row("SELECT COUNT(*) FROM signins")[0]


def test_failed_codes_of_one_account_are_written_down_only_so_often_a_day(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    by_mail(server, app)
    for _ in range(st.FAILED_KEPT + 5):
        server.store._failed(app.account, "x", "6.6.6.6", server.clock.now, "email")
    assert sum(not s.ok for s in server.store.sign_ins(app.account, 500)) == st.FAILED_KEPT
    server.clock.now += link.DAY + 1
    server.store._failed(app.account, "x", "6.6.6.6", server.clock.now, "email")
    assert sum(not s.ok for s in server.store.sign_ins(app.account, 500)) == st.FAILED_KEPT + 1


def test_pages_nobody_opened_make_room_when_every_place_is_taken(server, tmp_path, monkeypatch):
    monkeypatch.setattr(link, "MAX_LINKS", 3)
    apps = [device(server, tmp_path, f"d{n}") for n in range(5)]
    used = Page(server, apps[0].begin_link())
    used.call("open")
    idle = Page(server, apps[1].begin_link())
    pages = [Page(server, a.begin_link()) for a in apps[2:4]]
    idle.call("open", 410)
    for page in pages:
        page.call("open")
    with pytest.raises(cl.AccountClientError, match="busy"):
        apps[4].begin_link()
    used.call("email", email="ada@example.com")


def test_an_account_whose_folder_cannot_be_made_is_not_half_made(server, tmp_path):
    def broken(account):
        raise OSError("disk")

    server.api._on_signup = broken
    app = device(server, tmp_path, "pc", "pc")
    with pytest.raises(cl.AccountClientError):
        by_mail(server, app)
    assert server.store.account_count() == 0
    server.api._on_signup = None
    assert by_mail(server, app)["new"]


@pytest.mark.parametrize("address,same", [("a.d.a+x@googlemail.com", "ada@gmail.com"), ("+x@gmail.com", "+x@gmail.com"),
                                          ("a.d.a+x@example.com", "a.d.a+x@example.com")])
def test_one_gmail_mailbox_is_one_address(address, same):
    assert mailer.same(address) == same


@pytest.mark.parametrize("change", [{"aud": "2-b.apps.googleusercontent.com"}, {"iss": "https://evil.example"}, {"exp": 1},
                                    {"nonce": "other"}, {"sub": ""}])
def test_a_google_answer_that_does_not_check_out_is_refused(server, tmp_path, change):
    server.google.change = change
    page = Page(server, device(server, tmp_path, "d").begin_link())
    page.call("open")
    page.google()
    seen = page.call("open")
    assert "Google" in seen["error"] and "next" not in seen
    assert "error" in page.call("open") and not page.call("open")["error"]  # said once


def test_googles_way_back_needs_the_browser_that_left_and_its_state(server, tmp_path):
    begun = device(server, tmp_path, "d").begin_link()
    page = Page(server, begun)
    page.call("open")
    query = server.google.visit(page.call("google")["url"])
    links = server.api.links
    assert links.google_back(query, {"cookie": "__Host-alice-link=other"}, "1.1.1.1") == "/account/signin"
    assert not server.google.asked
    here = {"cookie": page.cookie}
    wrong = query.replace("state=", "state=x")
    links.google_back(wrong, here, "1.1.1.1")
    assert not server.google.asked and page.call("open")["error"]
    links.google_back(query, here, "1.1.1.1")  # and the state was good for one trip only
    assert not server.google.asked


def test_a_passkey_and_a_password_open_an_account_only_with_the_owners_invitation(server, tmp_path):
    app, auth = device(server, tmp_path, "pc", "pc"), Authenticator()
    begun = app.begin_link()
    page = Page(server, begun)
    assert page.call("open")["invites"] is False
    page.call("passkey/new", 400, name="Ada")
    page.call("totp", 400, name="ada")
    page.call("password/new", 400, name="ada", password=PASSWORD, totp_code="000000")
    assert page.call("invite", 400, code="AAAA-BBBB-CCCC")["code"] == "invite"
    ticket = server.store.make_invite()
    assert page.call("open")["invites"] is True
    assert page.call("invite", code=ticket.lower()) == {"next": "new"} and page.call("open")["next"] == "new"
    options = page.call("passkey/new", name="Ada")["publicKey"]
    assert options["user"]["name"] == "Ada" and options["rp"]["name"] == "ALICE Lumière"
    done = page.call("passkey/new/finish", **auth.reply(options, origin=f"https://{HOST}", rp=HOST))
    other = Page(server, device(server, tmp_path, "second").begin_link())
    other.call("open")
    other.call("invite", code=ticket)  # good until someone's account is made with it
    assert app.finish_link(begun["link"], done["code"])["new"]
    other.call("invite", 400, code=ticket)
    ticket = server.store.make_invite()
    server.clock.now += st.INVITATION + 1
    assert not server.store.has_invites() and not server.store.invite(ticket)
    by_passkey = app.begin_link()
    page = Page(server, by_passkey)
    page.call("open")
    options = page.call("passkey")["publicKey"]
    done = page.call("passkey/finish", **auth.reply(options, origin=f"https://{HOST}", rp=HOST))
    app.finish_link(by_passkey["link"], done["code"])
    app.set_up()
    phone = device(server, tmp_path, "phone")
    begun = phone.begin_link()
    page = Page(server, begun)
    page.call("open")
    options = page.call("passkey")["publicKey"]
    other = Page(server, device(server, tmp_path, "other").begin_link())
    other.call("open")
    other.call("passkey/finish", 401, **auth.reply(options, origin=f"https://{HOST}", rp=HOST))  # another page's challenge
    options = page.call("passkey")["publicKey"]
    done = page.call("passkey/finish", **auth.reply(options, origin=f"https://{HOST}", rp=HOST))
    assert phone.finish_link(begun["link"], done["code"]) == {"state": "pending", "new": False}


def test_a_password_with_an_authenticator_still_works_on_the_page(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    begun = app.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.call("invite", code=server.store.make_invite())
    page.call("password/new", 400, name="ada", password=PASSWORD, totp_code="000000")  # no authenticator yet
    totp = page.call("totp", name="ada")
    assert len(totp["modules"]) == len(totp["modules"][0]) and "secret=" in totp["uri"]
    secret = pw.base64.b32decode(re.search(r"secret=([A-Z2-7]+)", totp["uri"]).group(1) + "=" * (-len(re.search(
        r"secret=([A-Z2-7]+)", totp["uri"]).group(1)) % 8))

    def code():
        server.clock.now += pw.TOTP_STEP
        return pw.totp_at(secret, int(server.clock.now // pw.TOTP_STEP))

    page.call("password/new", 400, name="ada", password="short", totp_code=code())
    done = page.call("password/new", name="ada", password=PASSWORD, totp_code=code())
    assert app.finish_link(begun["link"], done["code"])["new"]
    app.set_up()
    begun = app.begin_link()
    page = Page(server, begun)
    page.call("open")
    page.call("password", 401, name="ada", password="wrong password", totp_code=code())
    done = page.call("password", name="ada", password=PASSWORD, totp_code=code())
    assert app.finish_link(begun["link"], done["code"]) == {"state": "approved", "new": False}


def test_important_steps_ask_for_a_fresh_proof_and_another_way_can_be_added(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    by_mail(server, app)
    app.set_up()
    app.begin_link(mode="add")  # just signed up: that is fresh
    server.clock.now += link.FRESH + 1
    for act in (lambda: app.begin_link(mode="add"), app.invite, app.delete_account, lambda: app.remove_way("email", "x")):
        with pytest.raises(cl.AccountClientError) as refused:
            act()
        assert refused.value.code == "confirm"
    assert by_mail(server, app, mode="confirm") == {"state": "approved", "new": False}
    begun = app.begin_link(mode="add")
    page = Page(server, begun)
    page.call("open")
    page.google()
    assert app.finish_link(begun["link"], page.call("open")["code"]) == {"added": "google"}
    ways = app.account_info()["ways"]["identities"]
    assert sorted(w["kind"] for w in ways) == ["email", "email", "google"]
    for w in ways[1:]:
        app.remove_way(w["kind"], w["id"])
    with pytest.raises(cl.AccountClientError, match="another mail address"):
        app.remove_way(ways[0]["kind"], ways[0]["id"])


def test_confirming_as_someone_else_is_refused(server, tmp_path):
    ada, eve = device(server, tmp_path, "ada", "pc"), device(server, tmp_path, "eve", "pc")
    by_mail(server, ada)
    by_mail(server, eve, "eve@example.com")
    begun = ada.begin_link(mode="confirm")
    page = Page(server, begun)
    page.call("open")
    page.call("email", email="eve@example.com")
    page.call("email/code", 400, code=server.post.code("eve@example.com"))
    page.call("email", email="nobody@example.com")
    page.call("email/code", 400, code=server.post.code("nobody@example.com"))


def test_a_full_or_closed_server_says_so_and_still_signs_its_people_in(tmp_path):
    server = Server(tmp_path, max_accounts=1)
    app = device(server, tmp_path, "pc", "pc")
    by_mail(server, app)
    late = device(server, tmp_path, "late", "pc")
    assert late.begin_link()["signup"] == "full"
    page = Page(server, late.begin_link())
    page.call("open")
    page.call("email", email="late@example.com")
    assert page.call("email/code", 403, code=server.post.code("late@example.com"))["code"] == "full"
    assert by_mail(server, device(server, tmp_path, "phone")) == {"state": "pending", "new": False}
    server.store.close()


def test_two_people_cannot_take_the_last_place_together(tmp_path):
    server = Server(tmp_path, max_accounts=1)
    done = []
    for n in ("a", "b"):
        app = device(server, tmp_path, n, "pc")
        begun = app.begin_link()
        page = Page(server, begun)
        page.call("open")
        page.call("email", email=f"{n}@example.com")
        page.call("email/code", code=server.post.code(f"{n}@example.com"))
        done.append((app, begun["link"], page.call("create")["code"]))
    assert done[0][0].finish_link(*done[0][1:])["new"]
    with pytest.raises(cl.AccountClientError) as refused:
        done[1][0].finish_link(*done[1][1:])
    assert refused.value.code == "full" and server.store.account_count() == 1
    server.store.close()


def test_a_phone_joins_by_scanning_and_one_yes(server, tmp_path):
    pc, phone = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "phone")
    by_mail(server, pc)
    pc.set_up()
    pc.put("devices", "k", b"v")
    shown = pc.invite()
    assert pc.joined(shown["key"]) is None
    assert phone.join(shown["text"]) == "pending"
    note = server.store.notes(pc.account)[phone.keys.device_id]
    found = pc.joined(shown["key"])
    assert found["name"] == "phone" and found["code"].encode() not in note
    assert pc.joined(crypto.new_key()) is None  # another invitation's note
    pc.approve(found["id"], found["code"], found["fingerprint"])
    assert phone.refresh_state() == "approved" and phone.get("devices", "k") == b"v"
    with pytest.raises(cl.AccountClientError) as used:
        device(server, tmp_path, "other").join(shown["text"])
    assert used.value.code == "gone"
    late = pc.invite()
    server.clock.now += ap.INVITE_TTL
    with pytest.raises(cl.AccountClientError):
        device(server, tmp_path, "late").join(late["text"])


def test_the_server_cannot_slip_its_own_device_in_through_an_invitation(server, tmp_path):
    pc = device(server, tmp_path, "pc", "pc")
    by_mail(server, pc)
    pc.set_up()
    shown = pc.invite()
    phone = device(server, tmp_path, "phone")
    phone.join(shown["text"])
    note = server.store.notes(pc.account)[phone.keys.device_id]
    fake = crypto.DeviceKeys.generate()
    server.store.admit(pc.account, "email", fake.public, "phone", "phone", "x")
    server.store.set_note(pc.account, fake.device_id, note)  # the phone's note on another device
    server.store._db.execute("UPDATE devices SET note = NULL WHERE id = ?", (phone.keys.device_id,))
    assert pc.joined(shown["key"]) is None


def test_a_vault_key_the_server_made_up_is_refused(server, tmp_path):
    pc, phone = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "phone")
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, phone)
    shown = phone.approval_text()
    pc.approve(phone.keys.device_id, shown["code"], shown["fingerprint"])
    phone.refresh_state()
    from alice.account import vault as vt

    own = vt.new_key("devices")
    blob = vt.wrap_for(own, pc.account, phone.keys.public, "phone")
    server.store._db.execute("UPDATE vault_keys SET wrapped = ?, proof = NULL WHERE vault = 'devices' AND device = ?",
                             (blob, phone.keys.device_id))
    with pytest.raises(cl.AccountClientError, match="signed"):
        phone.put("devices", "k", b"v")
    blob = vt.wrap_for(own, pc.account, pc.keys.public, "pc")
    server.store._db.execute("UPDATE vault_keys SET wrapped = ? WHERE vault = 'devices' AND device = ?",
                             (blob, pc.keys.device_id))
    pc._held = None
    with pytest.raises(cl.AccountClientError, match="another key"):  # this one had seen the real key
        pc.put("devices", "k", b"v")


def test_a_big_vault_changes_its_key_in_pieces(server, tmp_path, monkeypatch):
    pc, phone = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "phone")
    by_mail(server, pc)
    recovery = pc.set_up()
    by_mail(server, phone)
    shown = phone.approval_text()
    pc.approve(phone.keys.device_id, shown["code"], shown["fingerprint"])
    values = {f"n{i}": bytes([i]) * 900_000 for i in range(6)}
    for k, v in values.items():
        pc.put("devices", k, v)
    assert pc.revoke(phone.keys.device_id, recovery) == ""
    assert server.store.vault_generations(pc.account)["devices"] == (2, False)
    assert pc.items("devices") == values
    assert server.store._row("SELECT COUNT(*) FROM vault_next")[0] == 0


def test_deleting_the_account_from_the_app_takes_everything(server, tmp_path):
    pc = device(server, tmp_path, "pc", "pc")
    by_mail(server, pc)
    pc.set_up()
    account = pc.account
    pc.put("cloud", "k", b"v")
    pc.delete_account()
    assert server.removed == [account] and not pc.signed_in and pc.account == ""
    for (table,) in server.store._rows("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN"
                                       " ('attempts', 'used_proofs')"):
        assert server.store._row(f"SELECT COUNT(*) FROM {table}")[0] == 0, table  # noqa: S608
    assert by_mail(server, pc)["new"]  # the same address and the same device can start afresh
    assert pc.set_up()


def test_starting_over_waits_a_week_and_any_approved_device_can_stop_it(server, tmp_path):
    pc, late = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "late", "pc")
    by_mail(server, pc)
    pc.set_up()
    pc.put("devices", "k", b"v")
    by_mail(server, late)
    late.ask_reset()
    with pytest.raises(cl.AccountClientError):
        late.start_over()
    assert pc.account_info()["reset"]["device"] == late.keys.device_id
    pc.stop_reset()
    late.ask_reset()
    server.clock.now += st.RESET_WAIT + 1
    by_mail(server, late)
    code = late.start_over()
    assert code and late.items("devices") == {}
    late.put("devices", "new", b"1")
    with pytest.raises(cl.AccountClientError):
        pc.devices()


def week_over(server, app):
    server.clock.now += st.RESET_WAIT + 1
    by_mail(server, app)


def test_a_device_in_use_puts_starting_over_off(server, tmp_path):
    pc, late = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "late", "pc")
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, late)
    asked = late.ask_reset()
    server.clock.now += st.RESET_WAIT - 3600
    pc.devices()  # its user has it: nothing is lost
    server.clock.now += 7200
    by_mail(server, late)
    with pytest.raises(cl.AccountClientError, match="used this account after you asked"):
        late.start_over()
    assert late.account_info()["reset"]["at"] == asked + st.RESET_WAIT - 3600
    week_over(server, late)
    assert late.start_over()


def test_each_waiting_device_has_its_own_request_and_an_approval_ends_them(server, tmp_path):
    pc, one, two = (device(server, tmp_path, n, "pc") for n in ("pc", "one", "two"))
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, one)
    at = one.ask_reset()
    server.clock.now += 6 * 24 * 3600
    by_mail(server, two)
    two.ask_reset()  # a thief with the mailbox, say: the owner's wait goes on
    assert one.account_info()["reset"] == {"device": one.keys.device_id, "at": at}
    two.stop_reset()
    assert one.account_info()["reset"]["at"] == at
    by_mail(server, pc)
    shown = one.approval_text()
    pc.approve(one.keys.device_id, shown["code"], shown["fingerprint"])
    assert pc.account_info()["reset"] is None
    week_over(server, one)
    one.refresh_state()
    with pytest.raises(cl.AccountClientError):  # an approved device has nothing to start over
        one.start_over()
    assert pc.get("devices", "missing") is None


def test_what_the_account_kept_is_gone_before_whoever_starts_over_gets_in(server, tmp_path):
    pc, late = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "late", "pc")
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, late)
    late.ask_reset()
    week_over(server, late)
    account, order, ready = pc.account, [], [False]

    def empty(a):
        order.append(("empty", a, server.store.device(a, late.keys.device_id).state))
        return ready[0]

    server.api._on_empty = empty
    server.api._on_emptied = lambda a: order.append(("emptied", a, server.store.device(a, late.keys.device_id).state))
    with pytest.raises(cl.AccountClientError) as wait:
        late.start_over()
    assert wait.value.code == "wait" and late.refresh_state() == "pending"
    with pytest.raises(cl.AccountClientError):
        pc.devices()  # signed out at once ...
    by_mail(server, pc)
    with pytest.raises(cl.AccountClientError):
        pc.stop_reset()  # ... and too late to stop: half of it is gone
    ready[0] = True
    assert late.start_over()
    assert order == [("empty", account, "pending"), ("empty", account, "pending"), ("emptied", account, "approved")]


def stale(server):
    server.clock.now += link.FRESH + passkeys.TTL + 1


def test_what_lets_others_in_or_keeps_them_out_needs_a_fresh_proof(server, tmp_path):
    pc, new, third = (device(server, tmp_path, n, "pc") for n in ("pc", "new", "third"))
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, new)
    stale(server)
    shown = new.approval_text()

    def refused(act):
        with pytest.raises(cl.AccountClientError) as e:
            act()
        assert e.value.code == "confirm" and str(e.value) == link.CONFIRM and "update" in str(e.value)

    refused(lambda: pc.approve(new.keys.device_id, shown["code"], shown["fingerprint"]))
    refused(pc.new_recovery_code)
    keys = server.api.passkeys

    def passkey(action, data, status):
        body = json.dumps(data).encode()
        head = {**ap.sign_request(pc.keys, "POST", "/v1/passkeys/" + action, body, now=server.clock.now), "Host": HOST,
                "Origin": f"https://{HOST}", "Authorization": "Bearer " + pc._tokens["access"]}
        r = server.api.handle("POST", "/v1/passkeys/" + action, head, body, "5.5.5.5")
        assert r.status == status, r.body
        return r.body

    pc.devices()
    for action in ("register/begin", "register/finish", "remove"):
        assert passkey(action, {"id": "x"}, 403)["code"] == "confirm"
    by_mail(server, pc, mode="confirm")
    asked = passkey("register/begin", {}, 200)
    server.clock.now += link.FRESH - 1
    pc.devices()
    server.clock.now += 2  # the question came in time, so its answer counts
    keys._pending = {k: (v[0] + 3600, *v[1:]) for k, v in keys._pending.items()}
    passkey("register/finish", Authenticator().reply(asked["publicKey"], origin=f"https://{HOST}", rp=HOST), 200)
    by_mail(server, pc, mode="confirm")
    pc.approve(new.keys.device_id, new.approval_text()["code"], shown["fingerprint"])
    by_mail(server, third)
    stale(server)
    refused(lambda: pc.revoke(new.keys.device_id))
    pc.revoke(third.keys.device_id)  # saying no to a device that waits is never held up


def test_a_device_the_server_knows_is_not_offered_a_new_account(server, tmp_path):
    pc = device(server, tmp_path, "pc", "pc")
    by_mail(server, pc)
    pc.set_up()
    pc.sign_out()

    def page():
        p = Page(server, pc.begin_link())
        p.call("open")
        return p

    p = page()
    p.call("email", email="other@example.com")
    said = p.call("email/code", 400, code=server.post.code("other@example.com"))
    assert said == {"error": st.KNOWN_DEVICE, "code": "known"}
    assert p.call("invite", 400, code=server.store.make_invite())["code"] == "known"
    server.google.person = {"sub": "g-9", "email": "nine@gmail.com", "email_verified": True}
    p.google()
    assert p.call("open")["error"] == st.KNOWN_DEVICE
    server.no_mails()
    assert by_mail(server, pc)["state"] == "approved"  # the way it did before still works


def test_a_removed_device_is_told_that_it_needs_new_keys(server, tmp_path):
    pc, old = device(server, tmp_path, "pc", "pc"), device(server, tmp_path, "old", "pc")
    by_mail(server, pc)
    pc.set_up()
    by_mail(server, old)
    pc.revoke(old.keys.device_id)
    for address in ("ada@example.com", "fresh@example.com"):  # its old account, and a new one
        with pytest.raises(cl.AccountClientError, match="This device's keys can't be used for this account."):
            by_mail(server, old, address)
    server.clock.now += 3600
    old.keys = crypto.DeviceKeys.generate()
    assert by_mail(server, old)["state"] == "pending"


def test_new_accounts_are_limited_for_the_whole_server(tmp_path):
    server = Server(tmp_path, signups_per_day=2)
    for n in range(2):
        by_mail(server, device(server, tmp_path, f"d{n}"), f"a{n}@example.com")
    page = Page(server, device(server, tmp_path, "d").begin_link(), "8.8.8.8")
    page.call("open")
    page.call("email", email="late@example.com")
    page.call("email/code", code=server.post.code("late@example.com"))
    assert "today" in page.call("create", 429)["error"]
    server.clock.now += 24 * 3600
    server.no_mails()
    by_mail(server, device(server, tmp_path, "e"), "late@example.com")
    server.store.close()


def test_an_old_server_is_told_apart(server, tmp_path):
    app = device(server, tmp_path, "pc", "pc")
    real = server.transport
    app._call = lambda m, p, h, b: (404, {"error": "Not found."}) if p.startswith("/v1/link") else real(m, p, h, b)
    with pytest.raises(cl.AccountClientError) as old:
        app.begin_link()
    assert old.value.code == "old"
