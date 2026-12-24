"""What ALICE in a browser reaches outside its page: notifications (alice/account/push.py, alice/app/web_notify.py), the
way back from a service (alice/account/connect_return.py, alice/connect/web.py), the person's own files
(alice/app/own_files.py), and the browser's microphone (a call with Gemini, words from a recording)."""

from __future__ import annotations

import base64
import hashlib
import http.server
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from alice import hosts
from alice.account import push, web_rules, webapps
from alice.app import own_files, web_notify
from alice.app.reply_notify import Presence
from tests.test_account_client import fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_web import HER, ORIGIN, UA, Browser, Site, unix, until

FCM = "https://fcm.googleapis.com/fcm/send/abc"
STATIC = Path(push.__file__).parents[1] / "app" / "static"


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Receiver:
    """A browser's side of a subscription."""

    def __init__(self, endpoint=FCM):
        self.key, self.auth, self.endpoint = ec.generate_private_key(ec.SECP256R1()), os.urandom(16), endpoint
        self.point = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    def json(self):
        return {"endpoint": self.endpoint, "expirationTime": None, "keys": {"p256dh": b64(self.point), "auth": b64(self.auth)}}

    def read(self, body):
        salt, size, mine = body[:16], body[20], body[21:21 + body[20]]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), mine))

        def derive(secret, salted, info, length):
            return HKDF(algorithm=hashes.SHA256(), length=length, salt=salted, info=info).derive(secret)
        secret = derive(shared, self.auth, b"WebPush: info\0" + self.point + mine, 32)
        text = AESGCM(derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)).decrypt(
            derive(secret, salt, b"Content-Encoding: nonce\0", 12), body[21 + size:], None)
        return json.loads(text.rstrip(b"\0")[:-1])


# ----------------------------------------------------------------------------------------------------------- encryption
def test_the_rfc_s_own_example():
    own = ec.derive_private_key(int.from_bytes(unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    body = push.encrypt(b"When I grow up, I want to be a watermelon", block=1, own=own, salt=unb64("DGv6ra1nlYgDCS1FRnbzlw"),
                        browser=unb64("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
                        auth=unb64("BTBZMqHH6r4Tts7J_aSIgg"))
    assert b64(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                         "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")  # RFC 8291, section 5


def test_the_length_says_nothing_and_every_one_fits():
    r = Receiver()
    sizes = {len(push.encrypt(push.Note("t", "x" * n, "a", "", False).message(), r.point, r.auth)) for n in (0, 5, 200)}
    assert len(sizes) == 1
    assert len(push.encrypt(push.Note("ş" * 120, "😀" * 400, "a", "", False).message(), r.point, r.auth)) <= 4096


@pytest.mark.parametrize("bad", [
    "http://fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x", "https://a@fcm.googleapis.com/x", "https://fcm.googleapis.com.evil.example/x",
    "https://evil.example/fcm.googleapis.com", "https://127.0.0.1/x", "https://push.apple.com.evil.example/x", "https://evilpush.apple.com",
    "https://fcm.googleapis.com\\@evil.example/x", "https://FCM.googleapis.com/x", "https://fcm.googleapis.com/a b", "", None, 5])
def test_only_the_browsers_own_push_services(bad):
    with pytest.raises(push.PushError):
        push.service(bad)


def test_the_push_services():
    for good in (FCM, "https://web.push.apple.com/QGx", "https://updates.push.services.mozilla.com/wpush/v2/x", "https://wns2-par02p.notify.windows.com/w/?token=x"):
        assert good.startswith(push.service(good))


def test_what_she_says_is_text_of_a_size():
    assert push.note({"type": "push", "title": "a\n\x00b", "body": "x" * 9999, "tag": "<x>", "go": "https://evil.example"}) == \
        push.Note("a b", "x" * 400, "alice", "", False)
    assert push.note({"type": "push", "title": "t", "tag": "perm-1", "go": "chat:s_1", "now": True}) == push.Note("t", "", "perm-1", "chat:s_1", True)
    for none in ({"type": "status", "title": "t"}, {"type": "push"}, {"type": "push", "title": 5}, [], None):
        assert push.note(none) is None


# ------------------------------------------------------------------------------------------------- over the account server
TELLS = HER.replace('''for i in range(1000):''', '''for i in range(1000):
                    if os.path.exists(here + "/say"):
                        self.wfile.write(b"data: " + open(here + "/say", "rb").read() + b"\\n\\n"); os.remove(here + "/say")''')


def telling(account, root, path, token, lang):
    import sys

    return [sys.executable, "-c", TELLS, str(path)], webapps.process_command(account, root, path, token, lang)[1]


@pytest.fixture
def told(tmp_path):
    site = Site(tmp_path, launch=telling)
    site.sent, site.status = [], 201
    site.web.push.send = lambda url, body, headers: site.sent.append((url, body, headers)) or site.status
    yield site
    site.web.push.stop()
    site.close()


def says(site, account, **event):
    part = webapps.home(account, site.root) / "say.part"
    part.write_text(json.dumps({"type": "push", **event}), encoding="utf-8")
    part.replace(part.with_name("say"))


@unix
def test_a_notification_from_her_to_the_browser(told):
    ada, r = Browser(told).sign_in(), Receiver()
    status, about = ada.post("/lumiere/api/push", {"action": "on", "subscription": r.json()})
    assert status == 200 and about["on"] and about["own"] and len(unb64(about["key"])) == 65
    assert ada.get("/lumiere")[0] == 200
    account = ada.session.account
    assert until(lambda: told.web.apps.peek(account) is not None)
    told.web.push.look()
    says(told, account, title="ALICE answered", body="It is done", tag="reply-s1", go="chat:s1")
    assert until(lambda: told.sent)
    url, body, headers = told.sent[0]
    assert url == FCM and r.read(body) == {"title": "ALICE answered", "body": "It is done", "tag": "reply-s1", "go": "chat:s1"}
    word, key = re.fullmatch(r"vapid t=(\S+), k=(\S+)", headers["Authorization"]).groups()
    assert key == about["key"]
    claims = jwt.decode(word, ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(key)), algorithms=["ES256"],
                        audience="https://fcm.googleapis.com")
    assert claims["sub"].startswith("https://") and len(headers["Topic"]) <= 32
    assert told.web.apps._apps[account].uses == 0  # listening keeps nobody's ALICE running
    # signed out: nothing any more, and nothing left of where it went
    ada.post("/lumiere/api/account/action", {"action": "sign_out"})
    assert told.store._rows("SELECT * FROM pushes") == []
    told.web.push.look()
    assert not told.web.push._watched


@unix
def test_who_gets_notifications(told):
    shared = Browser(told).sign_in(own=False)
    assert shared.post("/lumiere/api/push", {"action": "on", "subscription": Receiver().json()})[0] == 403
    ada = Browser(told).sign_in()
    for bad in ({}, {"endpoint": FCM}, {**Receiver().json(), "endpoint": "https://10.0.0.1/x"},
                {"endpoint": FCM, "keys": {"p256dh": b64(b"\x04" + bytes(64)), "auth": b64(bytes(16))}}, {"endpoint": FCM, "keys": {"p256dh": "x", "auth": 1}}):
        assert ada.post("/lumiere/api/push", {"action": "on", "subscription": bad})[0] == 400, bad
    assert ada.post("/lumiere/api/push", {"action": "on", "subscription": Receiver().json()}, Origin="https://evil.example")[0] == 403
    r = Receiver()
    ada.post("/lumiere/api/push", {"action": "on", "subscription": r.json()})
    bob = Browser(told).sign_in("bob@example.com")  # the same browser, somebody else's session now
    bob.post("/lumiere/api/push", {"action": "on", "subscription": r.json()})
    assert told.store._rows("SELECT browser FROM pushes") == [(bob.session.id,)]
    note = push.Note("t", "b", "a", "", False)
    told.web.push.tell(ada.session.account, note)
    told.web.push.tell(bob.session.account, note)
    assert until(lambda: told.sent) and len(told.sent) == 1
    told.status = 410  # the browser took it back
    told.web.push.tell(bob.session.account, note)
    assert until(lambda: not told.store._rows("SELECT * FROM pushes"))
    bob.post("/lumiere/api/push", {"action": "on", "subscription": r.json()})
    assert bob.post("/lumiere/api/push", {"action": "off"})[1]["on"] == ""


@unix
def test_a_planned_task_that_ends_while_nobody_is_there_reaches_the_browser(tmp_path):
    """The real app: asleep, started for the task, done with it before anybody listens to her."""
    from alice.core.schedule import ScheduledTask, TaskStore

    site = Site(tmp_path, launch=webapps.process_command)
    sent = []
    site.web.push.send = lambda url, body, headers: sent.append(body) or 201
    try:
        ada, r = Browser(site).sign_in(), Receiver()
        account, apps = ada.session.account, site.web.apps
        assert ada.get("/lumiere/api/state")[0] == 200
        assert ada.post("/lumiere/api/push", {"action": "on", "subscription": r.json()})[0] == 200
        home = webapps.home(account, site.root) / ".alice"
        apps._away(apps._apps[account])
        assert apps.running() == []
        config = (home / "config.toml").read_text(encoding="utf-8")
        (home / "config.toml").write_text(re.sub(r'(?m)^quiet_hours = .*', 'quiet_hours = ""', config), encoding="utf-8")
        task = ScheduledTask(cron="0 7 * * *", prompt="Read the news", description="The news", pending=True, account=account)
        TaskStore(home / "tasks.json").add(task)
        rows = json.loads((home / "tasks.json").read_text(encoding="utf-8"))
        (home / "tasks.json").write_text(json.dumps([{**row, "host": ""} for row in rows]), encoding="utf-8")
        apps.planned.note(account, site.clock())
        apps.look()  # nobody comes: the plan starts her
        assert until(lambda: account in apps._apps and apps._apps[account].up, 30) and apps._apps[account].alone
        done = lambda: json.loads((home / "tasks.json").read_text(encoding="utf-8"))[0]["last_result"] not in ("", "(running)")  # noqa: E731
        assert until(done, 60)
        assert sent == []
        site.web.push.look()
        assert until(lambda: sent, 10)
        assert r.read(sent[0])["title"] == "Task: The news"
    finally:
        site.web.push.stop()
        site.close()


def test_what_nobody_heard_waits_a_moment_for_the_account_server():
    from alice.app.server import EventBus

    now, bus = [1000.0], EventBus()
    tells = web_notify.WebNotify(bus, Presence(lambda: now[0]), lambda: now[0])
    tells.tell(web_notify.push("old"))
    now[0] += web_notify.KEEP
    tells.tell(web_notify.push("new"))
    with tells.listen() as events:
        assert events.get_nowait()["title"] == "new"  # what is older was for then
        tells.tell(web_notify.push("live"))
        assert events.get_nowait()["title"] == "live" and events.empty()
    with tells.listen() as events:
        assert events.empty()  # once
    assert bus._subs == []


def test_she_can_t_flood():
    sent = []
    watch = push._Watch.__new__(push._Watch)
    watch.push, watch.account, watch.over = NS(tell=lambda account, what: sent.append(what)), "a", False
    watch.sent = push.deque(maxlen=watch.MOST)
    for _n in range(100):
        watch._line(b'data: {"type": "push", "title": "x"}')
    watch._line(b'data: {"type": "push", broken')
    assert len(sent) == watch.MOST


# --------------------------------------------------------------------------------------------------------- what she tells
class Bus:
    def __init__(self):
        self.out, self.q = [], queue.Queue()

    def publish(self, ev):
        self.out.append(ev)

    def subscribe(self):
        return self.q


def test_the_events_worth_a_notification():
    ask = web_notify.from_event({"type": "permission", "id": "p1", "name": "run_command", "summary": "rm x", "risk": "write", "sid": "s1"})
    assert ask["body"] == "I want to run this command: rm x" and ask["go"] == "chat:s1" and ask["now"] and list(ask)[0] == "type"
    assert web_notify.from_event({"type": "permission", "id": "p1", "risk": "send"})["title"] == "ALICE is about to send something"
    assert web_notify.from_event({"type": "reply_done", "sid": "s1", "title": "ALICE answered", "text": "ok", "phone": False})["tag"] == "reply-s1"
    assert web_notify.from_event({"type": "call", "id": "c", "reason": "the oven"})["go"] == "call"
    for none in ("status", "delta", "push", "call_pcm"):
        assert web_notify.from_event({"type": none}) is None


def test_other_news_gives_its_title_alone():
    from alice.core.notify import Notification

    assert web_notify.from_notification(Notification("2 new mails", "From: the clinic", "info", "mail", kind="info"))["body"] == ""
    assert web_notify.from_notification(Notification("Disk", "5% left", "warn", "pc"))["body"] == "5% left"
    assert web_notify.from_notification(Notification("Task: news", "done", "info", "task", kind="task"))["go"] == "focus"
    assert web_notify.from_notification(Notification("ALICE answered", "x", kind="reply", spoken=False)) is None


def test_nothing_is_told_to_somebody_who_looks_and_nothing_twice():
    now, bus = [1000.0], Bus()
    presence = Presence(lambda: now[0])
    tells = web_notify.WebNotify(bus, presence, lambda: now[0])
    presence.report("p", "desktop", True)
    assert not tells.tell(web_notify.push("a", "b"))
    now[0] += 100  # the page went away without a word
    assert tells.tell(web_notify.push("a", "b")) and not tells.tell(web_notify.push("a", "b"))
    assert tells.tell(web_notify.push("q", now=True)) and tells.tell(web_notify.push("q", now=True))
    now[0] += web_notify.REPEAT
    assert tells.tell(web_notify.push("a", "b")) and len(bus.out) == 4


def test_the_core_s_notifier_reaches_it_only_on_the_web(monkeypatch, tmp_path):
    from alice.core import notify
    from alice.core.modes import Policy

    said = []
    monkeypatch.setattr(notify, "WEB", said.append)
    monkeypatch.setattr(notify, "ACTIVE", None)
    store = NS(add_event=lambda *a, **k: None)
    notify.Notifier(store, lambda: Policy("normal"), desktop=False).send(notify.Notification("a"))
    assert said == []
    monkeypatch.setenv("ALICE_PLACE", "web")
    notify.Notifier(store, lambda: Policy("normal"), desktop=False).send(notify.Notification("a"))
    assert [n.title for n in said] == ["a"]


# ------------------------------------------------------------------------------------------------------- signing in to a service
@pytest.fixture
def service():
    """A service's token address."""
    asked = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            asked.append(dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode())))
            body = json.dumps({"access_token": "at-test-0000", "refresh_token": "rt", "expires_in": 3600}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield NS(asked=asked, url=f"http://127.0.0.1:{httpd.server_address[1]}/token")
    httpd.shutdown()


@unix
def test_connecting_a_service_and_her_files_with_the_real_app(tmp_path, service):
    site = Site(tmp_path, launch=webapps.process_command)
    try:
        ada = Browser(site).sign_in()
        account = ada.session.account
        home = webapps.home(account, site.root) / ".alice"
        (home / "connect").mkdir(parents=True)
        (home / "connect" / "music.toml").write_text(f'''name = "music"
title = "Music"
base_url = "https://api.invalid"
[auth]
kind = "oauth2"
client_id_env = "MUSIC_CLIENT_ID"
authorize_url = "https://music.invalid/authorize"
token_url = "{service.url}"
[actions.now]
path = "/now"
''', encoding="utf-8")
        (home / ".env").write_text("MUSIC_CLIENT_ID=client-1\n", encoding="utf-8")
        assert ada.post("/lumiere/api/connect/web", {"do": "finish", "state": "x"})[0] == 403  # only the server asks that
        status, answer = ada.post("/lumiere/api/connect/auth", {"name": "music"})
        assert status == 200 and answer["ok"], answer
        there = urllib.parse.urlsplit(answer["url"])
        asked = dict(urllib.parse.parse_qsl(there.query))
        assert there.netloc == "music.invalid" and asked["redirect_uri"] == ORIGIN + "/lumiere/connect/return" and asked["code_challenge_method"] == "S256"
        back = f"/lumiere/connect/return?code=c0de&state={asked['state']}"
        # the first time the cookie stays away, so the page asks again by itself
        status, _head, body = Browser(site).get(back, Sec_Fetch_Site="cross-site", Sec_Fetch_Dest="document")
        assert status == 200 and b'http-equiv="refresh"' in body and b"code=c0de" in body
        assert Browser(site).get(back)[0] == 401
        bob = Browser(site).sign_in("bob@example.com")
        assert bob.get(back)[0] == 400  # another person's browser brings it: nothing happens, and it isn't used up
        assert service.asked == []
        status, head, body = ada.get(back)
        assert status == 200 and b"Music is connected" in body and "sandbox" not in head["Content-Security-Policy"], body
        assert service.asked[0]["code"] == "c0de" and service.asked[0]["code_verifier"] and "client_secret" not in service.asked[0]
        assert json.loads((home / "connect.json").read_text())["music"]["access_token"] == "at-test-0000"
        assert ada.get(back)[0] == 400  # once
        row = next(c for c in json.loads(ada.get("/lumiere/api/connect")[2])["connectors"] if c["name"] == "music")
        assert row["ready"]
        # said no there
        state = re.search(r"state=([^&]+)", ada.post("/lumiere/api/connect/auth", {"name": "music"})[1]["url"])[1]
        assert "You didn&#x27;t allow it." in ada.get(f"/lumiere/connect/return?error=access_denied&state={state}")[2].decode()
        # what is missing is said
        assert "SPOTIFY_CLIENT_ID" in ada.post("/lumiere/api/connect/auth", {"name": "spotify"})[1]["error"]
        assert "Google" in ada.post("/lumiere/api/connect/auth", {"name": "gmail", "account": "school"})[1]["error"]

        # her files: a new service opens on the page
        made = ada.post("/lumiere/api/connect/new", {"name": "weather"})[1]
        assert made["ok"]
        got = json.loads(ada.get("/lumiere/api/own/file?path=" + urllib.parse.quote(made["path"]))[2])
        assert got["kind"] == "text" and 'name = "weather"' in got["text"]
        text = got["text"].replace("Weather", "Rain")
        assert ada.post("/lumiere/api/own/save", {"path": made["path"], "text": text, "sha256": got["sha256"]})[1]["ok"]
        assert ada.post("/lumiere/api/own/save", {"path": made["path"], "text": "x", "sha256": got["sha256"]})[0] == 409
        assert Path(made["path"]).read_text(encoding="utf-8") == text
        for secret in (".env", "connect.json"):
            assert ada.get("/lumiere/api/own/file?path=" + urllib.parse.quote(str(home / secret)))[0] == 404
        status, head, body = ada.get("/lumiere/api/own/get?path=" + urllib.parse.quote(str(home / "connect")), Sec_Fetch_Dest="document")
        assert status == 200 and head["Content-Disposition"].startswith("attachment") and "sandbox" in head["Content-Security-Policy"]
        assert sorted(zipfile.ZipFile(io.BytesIO(body)).namelist()) == ["connect/music.toml", "connect/weather.toml"]
        for action, path in (("feed_open", "/lumiere/api/automations/action"), ("eval_open", "/lumiere/api/logs/action"), ("plugin_folder", "/lumiere/api/setup/action")):
            r = ada.post(path, {"action": action})[1]
            assert r["ok"] and json.loads(ada.get("/lumiere/api/own/file?path=" + urllib.parse.quote(r["path"]))[2])["ok"], action
        # no key yet: said in one line
        r = ada.post("/lumiere/api/transcribe", {"audio": base64.b64encode(b"x").decode(), "mime": "audio/webm"})[1]
        assert r.get("code") == "no_key", r
        assert json.loads(ada.get("/lumiere/api/browser/tabs")[2]).get("none") in (True, False)
    finally:
        site.close()


@pytest.fixture
def openrouter():
    """OpenRouter's side of it (openrouter.ai/docs/guides/overview/auth/oauth): a code and its secret for a key."""
    asked, answer = [], {"status": 200, "body": {"key": "sk-or-v1-test-0000", "user_id": "u"}}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps(answer["body"]).encode()
            self.send_response(answer["status"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield NS(asked=asked, answer=answer, url=f"http://127.0.0.1:{httpd.server_address[1]}/keys")
    httpd.shutdown()


def s256(verifier):
    return b64(hashlib.sha256(verifier.encode()).digest())


@unix
def test_signing_in_with_openrouter_with_the_real_app(tmp_path, openrouter):
    def launch(account, root, path, token, lang):
        code = (f"import alice.connect.openrouter as o; o.EXCHANGE = {openrouter.url!r}\n"
                "from alice.app.server import AppState; AppState._try_key = lambda *a: None\n"  # OpenRouter's key check
                "from alice.providers.router import Router; Router._fetch_catalog = lambda self, name: []\n"  # and model list
                f"from alice.app.web_host import main; raise SystemExit(main(['--socket', {str(path)!r}]))")
        return [sys.executable, "-c", code], webapps.process_command(account, root, path, token, lang)[1]

    site = Site(tmp_path, launch=launch)
    try:
        ada = Browser(site).sign_in()
        env = webapps.home(ada.session.account, site.root) / ".alice" / ".env"

        def begin():
            status, answer = ada.post("/lumiere/api/connect/auth", {"name": "openrouter"})
            assert status == 200 and answer["ok"], answer
            there = urllib.parse.urlsplit(answer["url"])
            assert (there.scheme, there.netloc, there.path) == ("https", "openrouter.ai", "/auth")
            return dict(urllib.parse.parse_qsl(there.query))

        asked = begin()
        assert asked["callback_url"] == ORIGIN + "/lumiere/connect/return" and asked["code_challenge_method"] == "S256"
        back = f"/lumiere/connect/return?code=c0de&state={asked['state']}"
        assert Browser(site).sign_in("bob@example.com").get(back)[0] == 400 and openrouter.asked == []
        status, _head, body = ada.get(back)
        assert status == 200 and b"OpenRouter is connected" in body and b"sk-or" not in body, body
        (sent,) = openrouter.asked
        assert sent["code"] == "c0de" and sent["code_challenge_method"] == "S256" and s256(sent["code_verifier"]) == asked["code_challenge"]
        assert "OPENROUTER_API_KEY=sk-or-v1-test-0000" in env.read_text(encoding="utf-8")  # where a pasted one goes
        keys = {k["key"]: k for k in json.loads(ada.get("/lumiere/api/keys")[2])["keys"]}
        assert keys["OPENROUTER_API_KEY"]["set"] and json.loads(ada.get("/lumiere/api/features")[2])["has_model"]
        assert ada.get(back)[0] == 400  # once
        # said no there: OpenRouter then sends neither a code nor the state
        assert "You didn&#x27;t allow it." in ada.get("/lumiere/connect/return?error=access_denied")[2].decode()
        # the code didn't work: OpenRouter's reason, and nothing changes
        openrouter.answer.update(status=403, body={"error": {"code": 403, "message": "Invalid code or code_verifier"}})
        assert b"Invalid code or code_verifier" in ada.get(f"/lumiere/connect/return?code=x&state={begin()['state']}")[2]
        openrouter.answer.update(status=200, body={"key": "sk-other\nEVIL=1"})
        assert b"the answer has no key" in ada.get(f"/lumiere/connect/return?code=x&state={begin()['state']}")[2]
        assert "EVIL" not in env.read_text(encoding="utf-8")
    finally:
        site.close()


def test_signing_in_with_openrouter_on_a_computer(workdir, monkeypatch, openrouter):
    import urllib.request

    from alice.app.server import AppState
    from alice.connect import openrouter as signs
    from alice.providers.router import Router
    from tests.conftest import FakeProvider, make_config

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(signs, "EXCHANGE", openrouter.url)
    monkeypatch.setattr(AppState, "_try_key", lambda *a: None)
    lists = []  # the new key's model list is read in the background; with the real one it went to openrouter.ai
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: lists.append(name) or [{"id": "some/model:free"}])
    opened = []

    def browser(url):
        opened.append(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)))
        port = urllib.parse.urlsplit(opened[0]["callback_url"]).port
        assert opened[0]["callback_url"] == f"http://localhost:{port}/callback"  # as their guide writes it
        urllib.request.urlopen(f"http://127.0.0.1:{port}/callback?code=c0de&state={opened[0]['state']}", timeout=10).read()
    monkeypatch.setattr("webbrowser.open", browser)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, providers={"a": {"base_url": "x", "api_key_env": ""}, "openrouter": {"base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY"}}), workdir, "auto",
                     provider_factory=lambda pc: FakeProvider(pc.name, lambda *a, **k: "ok"))
    try:
        events = state.bus.subscribe()
        assert state.connect_auth("openrouter")["ok"]
        said = []
        while not said or said[-1].get("type") != "connect":
            said.append(events.get(timeout=20))
        assert said[-1] == {"type": "connect", "name": "openrouter", "ready": True}, said
        assert s256(openrouter.asked[0]["code_verifier"]) == opened[0]["code_challenge"]
        assert os.environ["OPENROUTER_API_KEY"] == "sk-or-v1-test-0000" and "sk-or" not in json.dumps(said)
        state.router.wait_catalogs()
        assert lists == ["openrouter"]
    finally:
        os.environ.pop("OPENROUTER_API_KEY", None)
        state.shutdown()


# ------------------------------------------------------------------------------------------------------------ her files
def test_which_files_are_hers_to_open(tmp_path, monkeypatch):
    home, work, other = tmp_path / "home", tmp_path / "work", tmp_path / "other"
    for d in (home / "connect", work / "sub", other):
        d.mkdir(parents=True)
    monkeypatch.setenv("ALICE_HOME", str(home))
    for f in (home / ".env", home / "feeds.toml", home / "connect.json", home / "connect" / "a.toml", work / "a.txt", other / "b.txt"):
        f.write_text("x", encoding="utf-8")
    (work / "out").symlink_to(other / "b.txt")
    (work / "dir").symlink_to(other)
    (home / "connect" / "key").symlink_to(home / ".env")
    for ok in (home / "feeds.toml", home / "connect", home / "connect" / "a.toml", work, work / "a.txt", work / "sub" / ".." / "a.txt"):
        assert own_files.find(str(ok), [work])
    for no in (home, home / ".env", home / "connect.json", home / "connect" / ".." / ".env", home / "connect" / "key", other / "b.txt",
               work / "out", work / "dir" / "b.txt", work / ".." / "other" / "b.txt", tmp_path, "a.txt", "", "/etc/passwd", work / "none"):
        with pytest.raises(own_files.Refused):
            own_files.find(str(no), [work])
    with pytest.raises(own_files.Refused):
        own_files.find(str(home / ".env"), [tmp_path])  # also when she works in a folder around it
    assert [r["name"] for r in own_files.view(work)["items"]] == ["sub", "a.txt"]
    assert zipfile.ZipFile(own_files.pack(work)).namelist() == ["work/a.txt"]
    monkeypatch.setattr(own_files, "GET_MAX", 0)
    with pytest.raises(own_files.Refused):
        own_files.pack(work)


def test_a_file_that_isn_t_text_isn_t_shown_and_isn_t_written(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"\x00\xff")
    assert own_files.view(f)["kind"] == "file"
    with pytest.raises(own_files.Refused):
        own_files.save(f, "x", "")


# ------------------------------------------------------------------------------------------------------------ the voice
def test_words_come_from_the_key_that_is_there(monkeypatch):
    from alice.voice import stt

    cfg = NS(data={"voice": {"language": "tr"}, "providers": {}})
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert [e.name for e in stt.make_stt(cfg).engines] == ["local-whisper"]  # a computer: as always
    monkeypatch.setenv("ALICE_PLACE", "web")
    with pytest.raises(stt.NoKey):
        stt.make_stt(cfg).transcribe_file(b"x", "speech.webm")
    monkeypatch.setenv("GEMINI_API_KEY", "g-test-0000")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "e-test-0000")
    assert [e.name.partition(":")[0] for e in stt.make_stt(cfg).engines] == ["gemini", "eleven"]


def test_gemini_writes_down_a_recording():
    import httpx

    from alice.voice.stt import GeminiEars

    asked = []

    def answer(request):
        asked.append((request.url, request.headers, json.loads(request.content)))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "hmm", "thought": True}, {"text": "Merhaba "}]}}]})
    ears = GeminiEars("g-test-0000", client=httpx.Client(transport=httpx.MockTransport(answer)))
    assert ears.transcribe_file(b"abc", "speech.mp4") == "Merhaba"
    url, headers, body = asked[0]
    assert "key" not in str(url) and headers["x-goog-api-key"] == "g-test-0000"
    assert body["contents"][0]["parts"][1]["inlineData"] == {"mimeType": "audio/m4a", "data": base64.b64encode(b"abc").decode()}


def gemini_call(monkeypatch, script):
    from alice.app.call_gemini import GeminiCall
    from tests.conftest import make_config
    from tests.test_live import FakeWS

    monkeypatch.setenv("GEMINI_API_KEY", "g-test-0000")
    played = []

    class Out:
        playing = False
        put = staticmethod(played.append)
        clear = close = staticmethod(lambda *a: None)

    agent = NS(messages=[{"role": "system", "content": "You are ALICE."}], ui=NS(), tools={}, ctx=NS(state={}, config=None), tool_specs=lambda: [],
               stop=lambda: None)
    ws = FakeWS(script)
    call = GeminiCall(make_config({"brain": ["a:m"]}), agent, connect=lambda url, **kw: ws, out_factory=Out)
    call.idle, call.heard, call.said = 0.5, [], []
    call.on_heard, call.on_said = call.heard.append, call.said.append
    return call, ws, played


def test_a_call_with_gemini(monkeypatch):
    pcm = base64.b64encode(b"\1\2" * 10).decode()
    call, ws, played = gemini_call(monkeypatch, [
        {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": pcm}}]}, "outputTranscription": {"text": "Hello?"}}},
        {"serverContent": {"turnComplete": True}},
        {"serverContent": {"inputTranscription": {"text": "What time is it"}}},
        {"serverContent": {"outputTranscription": {"text": "It is five."}, "turnComplete": True}}])
    assert call.available
    call.converse("[The user called you.]", queue.Queue(), threading.Event())
    assert played == [b"\1\2" * 10] and call.said == ["Hello?", "It is five."]
    assert call.heard == ["What time is it"]  # never the note about who called
    assert call.inject("typed") is False  # over


def test_the_call_takes_it_only_on_the_web(monkeypatch):
    from alice.app.call import CallManager
    from alice.voice import live_chatgpt
    from tests.conftest import make_config

    monkeypatch.setenv("GEMINI_API_KEY", "g-test-0000")
    monkeypatch.setattr(live_chatgpt.RealtimeSession, "available", False)
    calls = CallManager.__new__(CallManager)
    calls.app, calls._live_factory = NS(cfg=make_config({"brain": ["a:m"]})), None
    calls.app.cfg.data["voice"]["call_live"] = True
    assert not calls._live_ok()
    monkeypatch.setenv("ALICE_PLACE", "web")
    assert calls._live_ok()
    monkeypatch.delenv("GEMINI_API_KEY")
    assert not calls._live_ok()


# ------------------------------------------------------------------------------------------------------------ the pages
def test_the_worker_shows_and_opens_and_nothing_else():
    text = (STATIC / "push-worker.js").read_text(encoding="utf-8")
    assert re.findall(r'addEventListener\("(\w+)"', text) == ["install", "push", "notificationclick"]
    assert "fetch(" not in text and "importScripts" not in text and "caches" not in text


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_worker_in_node():
    code = """
const on = {}, shown = [], opened = [], told = [];
globalThis.self = { addEventListener: (k, f) => { on[k] = f; }, skipWaiting() {}, registration: { showNotification: async (t, o) => shown.push([t, o]) },
  clients: { matchAll: async () => self.pages, openWindow: async (u) => opened.push(u) }, pages: [] };
require(process.argv[1]);
const wait = async (k, e) => { let p; on[k]({ waitUntil: (x) => { p = x; }, ...e }); await p; };
(async () => {
  await wait("push", { data: { json: () => ({ title: "T", body: "B", tag: "perm-1", go: "chat:s1" }) } });
  await wait("push", { data: { json() { throw new Error("no"); } } });
  const press = (go) => wait("notificationclick", { notification: { close() {}, data: { go } } });
  await press("chat:s1"); await press("call"); await press("");
  self.pages = [{ url: "https://app.example/account/privacy", focus: async () => { throw new Error("not hers"); } }, { url: "https://app.example/lumiere/scenes", focus: async () => {}, postMessage: (m) => told.push(m) }];
  await press("chat:s2");
  console.log(JSON.stringify({ shown, opened, told }));
})();"""
    r = subprocess.run(["node", "-e", code, str(STATIC / "push-worker.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["shown"][0][0] == "T" and got["shown"][0][1]["requireInteraction"] and got["shown"][1][0] == "ALICE"
    assert got["opened"] == ["/lumiere/chat/s1", "/lumiere#go=call", "/lumiere"] and got["told"] == [{"go": "chat:s2"}]


@unix
def test_the_worker_comes_from_this_server_with_no_rights(told):
    status, head, _body = Browser(told).get("/lumiere/static/push-worker.js", Sec_Fetch_Dest="serviceworker", User_Agent=UA)
    assert status == 200 and head["Content-Type"].startswith("text/javascript") and head["Content-Security-Policy"] == "default-src 'none'"
    assert head["Service-Worker-Allowed"] is None  # /lumiere/static/ alone: no page of the app is under it


def test_the_tables_name_the_new_ways():
    assert web_rules.rule("POST", "/api/connect/auth") == "connect" and web_rules.rule("POST", "/api/push") == web_rules.rule("GET", "/api/push") == "push"
    assert web_rules.rule("POST", "/api/connect/new") == "" and isinstance(web_rules.rule("POST", "/api/connect/web"), web_rules.Refused)
    assert hosts.WEB == "web"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_browser_s_microphone_hears_a_call_s_sentences():
    code = r"""
const vm = require("vm"), fs = require("fs");
let clock = 0, level = 128, tick = null, answer = { ok: true, text: "hello" };
const events = [], asked = [], tracks = [{ enabled: false, stopped: false, stop() { this.stopped = true; } }];
class Rec { constructor() { this.state = "inactive"; this.mimeType = "audio/mp4"; } start() { this.state = "recording"; }
  stop() { this.state = "inactive"; setImmediate(() => { this.ondataavailable({ data: { size: 1, type: "audio/mp4" } }); this.onstop(); }); } }
const g = { window: null, _: (t) => t, Date: { now: () => clock }, setInterval: (f) => { tick = f; return 1; }, clearInterval() { tick = null; }, setTimeout, clearTimeout,
  MediaRecorder: Rec, Blob: class { constructor(p, o) { this.type = o.type; } }, FileReader: class { readAsDataURL() { this.result = "data:;base64,QQ=="; setImmediate(() => this.onload()); } },
  AudioContext: class { constructor() { this.state = "running"; } createAnalyser() { return { fftSize: 8, getByteTimeDomainData: (b) => b.fill(level) }; }
    createMediaStreamSource() { return { connect() {} }; } close() { return Promise.resolve(); } },
  navigator: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => tracks }) } }, api: async (p, d) => { asked.push(d); return answer; } };
g.window = g; g.aliceVoice = (e) => { if (e.type !== "level") events.push(e.type + (e.text ? ":" + e.text : "")); };
vm.createContext(g);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8") + ";globalThis.ears = webEars;", g);
const rest = () => new Promise((r) => setTimeout(r, 20));
const hear = async (ms, loud) => { level = loud ? 150 : 128; for (let i = 0; i < ms / 50 && tick; i++) { clock += 50; tick(); } await rest(); };
(async () => {
  await g.ears.listen(); await hear(500, false); await hear(800, true); await hear(500, false); await hear(400, true); await hear(1500, false);
  events.push("|"); await g.ears.listen(); await hear(9000, false);  // nobody speaks: nothing is sent
  events.push("|"); answer = { ok: false, code: "no_key", error: "a key" }; await g.ears.listen(); await hear(500, true); await hear(1500, false);
  events.push("|"); await g.ears.listen(); await hear(300, true); g.ears.close(); await rest();
  console.log(JSON.stringify({ events, sent: asked.map((a) => a.mime), stopped: tracks[0].stopped, enabled: tracks[0].enabled }));
})();"""
    r = subprocess.run(["node", "-e", code, str(STATIC / "web-mic.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["events"] == ["final:hello", "end", "|", "end", "|", "deaf:a key", "|"]
    assert got["sent"] == ["audio/mp4", "audio/mp4"] and got["stopped"] and not got["enabled"]


PAGE = r"""
const ALICE_WEB = true, S = { status: {} }, aliceAt = (p) => "/lumiere" + p;
const posts = [], asked = [], kept = {};
const set = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
let mine = null, permission = "default", about = { ok: true, own: true, key: "BAAB", on: "" };
const sub = { endpoint: "https://fcm.googleapis.com/x", options: {}, toJSON: () => ({ endpoint: sub.endpoint }), unsubscribe: async () => { mine = null; } };
const reg = { active: {}, pushManager: { getSubscription: async () => mine, subscribe: async (o) => { asked.push(o.userVisibleOnly); return (mine = sub); } }, getNotifications: async () => [] };
set("location", { hash: "", pathname: "/", origin: "https://app.example" });
set("document", { hidden: false, addEventListener() {}, getElementById: () => null });
set("localStorage", { getItem: (k) => kept[k], setItem: (k, v) => { kept[k] = v; }, removeItem: (k) => { delete kept[k]; } });
set("addEventListener", () => {});
const sxLine = (t, h, c) => { const e = el("div", "line", t); e.append(el("p", "", h)); if (c) e.append(c); return e; };
const sxSwitch = (on, change) => Object.assign(el("button", "sw", on ? "ON" : "OFF"), { change });
const api = async (p, d) => { if (d) posts.push(d); return d && d.action === "on" ? { ok: true } : about; };
const find = (n, c) => (n.className === c ? n : (n.children || []).map((x) => find(x, c)).find(Boolean));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("agent,can", [("iPhone", False), ("Chrome", True)])
def test_the_switch_for_notifications(agent, can):
    from tests.test_settings_auto_usage_page import STUBS

    browser = """set("PushManager", class {}); set("Notification", { get permission() { return permission; },
      requestPermission: async () => { asked.push("permission"); return (permission = "granted"); } });""" if can else ""
    sw = """serviceWorker: { register: async () => reg, getRegistration: async () => reg, addEventListener() {} }""" if can else ""
    code = STUBS + "set_window();\nfunction set_window() { globalThis.window = globalThis; }\n" + PAGE + browser + \
        f'set("navigator", {{ userAgent: "{agent}", maxTouchPoints: 0, {sw} }});\n' + (STATIC / "web-push.js").read_text(encoding="utf-8").replace('"use strict";', "") + """
(async () => {
  const page = el("div");
  await webPushSection(page);
  const before = asked.slice(), sw = find(page, "sw");
  const r = sw ? await sw.change(true) : null;
  console.log(JSON.stringify({ text: text(page), before, r, asked, posts, kept }));
})();"""
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    got = json.loads(r.stdout)
    if not can:
        assert "Add to Home Screen" in got["text"] and got["r"] is None
        return
    assert got["before"] == [] and "OFF" in got["text"]  # nothing is asked before the press
    assert got["r"] is True and got["asked"] == ["permission", True] and got["kept"] == {"alice.push": "1"}
    assert got["posts"] == [{"action": "on", "subscription": {"endpoint": "https://fcm.googleapis.com/x"}}]
