"""Several tabs and devices at once (AppState.at): what a page asks about a chat names the one it shows, and never
reaches the chat of another tab. Two pages are simulated with their own sid, over the real server."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest

from alice import session as sess
from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config, tool_call

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


class Page:
    """One tab: it sends the chat it shows, as place.js forChat() does."""

    def __init__(self, http: httpx.Client):
        self.http = http
        self.sid = self.get("/api/state")["session"]

    def get(self, path, /, **q):
        r = self.http.get(path, params={**({"sid": self.sid} if hasattr(self, "sid") else {}), **q})
        return r.json()

    def post(self, path, /, **d):
        r = self.http.post(path, json={"sid": self.sid, **d})
        self.code = r.status_code
        return r.json()

    def new(self):
        r = self.post("/api/new")
        assert r["ok"] and r["session"] != self.sid
        self.sid = r["session"]
        return self

    def resume(self, sid):
        r = self.post("/api/resume", id=sid)
        assert r["ok"] and r["session"] == sid
        self.sid = sid
        return r

    def say(self, text):
        r = self.post("/api/send", text=text)
        assert r["ok"], r
        self.wait()

    def wait(self):
        end = time.monotonic() + 15
        while self.get("/api/state")["busy"]:
            assert time.monotonic() < end
            time.sleep(0.02)

    def said(self):
        return [i["text"] for i in self.get("/api/history") if i["type"] == "user"]


@pytest.fixture
def state(workdir):
    def model(_model, messages, _tools=None, **_kw):
        last = messages[-1]
        if last["role"] == "user" and "write " in str(last["content"]):
            name = str(last["content"]).split("write ")[1].split()[0]
            return tool_call("write_file", {"path": name, "content": "new\n"})
        return "done"

    prov = FakeProvider("a", model)
    st = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}), workdir, "yolo",
                  provider_factory=lambda _pc: prov)
    yield st
    st.shutdown()


@pytest.fixture
def tabs(state):
    server = AppServer(state, owns_state=False).start()
    with httpx.Client(base_url=server.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=20) as http:
        one, two = Page(http), Page(http)
        one.say("first chat")
        two.new().say("second chat")
        assert state.sid == two.sid != one.sid  # the front chat is the one opened last
        yield one, two
    server.stop()


def test_a_message_goes_to_the_chat_its_tab_shows(tabs):
    one, two = tabs
    one.say("again in the first")
    assert one.said() == ["first chat", "again in the first"] and two.said() == ["second chat"]


def test_each_tab_has_its_own_mode_model_and_folder(tabs, workdir):
    one, two = tabs
    (workdir / "sub").mkdir()
    assert one.post("/api/mode", mode="ask")["mode"] == "ask"
    r = one.post("/api/cwd", path=str(workdir / "sub"))
    assert r["ok"] and r["cwd"] == str(workdir / "sub") and r["session"] == one.sid
    assert two.get("/api/state")["mode"] == "yolo" and two.get("/api/state")["cwd"] == str(workdir)
    assert one.get("/api/state")["mode"] == "ask" and one.get("/api/state")["cwd"] == str(workdir / "sub")  # closed since
    (workdir / "sub" / "only_here.txt").write_text("x")
    assert one.get("/api/files", q="only") == ["only_here.txt"] and two.get("/api/files", q="only") == ["sub/only_here.txt"]
    assert one.new().get("/api/state")["cwd"] == str(workdir / "sub")  # a new chat starts where its tab was


def test_changes_revert_and_rewind_stay_with_their_tab(tabs, workdir):
    one, two = tabs
    one.say("write one.txt")
    two.say("write two.txt")
    assert [c["path"] for c in one.get("/api/changes")] == ["one.txt"] and [c["path"] for c in two.get("/api/changes")] == ["two.txt"]
    assert one.get("/api/state")["checkpoints"] and one.get("/api/state")["stats"]["turns"] == 2
    r = one.post("/api/changes/revert", path=str(workdir / "one.txt"))
    assert r["ok"] and not (workdir / "one.txt").exists() and (workdir / "two.txt").exists()
    mi = next(i["mi"] for i in one.get("/api/history") if i.get("text") == "write one.txt")
    r = one.post("/api/rewind", mi=mi)
    assert r["ok"] and one.said() == ["first chat"] and two.said() == ["second chat", "write two.txt"]
    assert (workdir / "two.txt").exists() and r["session"] == one.sid


def test_stop_and_the_question_stay_with_their_tab(tabs, state, monkeypatch):
    one, two = tabs
    go, seen = threading.Event(), []

    def slow(self, prompt, *a, **k):
        seen.append(self.ctx.state["session_id"])
        while not go.wait(0.02) and not self.cancel.is_set():
            pass
        return "cancelled" if self.cancel.is_set() else "done"

    from tests.conftest import patch_turn

    patch_turn(monkeypatch, state.ctx.cwd, slow)
    assert one.post("/api/send", text="work")["ok"] and two.post("/api/send", text="work")["ok"]
    end = time.monotonic() + 10
    while len(seen) < 2 and time.monotonic() < end:
        time.sleep(0.02)
    assert set(seen) == {one.sid, two.sid}
    assert one.post("/api/compact").get("error") and one.code == 409  # it works; the other tab's state doesn't matter
    assert one.post("/api/stop")["stopped"]
    one.wait()
    assert two.get("/api/state")["busy"]
    go.set()
    two.wait()


def test_clear_and_compact_name_their_chat(tabs, state, monkeypatch):
    one, two = tabs
    asked = []
    monkeypatch.setattr("alice.agent.Agent.compact", lambda self: asked.append(self.ctx.state["session_id"]) or True)
    assert one.post("/api/compact")["session"] == one.sid and asked == [one.sid]
    r = one.post("/api/clear")
    assert r["ok"] and r["session"] == one.sid and one.said() == [] and two.said() == ["second chat"]


def test_a_tab_whose_chat_isnt_open_leaves_nothing_open(tabs, state):
    one, _two = tabs
    for path in ("/api/changes", "/api/usage", "/api/subagents", "/api/commands", "/api/files", "/api/procs", "/api/workflows"):
        assert "error" not in str(one.get(path))[:20], path
    end = time.monotonic() + 10
    while state.background and time.monotonic() < end:  # the answer is out before the chat is closed
        time.sleep(0.02)
    assert state.background == {}
    assert one.http.get("/api/changes", params={"sid": "../x"}).status_code == 400


def test_the_last_of_two_requests_closes_the_chat_they_shared(tabs, state):
    one, _two = tabs
    first, second = state.at(one.sid), state.at(one.sid)
    chat = first.__enter__()
    assert second.__enter__() is chat and one.sid in state.background
    first.__exit__(None, None, None)
    assert one.sid in state.background  # the second still works with it
    second.__exit__(None, None, None)
    assert one.sid not in state.background


def test_a_new_chat_keeps_what_its_tab_set_before_the_first_message(tabs, state, workdir):
    one, two = tabs
    (workdir / "sub").mkdir()
    one.new()
    two.resume(two.sid)  # in front again: the empty chat is no longer open
    assert one.post("/api/cwd", path=str(workdir / "sub"))["cwd"] == str(workdir / "sub")
    one.get("/api/changes")
    one.say("write here.txt")
    assert (workdir / "sub" / "here.txt").exists()


def test_a_chat_deleted_in_another_tab_starts_again_and_is_kept(tabs):
    one, two = tabs
    assert two.post("/api/session/delete", id=one.sid)["ok"]
    assert one.said() == []
    one.say("still here")
    assert (sess.sessions_dir() / f"{one.sid}.json").exists() and one.said() == ["still here"]


def test_the_day_cards_come_to_the_tab_that_shows_everything(tabs, state, monkeypatch):
    from alice import work

    one, two = tabs
    work.set_main(one.sid)
    monkeypatch.setattr(work, "due_cards", lambda: ["tool"])
    assert two.post("/api/feed/tick")["making"] == []
    q = state.bus.subscribe()
    assert one.post("/api/feed/tick")["making"] == ["tool"]
    while (card := q.get(timeout=10))["type"] != "card":  # what else the app says in between
        pass
    assert card["sid"] == one.sid


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_names_its_chat_on_the_web_only():
    script = """
const vm = require("vm"), fs = require("fs");
function page(place) {
  const kept = {};
  const g = { _: (x) => x, document: { documentElement: { dataset: { place } } }, window: { addEventListener() {} }, URLSearchParams,
    sessionStorage: { getItem: (k) => kept[k] || null, setItem: (k, v) => { kept[k] = v; } }, encodeURIComponent };
  vm.createContext(g);
  vm.runInContext(`const ALICE_WEB = document.documentElement.dataset.place === "web";` + fs.readFileSync(process.argv[1], "utf8")
    + ";globalThis.ask = forChat; globalThis.shows = showsChat;", g);
  return g;
}
const web = page("web"), pc = page("pc");
for (const g of [web, pc]) g.shows("chat-one");
const calls = [["/api/state"], ["/api/prs?force=1"], ["/api/send", { text: "x" }], ["/api/stop", { sid: "other1" }],
  ["/api/history?sid=other1"], ["/api/tasks"], ["/api/session/delete", { id: "a" }], ["/api/changes/revert", { path: "p" }]];
console.log(JSON.stringify({ web: calls.map((c) => web.ask(...c)), pc: calls.map((c) => pc.ask(...c)) }));
"""
    out = subprocess.run(["node", "-e", script, str(STATIC / "place.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["web"] == [["/api/state?sid=chat-one", None], ["/api/prs?force=1&sid=chat-one", None], ["/api/send", {"sid": "chat-one", "text": "x"}],
                          ["/api/stop", {"sid": "other1"}], ["/api/history?sid=other1", None], ["/api/tasks", None],
                          ["/api/session/delete", {"id": "a"}], ["/api/changes/revert", {"sid": "chat-one", "path": "p"}]]
    assert [c[0] for c in got["pc"]] == ["/api/state", "/api/prs?force=1", "/api/send", "/api/stop", "/api/history?sid=other1", "/api/tasks",
                                         "/api/session/delete", "/api/changes/revert"] and "sid" not in got["pc"][2][1]
