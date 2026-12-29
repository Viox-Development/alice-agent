"""Cloud chats on the desktop (#1050 step 11): the PC's page -> the PC's app server (/api/cloud/*) -> the account
server's signed cloud chat API (real HTTP, the PC's own device keys) -> the account's core -> a real Agent with a
synthetic provider. No running ALICE, no keys or network needed.

  python -m pytest -q -p no:cacheprovider tests/test_desktop_cloud_chats.py
"""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import time
from types import SimpleNamespace

import httpx
import pytest

from alice.account import client as cl
from alice.account import passwords
from alice.app import cloud_chats
from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config
from tests.test_cloud_app import app, no_wait_for_a_sleeping_core  # noqa: F401 - the cloud fixtures

SID = "20261221-101500-k3f9"
MID = "8c5b3b0e-5a1e-4a43-9a64-6f1c2f6a0b11"


def signed_in_pc(app, tmp_path):  # noqa: F811 - the cloud fixture
    """This PC, signed up to the test server with its own keys, as Settings > Account does."""
    url = f"http://127.0.0.1:{app.server.server_address[1]}"
    pc = cl.AccountClient(url, cl.crypto.DeviceKeys.generate(), "pc", "PC", path=tmp_path / "pc-session.json")
    secret, _text = pc.new_totp()
    pc.sign_up("desktop", "a long enough password 1", secret,
               passwords.totp_at(secret, int(time.time() // passwords.TOTP_STEP)))
    return pc


@pytest.fixture
def desktop(app, workdir, tmp_path, monkeypatch):  # noqa: F811 - the cloud fixture
    """The PC's app server, signed in to the test account, its core running."""
    pc = signed_in_pc(app, tmp_path)
    app.start(SimpleNamespace(account=pc.account))
    monkeypatch.setattr(cloud_chats, "account_of", lambda state: pc)
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    state = AppState(cfg, workdir, "auto", provider_factory=lambda _pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    base = srv.url.split("/?")[0]
    page = httpx.Client(base_url=base, headers={"X-Alice-Token": state.token}, timeout=20)
    yield SimpleNamespace(pc=pc, state=state, srv=srv, page=page)
    page.close()
    srv.stop()


class Events:
    """The page's EventSource on /api/cloud/events."""

    def __init__(self, srv, token, sid):
        self.conn = http.client.HTTPConnection("127.0.0.1", srv.httpd.server_address[1], timeout=20)
        self.conn.request("GET", f"/api/cloud/events?sid={sid}&t={token}")
        self.r = self.conn.getresponse()
        assert self.r.status == 200 and self.r.getheader("Content-Type") == "text/event-stream"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.conn.close()

    def until(self, kind, limit=80):
        seen = []
        for _ in range(limit):
            line = self.r.readline()
            assert line, "the stream ended"
            if line.startswith(b"data: "):
                ev = json.loads(line[6:])
                seen.append(ev)
                if ev["type"] == kind:
                    return seen
        raise AssertionError(f"no {kind} in {[e['type'] for e in seen]}")


def test_a_cloud_chat_from_the_desktop(desktop):
    page = desktop.page
    assert page.get("/api/cloud/status").json() == {"ok": True, "signed_in": True, "state": "approved"}
    assert page.get("/api/cloud/sessions").json() == []
    made = page.post("/api/cloud/new", json={"detached": True}).json()
    sid = made["sid"]
    assert made["ok"] and made["host"] == "cloud" and made["session"] == sid
    with Events(desktop.srv, desktop.state.token, sid) as events:
        assert events.until("status")[-1]["session"] == sid
        sent = page.post("/api/cloud/send", json={"sid": sid, "text": "Merhaba", "client_message_id": MID}).json()
        assert sent["ok"] and sent["duplicate"] is False, sent
        seen = events.until("turn_done")
    assert "".join(e["text"] for e in seen if e["type"] == "delta") == "Hello world!"
    assert all(e["sid"] == sid for e in seen)
    time.sleep(0.2)
    history = page.get("/api/cloud/history", params={"sid": sid, "brief": "1"}).json()
    assert [(i["type"], i["text"]) for i in history] == [("user", "Merhaba"), ("assistant", "Hello world!")]
    rows = page.get("/api/cloud/sessions").json()
    assert [(r["id"], r["title"], r["host"]) for r in rows] == [(sid, "Merhaba", "cloud")]
    opened = page.post("/api/cloud/resume", json={"id": sid, "detached": True}).json()
    assert opened["ok"] and opened["history"] == history
    assert page.get("/api/cloud/state", params={"sid": sid}).json()["session"] == sid
    # the same message id again is the same message, not a second one
    again = page.post("/api/cloud/send", json={"sid": sid, "text": "Merhaba", "client_message_id": MID}).json()
    assert again["duplicate"] is True
    assert page.post("/api/cloud/stop", json={"sid": sid}).json()["ok"]
    assert page.post("/api/cloud/session/delete", json={"id": sid}).json()["ok"]
    assert page.get("/api/cloud/sessions").json() == []


def test_the_page_needs_its_key(desktop):
    anon = httpx.Client(base_url=str(desktop.page.base_url), timeout=10)
    assert anon.get("/api/cloud/sessions").status_code == 403
    assert anon.post("/api/cloud/new", json={}).status_code == 403
    assert anon.get(f"/api/cloud/events?sid={SID}").status_code == 403


def test_only_the_cloud_vocabulary_goes_through(desktop):
    page = desktop.page
    for path in ("/api/cloud/hello", "/api/cloud/devices", "/api/cloud/sessions/../../v1/devices"):
        assert page.get(path).status_code == 404, path
    assert page.post("/api/cloud/vaults/get", json={}).status_code == 404
    assert page.post("/api/cloud/status", json={}).status_code == 404  # status is the PC's own, GET only
    bad = page.get("/api/cloud/history", params={"sid": "../../v1/devices"})
    assert bad.status_code == 400 and bad.json()["code"] == "bad_request"
    assert page.post("/api/cloud/send", json={"sid": "x/../y", "text": "a"}).status_code == 400
    # a field the op doesn't take never reaches the server
    assert cloud_chats.request_body("send", {"sid": SID, "text": "a", "files": [], "account": "b"}) == {
        "sid": SID, "text": "a", "files": []}
    assert cloud_chats.request_path("history", {"sid": SID, "brief": "1", "t": "key", "x": "y"}) == \
        f"history?brief=1&sid={SID}"
    assert cloud_chats.request_path("history", {"brief": "yes"}) == "history"


def test_a_pc_without_an_account_has_no_cloud_chats(workdir, monkeypatch):
    monkeypatch.setattr(cloud_chats, "account_of", lambda state: None)
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    state = AppState(cfg, workdir, "auto", provider_factory=lambda _pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    try:
        page = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
        assert page.get("/api/cloud/status").json() == {"ok": True, "signed_in": False, "state": ""}
        assert page.get("/api/cloud/sessions").json() == []
        made = page.post("/api/cloud/new", json={})
        assert made.status_code == 409 and made.json()["code"] == "no_account"
        events = page.get("/api/cloud/events", params={"sid": SID})
        assert events.status_code == 409 and events.json()["code"] == "no_account"
    finally:
        srv.stop()


def test_a_server_that_cant_be_reached_says_so(app, tmp_path):  # noqa: F811 - the cloud fixture
    pc = signed_in_pc(app, tmp_path)
    app.server.shutdown()  # the account server goes away
    app.server.server_close()
    status, answer = cloud_chats.call(pc, "POST", "new", data={})
    assert status == 502 and answer["code"] == "unreachable"
    status, body, lines = cloud_chats.events(pc, {"sid": SID})
    assert (status, body["code"], lines) == (502, "unreachable", None)


def test_a_signed_out_pc_says_so(app, tmp_path):  # noqa: F811 - the cloud fixture
    pc = signed_in_pc(app, tmp_path)
    app.start(SimpleNamespace(account=pc.account))
    pc._tokens = {**pc._tokens, "access": "stale"}  # an access token that ran out: refreshed once, then it works
    status, answer = cloud_chats.call(pc, "POST", "new", data={})
    assert status == 200 and answer["ok"] and pc._tokens["access"] != "stale"
    pc._tokens = {"access": "stale", "refresh": "gone"}  # the server no longer knows this sign-in
    pc._path.unlink()  # nor does another process of this computer have newer tokens
    status, answer = cloud_chats.call(pc, "POST", "new", data={})
    assert status == 401 and answer["code"] == "signed_out"


def test_a_core_that_isnt_running_is_a_clear_answer(app, tmp_path):  # noqa: F811 - the cloud fixture
    pc = signed_in_pc(app, tmp_path)  # signed in, but the account's core isn't started
    status, answer = cloud_chats.call(pc, "GET", "state", {"sid": SID})
    assert status == 503 and answer["code"] == "core_down"
    status, body, lines = cloud_chats.events(pc, {"sid": SID})
    assert status == 503 and body["code"] == "core_down" and lines is None


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_sends_a_cloud_chats_files_to_the_cloud(desktop, monkeypatch):
    """#1725: attached in a cloud chat, and one attached in a PC chat that goes to the cloud after all."""
    from alice.app import attachments
    from tests.test_attach_any_file import _node

    cloud_ids = []
    real = attachments.upload

    def upload(d):  # both servers run in this process: the cloud's core calls it from cloud_chat.py
        got = real(d)
        if sys._getframe(1).f_code.co_filename.endswith("cloud_chat.py") and not d.get("cancel"):
            cloud_ids.append(got["id"])
        return got

    monkeypatch.setattr(attachments, "upload", upload)
    out = _node(f"""
      globalThis.TOKEN = {json.dumps(desktop.state.token)}; const real = fetch; let cloud = false;
      globalThis.isCloud = () => cloud;
      globalThis.fetch = (p, o) => real({json.dumps(str(desktop.page.base_url).rstrip("/"))} + p, o);
      await attachFiles([new File(["selam"], "n.txt"), new File(["%PDF"], "a.pdf")], to, {{}});
      await attachSettled(list); const pc = attachPayload(list);
      cloud = true; attachRehome(list); const moving = attachBusy(list); await attachSettled(list); const moved = attachPayload(list);
      await attachFiles([new File([new Uint8Array(1500000)], "b.bin"), new File(["x"], "k.txt")], to, {{}});
      await attachSettled(list);
      const pics = Array.from({{ length: 5 }}, (x, i) => new File(["x"], i + ".png", {{ type: "image/png" }}));
      await attachFiles(pics, to, {{}}); await attachSettled(list);
      await attachFiles([{{ name: "dev.iso", size: ATTACH_CLOUD_MAX + 1, type: "" }}], to, {{}});
      globalThis.S = {{ proj: {{ id: "p" }} }}; const project = attachHome();
      console.log(JSON.stringify({{ pc, moving, moved, all: attachPayload(list), images: images.length, fails, project }}));""")
    assert out["pc"][0] == {"name": "n.txt", "text": "selam"} and out["moving"]
    assert [f["name"] for f in out["all"]] == ["n.txt", "a.pdf", "b.bin", "k.txt", "4.png"] and out["images"] == 4
    assert out["moved"] == out["all"][:2] and {f["id"] for f in out["all"]} == set(cloud_ids)
    assert attachments.find(out["pc"][1]["id"]) is None  # the PC's copy went
    assert out["fails"] == ["dev.iso is too large to attach (at most 100 MB)"] and out["project"] == "pc"


def test_the_pages_cloud_limits_are_the_servers():
    from alice.account import cloud_app
    from alice.app import attachments
    from alice.app.server import STATIC

    js = (STATIC / "attach.js").read_text(encoding="utf-8")
    for name, value in (("MAX", attachments.CLOUD_BYTES), ("PIECE", cloud_app.MAX_PIECE), ("IMAGES", cloud_app.MAX_IMAGES)):
        assert f"const ATTACH_CLOUD_{name} = {value};" in js
    assert cloud_app.MAX_FILES == attachments.MAX_FILES


def test_every_cloud_call_of_the_window_is_one_this_computer_sends_on():
    """The time zone was asked for by the page and turned away here, so the cloud never got it."""
    import re
    from pathlib import Path

    from alice.app import cloud_chats

    static = Path(cloud_chats.__file__).parent / "static"
    asked = {op for f in static.glob("*.js") for op in re.findall(r"""["'`]/api/cloud/([a-z/]+)""", f.read_text(encoding="utf-8"))}
    assert "here" in asked
    assert asked <= {"status", *cloud_chats.GET_OPS, *cloud_chats.POST_OPS}
