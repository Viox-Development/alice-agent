"""The whole way in, as a person goes it, on servers made for the test: the account server over real HTTP, its sync, an
account's core as a real process of its own, and two PCs and a phone. Google, the mail server and the AI model are
stand-ins; no user's account, keys or data, and nothing leaves this machine.

  python -m pytest -q -p no:cacheprovider tests/test_cloud_walk.py
"""

from __future__ import annotations

import base64
import http.client
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import cloud, hosts
from alice.account import api, crypto, device, google, link, mailer, passwords, serve, settings
from alice.account import client as cl
from alice.app.account_panel import AccountPanel
from alice.sync import pc as pcsync
from alice.sync import server as sync_server
from tests import test_account_link as lk

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the server runs on Linux")
KEY = "sk-stand-in-0123456789"


class Model(BaseHTTPRequestHandler):
    """An AI provider that answers whoever has the key."""

    asked: list[dict] = []
    does: dict[str, dict] = {}  # a user's words -> the memory_notes call that answers them

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.headers.get("Authorization") == f"Bearer {KEY}"
        if ok:
            Model.asked.append(body)
        self.send_response(200 if ok else 401)
        self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json")
        self.end_headers()
        said = {"role": "assistant", "content": "It is 1250 TL."}
        last = body["messages"][-1]
        args = next((a for words, a in Model.does.items() if last["role"] == "user" and words in str(last["content"])), None)
        if last["role"] == "tool":
            said["content"] = f"Memory: {last['content']}"
        elif args is not None and any(t["function"]["name"] == "memory_notes" for t in body.get("tools") or []):
            said = {"role": "assistant", "content": None, "tool_calls": [{"index": 0, "id": f"c{len(Model.asked)}", "type": "function",
                    "function": {"name": "memory_notes", "arguments": json.dumps(args)}}]}
        if body.get("stream"):
            for part in ({"choices": [{"index": 0, "delta": said}]}, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}):
                self.wfile.write(b"data: " + json.dumps({"id": "1", "model": "fake", **part}).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.wfile.write(json.dumps({"id": "1", "choices": [{"index": 0, "message": said, "finish_reason": "stop"}]}).encode())

    do_GET = lambda self: self.send_error(404)  # noqa: E731

    def log_message(self, *a):
        pass


class Browser:
    """A browser on the sign-in page: it keeps the cookie and sends its origin."""

    def __init__(self, world, url):
        self.world, self.cookie = world, ""
        self.page, _, self.link = url.partition("#")
        assert self.page == world.url + "/account/signin"
        assert self.ask("GET", "/account/signin")[0] == 200
        self.call("open")

    def ask(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.world.port, timeout=10)
        try:
            conn.request(method, path, body, {"Origin": self.world.url, "Cookie": self.cookie, "Content-Type": "application/json"})
            r = conn.getresponse()
            if r.getheader("Set-Cookie"):
                self.cookie = r.getheader("Set-Cookie").split(";")[0]
            return r.status, r.getheader("Location"), r.read()
        finally:
            conn.close()

    def call(self, action, **data):
        status, _, body = self.ask("POST", "/v1/link/" + action, json.dumps({"link": self.link, "lang": "tr", **data}))
        assert status == 200, (action, status, body)
        return json.loads(body)

    def by_mail(self, address):
        self.call("email", email=address)
        out = self.call("email/code", code=self.world.post.code(address))
        self.world.post.sent.clear()
        return self.call("create") if out["next"] == "create" else out


class Pc:
    """One of the user's PCs: its own ALICE folder and key file. `with pc:` is this process being that PC."""

    def __init__(self, world, name):
        self.world, self.name = world, name
        self.home = world.tmp / name
        self.home.mkdir()
        self.key = world.tmp / f"{name}.key"
        self.key.write_bytes(crypto.DeviceKeys.generate().to_bytes()[1:33])
        self.key.chmod(0o600)
        self.opened: list[str] = []
        with self:
            self.panel = AccountPanel()  # its state belongs to the ALICE folder it is made in
        self.panel.port, self.panel.open_url = 5123, self.opened.append

    def __enter__(self):
        self.world.monkeypatch.setenv("ALICE_HOME", str(self.home))
        self.world.monkeypatch.setenv("ALICE_KEY_FILE", str(self.key))
        device.forget_cache()
        return self

    def __exit__(self, *a):
        device.forget_cache()

    def do(self, action, _ok=True, **data):
        with self:
            r = self.panel.action(action, data)
        assert r["ok"] is _ok, (self.name, action, r)
        return r

    def continue_with_account(self, prove, **more):
        """Press the button, go through the page with `prove`, and come back over this PC's own address."""
        self.do("connect", url=self.world.url, **more)
        out = prove(Browser(self.world, self.opened[-1]))
        assert out["next"] == "done", out
        back = urllib.parse.urlsplit(out["back"])
        assert (back.scheme, back.netloc, back.path) == ("http", "127.0.0.1:5123", "/account/linked")
        q = dict(urllib.parse.parse_qsl(back.query))
        with self:
            assert self.panel.linked(q["link"], q["code"])
        return self.do("connect_state")["result"]

    def view(self):
        with self:
            return self.panel.view()

    def cloud(self, method, rest, data=None, status=200):
        with self:
            got, body = self.panel.client().app(method, rest, data)
        assert got == status, (rest, got, body)
        return body


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(passwords, "MEMORY_KIB", 64)
    monkeypatch.setattr(passwords, "ITERATIONS", 1)
    monkeypatch.setattr(passwords, "LANES", 1)
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    monkeypatch.delenv("ALICE_KEY_FILE", raising=False)
    root = Path(tempfile.mkdtemp(prefix="alw-", dir="/tmp"))  # short: a Unix socket's path has 108 characters at most
    root.chmod(0o700)
    Model.asked = []
    w = SimpleNamespace(tmp=tmp_path, root=root, monkeypatch=monkeypatch, post=lk.Post(), google=lk.Google(time.time))
    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    w.model_port = model.server_address[1]

    keys = {}
    store = SimpleNamespace(name="test", save=keys.__setitem__, load=keys.__getitem__)
    monkeypatch.setenv("ALICE_HOME", str(root))
    device.forget_cache()
    w.api = serve.build(root, store)
    mail = settings.Mail("smtp.example", 465, "u", "p", "alice@alice.example")
    signin = settings.Google(lk.CLIENT_ID, "secret")
    w.api.links = link.Links(w.api, w.api.settings, "", mail=mailer.Mailer(mail, smtp=w.post), google_in=google.GoogleSignIn(
        signin, f"https://{lk.HOST}/account/google", w.google.post, key=lambda _t: lk.RSA_KEY.public_key()))
    httpd = api.make_server(w.api, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    w.port = httpd.server_address[1]
    w.url = f"http://127.0.0.1:{w.port}"
    w.sync = sync_server.ServerSync(w.api.store, root, store)
    device.forget_cache()
    lines = []
    w.sup = cloud.Supervisor(root, log=lines.append, idle=600.0)
    w.lines = lines

    @contextmanager
    def server():
        monkeypatch.setenv("ALICE_HOME", str(root))
        device.forget_cache()
        yield
        device.forget_cache()

    w.server = server
    try:
        yield w
    finally:
        w.sup.stop()
        httpd.shutdown()
        httpd.server_close()
        w.api.links.mail.close()
        w.api.store.close()
        model.shutdown()
        model.server_close()
        shutil.rmtree(root, ignore_errors=True)
        device.forget_cache()


@contextmanager
def soon(what, seconds=20.0):
    """A place to say what was waited for."""
    end = time.monotonic() + seconds

    def wait(test):
        while time.monotonic() < end:
            got = test()
            if got:
                return got
            time.sleep(0.05)
        raise AssertionError(f"waited {seconds:g} s for {what}")

    yield wait


def test_from_nothing_to_an_answer_with_the_first_pc_off_and_back_to_nothing(world):
    first, second = Pc(world, "first"), Pc(world, "second")

    # A new account by a mailed code. The recovery code is said once, and the page goes on asking for it until it is seen.
    done = first.continue_with_account(lambda b: b.by_mail("ada@example.com"))
    assert done["new"] and done["state"] == "approved" and first.view()["recovery_unseen"]
    recovery = done["recovery_code"]
    first.do("recovery_seen")
    account = first.view()["account"]
    assert not first.view()["recovery_unseen"]
    home = hosts.account_home(account, world.root)
    assert home.is_dir() and hosts.is_limited(account, world.root)
    about = first.do("about")["info"]
    assert about["limited"] and [w["hint"] for w in about["ways"]["identities"]] == ["a•••@example.com"]

    # The phone scans the first PC's code; one yes lets it in.
    shown = {}
    real = first.panel._h.client.invite
    first.panel._h.client.invite = lambda: shown.update(real()) or shown
    assert "<svg" in first.do("invite")["qr"]
    phone = cl.AccountClient(world.url, crypto.DeviceKeys.generate(), "phone", "Pixel", path=world.tmp / "phone.json")
    phone.join(shown["text"])
    assert first.do("invite_state")["found"] == {"name": "Pixel", "kind": "phone"}
    first.do("invite_accept")
    assert phone.refresh_state() == "approved"
    phone.put("devices", "note", b"only my devices")

    # The second PC signs in with Google, whose address already has the account: the mailbox is proven too, then it waits.
    world.google.person = {"sub": "g-7", "email": "ada@example.com", "email_verified": True}

    def by_google(b):
        status, location, _ = b.ask("GET", "/account/google?" + world.google.visit(b.call("google")["url"]))
        assert status == 302 and location == f"/account/signin#{b.link}"
        seen = b.call("open")
        assert seen["next"] == "code" and seen["address"] == "ada@example.com"
        code = world.post.code("ada@example.com")
        assert "kod" in world.post.sent[-1][1].get_content()  # in the page's language, though Google was in between
        return b.call("email/code", code=code)

    assert second.continue_with_account(by_google)["state"] == "pending"
    world.post.sent.clear()
    assert second.do("check")["state"] == "pending"
    code = second.do("approval_code")
    waiting = next(d for d in first.do("devices")["devices"] if d["state"] == "pending")
    first.do("approve", _ok=False, device=waiting["id"], code=code["code"], fingerprint="AAAA-BBBB-CCCC-DDDD")
    first.do("approve", device=waiting["id"], code=code["code"], fingerprint=code["fingerprint"])
    assert second.do("check")["state"] == "approved"

    # Nothing has gone up. The cloud says it has no model; the user ticks one key of two.
    (world.root / "accounts" / account / "config.toml").write_text(
        f'[providers.standin]\nbase_url = "http://127.0.0.1:{world.model_port}/v1"\napi_key_env = "STANDIN_API_KEY"\n'
        '[roles]\nbrain = ["standin:fake"]\n[agent]\nauto_models = false\nmax_steps = 4\n', encoding="utf-8")
    (first.home / ".env").write_text(f"STANDIN_API_KEY={KEY}\nPRIVATE_API_KEY=sk-stays-here\n")
    cloud.wake(home)
    world.sup.sync()
    assert world.sup.running() == [account]
    state = first.cloud("GET", "state")
    assert state["host"] == "cloud" and state["model_ready"] is False
    # The stand-in model takes the place of the account's own CLIProxyAPI: the only local address a core may call.
    proxy = home / "cliproxy" / "config.yaml"
    proxy.write_text(re.sub(r"(?m)^port: \d+$", f"port: {world.model_port}", proxy.read_text()))
    first.do("give", logins=[], keys=["STANDIN_API_KEY"], memory=False)
    with first:
        report = pcsync.PcSync(client=first.panel.client, clock=time.time).run_once()
    assert report["logins"] != "error" and report["memory"] is None, report
    with world.server():  # the account server's own pass over the vaults (every minute there)
        done = world.sync.run_once()[account]
    assert "error" not in done, done
    with soon("the key to reach the cloud and be used") as wait:
        wait(lambda: first.cloud("GET", "state")["model_ready"])
    assert "sk-stays-here" not in (home / ".env").read_text()

    # The first PC goes. The second one talks to the cloud, with a file.
    first.do("sign_out")
    assert not first.view()["signed_in"]
    sid = second.cloud("POST", "new", {})["sid"]
    data = b"Toplam 1250 TL"
    up = second.cloud("POST", "upload", {"name": "teklif.txt", "size": len(data), "data": base64.b64encode(data).decode()})
    assert up["done"]
    second.cloud("POST", "send", {"sid": sid, "text": "How much is it?", "client_message_id": str(uuid.uuid4()),
                                   "files": [{"id": up["id"], "name": "teklif.txt"}]})

    def answered():
        items = second.cloud("GET", f"history?sid={sid}")
        return [i["text"] for i in items if i.get("type") == "assistant"] and items

    with soon("the cloud's answer") as wait:
        items = wait(answered)
    assert items[0]["text"] == "How much is it?\n\nAttached: teklif.txt" and items[-1]["text"] == "It is 1250 TL."
    assert "teklif.txt" in json.dumps(Model.asked)
    status, rows = phone.app("GET", "sessions")  # the phone sees the same chat
    assert status == 200 and [r["id"] for r in rows] == [sid]

    # A new PC with no other device at hand: the recovery code opens what the server can't.
    third = Pc(world, "third")
    assert third.continue_with_account(lambda b: b.by_mail("ada@example.com"))["state"] == "pending"
    third.do("recover", _ok=False, recovery_code="AAAA-BBBB")
    third.do("recover", recovery_code=recovery)
    with third:
        assert third.panel.client().get("devices", "note") == b"only my devices"

    # What the server holds of the devices' own vault, and of the address, is not readable.
    raw = b"".join(p.read_bytes() for p in (world.root / "server").iterdir() if p.is_file())
    assert b"only my devices" not in raw and b"ada@example.com" not in raw.lower() and KEY.encode() not in raw

    # Deleting it asks who is there, then takes the devices' access, the chats, the folder and every row.
    world.api.store._clock, now = (lambda: time.time() + 3600), world.api.store._clock
    try:
        assert third.do("delete_account", _ok=False)["code"] == "confirm"
    finally:
        world.api.store._clock = now
    core = world.sup.cores[account].proc
    third.do("delete_account")
    assert not third.view()["signed_in"]
    assert second.do("devices", _ok=False)["code"] == "signed_out"
    world.sup._removals.clear()
    world.sup.sync()
    assert core.poll() is not None and not home.exists()
    assert not hosts.limited_marker(account, world.root).exists()
    left = [str(p) for p in world.root.rglob("*") if account in p.name]
    assert left == [str(hosts.removed_marker(account, world.root))]
    db = sqlite3.connect(serve.database(world.root))
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        if table != "attempts":  # hashed limits, gone in a day
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0 or table in ("used_proofs",), table  # noqa: S608
    dump = "\n".join(db.iterdump())
    db.close()
    assert account not in dump
    assert re.search(r"deleted from the app", "\n".join(world.lines))


def test_whoever_starts_an_account_over_finds_nothing_of_what_it_held(world):
    """A mailbox opens the account's sign-in, not its content: after the week the folder, the core and the chats are gone
    before the device that asked gets in, and the account works again, empty."""
    from alice.sync import items, logins

    owner, other = Pc(world, "owner"), Pc(world, "other")
    owner.continue_with_account(lambda b: b.by_mail("ada@example.com"))
    account = owner.view()["account"]
    home = hosts.account_home(account, world.root)
    cloud.wake(home)
    world.sup.sync()
    core = world.sup.cores[account].proc
    sid = owner.cloud("POST", "new", {})["sid"]
    owner.cloud("POST", "send", {"sid": sid, "text": "my diagnosis", "client_message_id": str(uuid.uuid4())})
    with owner:
        io = items.ClientIO(owner.panel.client(), "cloud")
        items.write_json(io, logins.ENV + "OPENAI_API_KEY",
                         {"v": 1, "name": "OPENAI_API_KEY", "value": "sk-of-the-owner", "at": time.time(), "by": "pc"})
    with world.server():
        world.sync.run_once()
    assert "sk-of-the-owner" in (home / ".env").read_text()

    other.continue_with_account(lambda b: b.by_mail("ada@example.com"))
    other.do("reset_ask")
    assert not other.do("reset_start", _ok=False)["ok"]
    world.api.store._db.execute("UPDATE resets SET at = at - ?", (8 * 24 * 3600,))
    world.api.store._db.execute("UPDATE devices SET last_seen = last_seen - ? WHERE state = 'approved'", (8 * 24 * 3600,))
    supervisor = threading.Thread(target=world.sup.run_forever, daemon=True)
    supervisor.start()
    try:
        assert other.do("reset_start")["recovery_code"]
        assert core.poll() is not None
        assert other.cloud("GET", "sessions") == [] or sid not in json.dumps(other.cloud("GET", "sessions"))
        with other:
            status, _ = other.panel.client().app("GET", "history?sid=" + sid)
        assert status == 404
        with world.server():
            assert "error" not in world.sync.run_once()[account]
        kept = b"".join(p.read_bytes() for p in home.rglob("*") if p.is_file())
        assert b"diagnosis" not in kept and b"sk-of-the-owner" not in kept
        assert hosts.is_limited(account, world.root) and not hosts.is_closed(account, world.root)
        assert owner.do("devices", _ok=False)["code"] == "signed_out"
    finally:
        world.sup.stop_event.set()
        supervisor.join(20)


def test_what_a_cloud_chat_is_told_the_computer_knows_and_the_other_way_round(world, monkeypatch):
    """A new account, which may run no commands: its cloud chat keeps a fact, the PC has it, the PC adds to it, the cloud chat
    finds that and forgets it, and it is gone from the PC."""
    monkeypatch.setattr("alice.kasa.enabled", lambda config=None: True)  # the PC's own engine isn't what is tried here
    pc = Pc(world, "first")
    (pc.home / "kasa").mkdir()
    pc.continue_with_account(lambda b: b.by_mail("ada@example.com"))
    account = pc.view()["account"]
    home = hosts.account_home(account, world.root)
    assert hosts.is_limited(account, world.root)
    (home / "config.toml").write_text(
        f'[providers.standin]\nbase_url = "http://127.0.0.1:{world.model_port}/v1"\napi_key_env = "STANDIN_API_KEY"\n'
        '[roles]\nbrain = ["standin:fake"]\n[agent]\nauto_models = false\nmax_steps = 4\n', encoding="utf-8")
    (pc.home / ".env").write_text(f"STANDIN_API_KEY={KEY}\n")
    cloud.wake(home)
    world.sup.sync()
    with soon("the core") as wait:
        wait(lambda: pc.cloud("GET", "state")["host"] == "cloud")
    proxy = home / "cliproxy" / "config.yaml"
    proxy.write_text(re.sub(r"(?m)^port: \d+$", f"port: {world.model_port}", proxy.read_text()))
    pc.do("give", logins=[], keys=["STANDIN_API_KEY"], memory=True)

    def sync():
        for _ in range(3):
            with pc:
                report = pcsync.PcSync(client=pc.panel.client, clock=time.time).run_once()
                assert "error" not in (report["logins"], report["memory"]), report
            with world.server():
                done = world.sync.run_once()[account]
            assert "error" not in done, done

    sync()
    with soon("the model") as wait:
        wait(lambda: pc.cloud("GET", "state")["model_ready"])
    sid = pc.cloud("POST", "new", {})["sid"]
    note = "🧠 500-Knowledge/Preferences.md"
    Model.does = {"I like tea": {"action": "add", "path": note, "text": "- likes tea"},
                  "what do I drink": {"action": "search", "query": "coffee tea"},
                  "forget the coffee": {"action": "edit", "path": note, "old": "- and coffee on Sundays\n", "new": ""},
                  "forget it all": {"action": "delete", "path": note}}

    def say(words):
        before = len(pc.cloud("GET", f"history?sid={sid}"))
        pc.cloud("POST", "send", {"sid": sid, "text": words, "client_message_id": str(uuid.uuid4())})
        with soon(f"an answer to {words!r}") as wait:
            return wait(lambda: next((i["text"] for i in pc.cloud("GET", f"history?sid={sid}")[before:]
                                      if i.get("type") == "assistant" and i["text"].startswith("Memory: ")), None))

    try:
        assert "kept in" in say("I like tea")
        assert "empty so far" in json.dumps(Model.asked)  # the first message said that nothing was known yet
        sync()
        hers = pc.home / "kasa" / note
        assert hers.read_text(encoding="utf-8") == "- likes tea\n"
        hers.write_text("- likes tea\n- and coffee on Sundays\n", encoding="utf-8")
        sync()
        assert "coffee on Sundays" in say("what do I drink")
        assert "changed" in say("forget the coffee")
        sync()
        assert hers.read_text(encoding="utf-8") == "- likes tea\n"
        assert "deleted" in say("forget it all")
        sync()
        assert not hers.exists() and not (home / "kasa" / note).exists()
    finally:
        Model.does = {}
