"""App server paths the other app tests don't reach: panel endpoints (PRs, built-in browser, git, agents, buddy,
kairos, memory, keys), file reveal and open, the small helpers, and AppState's error branches.

The server runs on 127.0.0.1 with a fake model; everything outside it (GitHub, the browser, subprocesses, oauth,
text to speech) is faked, so nothing leaves the machine.
"""

from __future__ import annotations

import queue
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from alice.app import server
from alice.app.server import AppServer, AppState, AppUI, EventBus
from alice.tools.base import ToolError
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def state(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    yield st
    st.shutdown()


@pytest.fixture
def app(state):
    srv = AppServer(state, owns_state=False).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    client.close()
    srv.stop()


# -- small helpers ---------------------------------------------------------------------------------------------


def test_a_full_subscriber_misses_an_event_but_others_still_get_it():
    bus = EventBus()
    slow, fast = bus.subscribe(), bus.subscribe()
    for i in range(5000):
        slow.put_nowait({"n": i})
    bus.publish({"type": "x"})
    assert slow.qsize() == 5000 and fast.get_nowait() == {"type": "x"}


def test_ui_streams_thinking_and_resets_with_the_chat_id():
    bus = EventBus()
    q = bus.subscribe()
    ui = AppUI(bus, sid="s1")
    ui.thinking_delta("hmm")
    ui.stream_reset()
    assert q.get_nowait() == {"type": "thinking", "text": "hmm", "sid": "s1"}
    assert q.get_nowait() == {"type": "stream_reset", "sid": "s1"}


def test_a_choice_card_is_cancelled_when_the_agent_stops():
    bus = EventBus()
    ui = AppUI(bus)
    ui.agent = SimpleNamespace(cancel=threading.Event())
    ui.agent.cancel.set()
    assert ui.ask_choice("Which one?", ["a", "b"]) == ""
    assert ui.answer_choice("nobody", "a") is False  # no card with that id


def test_summary_of_a_tool_whose_arguments_dont_parse_shows_the_raw_text():
    class Tool:
        def summary(self, args):
            raise KeyError("path")

    assert server._summary({"t": Tool()}, "t", '{"x": 1}') == '{"x": 1}'
    assert server._summary({}, "t", "y" * 200) == "y" * 157 + "..."


def test_user_text_of_a_multipart_message_is_its_text_part():
    m = {"content": [{"type": "image_url", "image_url": {}}, {"type": "text", "text": "look"}]}
    assert server._user_text(m) == "look"
    assert server._user_text({"content": [{"type": "image_url"}]}) == ""


def test_chat_markdown_writes_info_lines_in_italics():
    md = server.chat_markdown("T", [{"type": "info", "text": "compacted"}, {"type": "info", "text": ""}])
    assert "*compacted*" in md and md.count("*") == 2


def test_file_preview_limits(tmp_path):
    big = tmp_path / "big.png"
    with big.open("wb") as f:
        f.truncate(15_000_001)
    assert server.file_preview(str(big), {str(big)})["ok"] is False
    note = tmp_path / "notes.dat"  # an unknown extension that holds text is shown as plain text
    note.write_text("hi", encoding="utf-8")
    out = server.file_preview(str(note), {str(note)})
    assert out["ok"] and out["kind"] == "text" and out["text"] == "hi"


def test_git_branch_of_a_worktree_follows_its_gitdir(tmp_path):
    main = tmp_path / "main.git" / "worktrees" / "wt"
    main.mkdir(parents=True)
    (main / "HEAD").write_text("ref: refs/heads/feature/x\n", encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main}\n", encoding="utf-8")
    assert server.git_branch(wt) == "feature/x"
    (wt / ".git").write_text("not a pointer\n", encoding="utf-8")
    assert server.git_branch(wt) == ""


def test_git_branch_that_cannot_be_read_is_empty(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    def broken(self, *a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "read_text", broken)
    assert server.git_branch(tmp_path) == ""


def test_text_of_binary_and_legacy_encoded_files():
    assert server._text_of(b"abc\0def") is None
    assert server._text_of("şeker".encode("cp1254")) == "şeker"


def test_text_of_bytes_no_codec_can_read_falls_back_to_replacement(monkeypatch):
    real = bytes.decode

    class Picky(bytes):
        def decode(self, enc="utf-8", errors="strict"):
            if errors == "strict":
                raise UnicodeDecodeError(enc, b"", 0, 1, "nope")
            return real(self, enc, errors)

    assert server._text_of(Picky(b"ok")) == "ok"


def test_session_changes_skip_unreadable_files_and_mark_binary_ones(tmp_path, monkeypatch):
    cwd = tmp_path / "proj"
    cwd.mkdir()
    gone = cwd / "locked.txt"
    gone.write_text("x", encoding="utf-8")
    img = cwd / "pic.bin"
    img.write_bytes(b"\0\1\2")
    outside = tmp_path / "outside.txt"
    outside.write_text("new", encoding="utf-8")
    real = Path.read_bytes

    def read_bytes(self):
        if self.name == "locked.txt":
            raise PermissionError("locked")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    cps = {1: {str(gone): b"old", str(img): b"text before", str(outside): None}}
    rows = {r["path"]: r for r in server.session_changes(cps, cwd)}
    assert "locked.txt" not in rows
    assert rows["pic.bin"]["binary"] and rows["pic.bin"]["diff"] == ""
    assert str(outside).replace("\\", "/") in rows  # outside the project: its full path


def test_user_name_is_empty_when_the_os_cannot_tell(monkeypatch):
    import getpass

    def boom():
        raise KeyError("no passwd entry")

    monkeypatch.setattr(getpass, "getuser", boom)
    assert server._user_name() == ""


def test_quiet_server_drops_disconnects_but_reports_other_errors(monkeypatch):
    srv = server.QuietHTTPServer.__new__(server.QuietHTTPServer)
    reported = []
    monkeypatch.setattr(server.LocalThreadingHTTPServer, "handle_error",
                        lambda self, req, addr: reported.append(addr))
    for exc, expect in ((ConnectionResetError(), []), (ValueError("bug"), [("1.2.3.4", 5)])):
        reported.clear()
        try:
            raise exc
        except Exception:  # noqa: BLE001
            srv.handle_error(None, ("1.2.3.4", 5))
        assert reported == expect


# -- PR panel ------------------------------------------------------------------------------------------------------


class FakeAPI:
    def __init__(self, token=None, pulls=None, broken=False):
        self.pulls = pulls if pulls is not None else []
        self.broken = broken
        self.got = []

    def get(self, path, **params):
        self.got.append((path, params))
        if self.broken:
            raise OSError("offline")
        if path.endswith("/pulls"):
            return self.pulls
        return {"head": {"sha": "abc123"}}


@pytest.fixture
def github(monkeypatch):
    from alice import prwatch
    from alice.tools import github as gh

    fake = SimpleNamespace(api=FakeAPI(), token_error=None, origin="o/r", branch="feat", root="/repo",
                           watched=[], calls=[], live_error=None, rerun=["lint"])

    def token(cfg):
        if fake.token_error:
            raise ToolError(fake.token_error)
        return "t"

    def origin(cwd):
        if fake.origin is None:
            raise ToolError("not a git repository")
        return fake.origin

    def live(api, repo, number, cache=True):
        if fake.live_error:
            raise RuntimeError(fake.live_error)
        return {"state": "open"}

    monkeypatch.setattr(gh, "github_token", token)
    monkeypatch.setattr(gh, "GitHubAPI", lambda tok: fake.api)
    monkeypatch.setattr(gh, "origin_repo", origin)
    monkeypatch.setattr(gh, "current_branch", lambda cwd: fake.branch)
    monkeypatch.setattr(gh, "repo_root", lambda cwd: fake.root)
    monkeypatch.setattr(gh, "rerun_failed", lambda api, repo, sha: fake.calls.append(("rerun", sha)) or fake.rerun)
    monkeypatch.setattr(prwatch, "load", lambda: fake.watched)
    monkeypatch.setattr(prwatch, "live_status", live)
    monkeypatch.setattr(prwatch, "watch", lambda repo, n, local, session="": fake.calls.append(
        ("watch", repo, n, local)) or "watching")
    monkeypatch.setattr(prwatch, "unwatch", lambda repo, n: fake.calls.append(("unwatch", repo, n)) or "stopped")
    monkeypatch.setattr(prwatch, "set_flag", lambda repo, n, flag, value: flag in prwatch.FLAGS)
    return fake


def _watch(repo="o/r", number=5):
    from alice import prwatch

    return SimpleNamespace(repo=repo, number=number, status="open", history=[], session="", finished=False,
                           **{f: False for f in prwatch.FLAGS})


def test_pr_panel_without_a_token_lists_watches_without_live_status(state, github):
    github.token_error = "no GitHub token"
    github.watched = [_watch()]
    out = state.pr_panel()
    assert out["ok"] is False and out["error"] == "no GitHub token" and out["suggest"] is None
    assert out["watching"][0]["number"] == 5 and "state" not in out["watching"][0]


def test_pr_panel_shows_one_broken_pr_and_suggests_the_branch_pr(state, github):
    github.watched = [_watch(number=5)]
    github.live_error = "404"
    github.api.pulls = [{"number": 9, "title": "Feat", "html_url": "https://github.com/o/r/pull/9"}]
    out = state.pr_panel(force=True)
    assert out["watching"][0]["error"] == "404"
    assert out["suggest"] == {"repo": "o/r", "number": 9, "title": "Feat", "url": "https://github.com/o/r/pull/9",
                              "head": "feat"}
    assert github.api.got[-1] == ("/repos/o/r/pulls", {"head": "o:feat", "state": "open"})


def test_pr_panel_does_not_suggest_a_pr_already_watched_or_without_a_repo(state, github):
    github.watched = [_watch(number=9)]
    github.api.pulls = [{"number": 9, "title": "Feat", "html_url": "u"}]
    assert state.pr_panel()["suggest"] is None
    github.api.broken = True
    assert state.pr_panel()["suggest"] is None  # offline: the panel still opens


def test_pr_endpoints(app, github):
    state, client = app
    assert client.get("/api/prs").json()["ok"] is True
    r = client.post("/api/prs/watch", json={"repo": "o/r", "number": 5}).json()
    assert r == {"ok": True, "note": "watching"} and github.calls[-1] == ("watch", "o/r", 5, "/repo")
    github.origin = None  # not in a git repository: watched without a local path
    client.post("/api/prs/watch", json={"repo": "o/r", "number": 6})
    assert github.calls[-1] == ("watch", "o/r", 6, "")
    assert client.post("/api/prs/unwatch", json={"repo": "o/r", "number": 5}).json()["note"] == "stopped"
    r = client.post("/api/prs/flag", json={"repo": "o/r", "number": 5, "flag": "auto_merge", "value": True})
    assert r.status_code == 400  # auto-merge needs the confirmation tick
    r = client.post("/api/prs/flag", json={"repo": "o/r", "number": 5, "flag": "auto_merge", "value": True,
                                          "confirmed": True})
    assert r.json() == {"ok": True, "note": "saved"}  # was the Turkish "kaydedildi" in an English interface
    assert client.post("/api/prs/flag", json={"repo": "o/r", "number": 5, "flag": "nope"}).status_code == 404
    assert client.post("/api/prs/rerun", json={"repo": "o/r", "number": 5}).json()["note"] == "restarted: lint"
    assert ("rerun", "abc123") in github.calls
    github.rerun = []
    assert client.post("/api/prs/rerun", json={"repo": "o/r", "number": 5}).json()["note"] == "no failed jobs"
    assert client.post("/api/prs/other", json={"repo": "o/r", "number": 5}).status_code == 404
    github.token_error = "no GitHub token"
    r = client.post("/api/prs/rerun", json={"repo": "o/r", "number": 5})
    assert r.json() == {"ok": False, "error": "no GitHub token"}


def test_pr_flag_note_follows_the_interface_language(app, github):
    from alice import i18n

    state, client = app
    try:
        i18n.set_language("tr")
        r = client.post("/api/prs/flag", json={"repo": "o/r", "number": 5, "flag": "auto_merge", "value": False})
        assert r.json()["note"] == "kaydedildi"
    finally:
        i18n.set_language(None)


# -- built-in browser ------------------------------------------------------------------------------------------


class FakeBrowser:
    def __init__(self):
        self.calls = []
        self.on = True
        self.fail = None

    def running(self):
        return self.on

    def _do(self, *call):
        if self.fail:
            raise self.fail
        self.calls.append(call)

    def tabs(self):
        return [{"id": "t1", "title": "Home", "url": "https://example.com", "extra": 1}]

    def current(self):
        return {"id": "t1"}

    def frame(self, q, w, h):
        if self.fail:
            raise self.fail
        return {"ok": True, "size": [q, w, h]}

    def start(self):
        self._do("start")

    def click(self, x, y, button, count):
        self._do("click", x, y, button, count)

    def scroll(self, x, y, dy):
        self._do("scroll", x, y, dy)

    def type_text(self, text):
        self._do("text", text)

    def key(self, key, mods):
        self._do("key", key, mods)

    def navigate(self, url):
        self._do("navigate", url)

    def history(self, kind):
        self._do(kind)

    def select(self, tid):
        self._do("tab", tid)

    def new_tab(self, url):
        self._do("new_tab", url)

    def close_tab(self, tid):
        self._do("close_tab", tid)

    def stop(self):
        raise RuntimeError("already stopped")


@pytest.fixture
def browser(state, monkeypatch):
    bb = FakeBrowser()
    from alice.app import builtin_browser

    monkeypatch.setattr(builtin_browser, "BuiltinBrowser", lambda: bb)
    return bb


def test_the_built_in_browser_is_made_once_and_shared(state, browser):
    assert state.builtin_browser() is browser and state.builtin_browser() is browser
    # the fixture's shutdown then meets a browser that fails to stop, and goes on


def test_browser_frame_and_tabs(app, browser):
    state, client = app
    assert client.get("/api/browser/tabs").json() == {
        "ok": True, "tabs": [{"id": "t1", "title": "Home", "url": "https://example.com"}], "current": "t1"}
    assert client.get("/api/browser/frame?q=70&w=800&h=600").json()["size"] == [70, 800, 600]
    assert client.get("/api/browser/frame").json()["size"] == [60, 0, 0]
    browser.fail = OSError("devtools closed")
    assert client.get("/api/browser/frame").json() == {"ok": False, "error": "devtools closed"}
    browser.on = False
    assert client.get("/api/browser/tabs").json()["idle"] is True


@pytest.mark.parametrize("query", ["q=abc", "w=1.5", "h=wide"])
def test_browser_frame_with_a_bad_size_is_400_not_a_server_error(app, browser, query):
    state, client = app
    r = client.get(f"/api/browser/frame?{query}")
    assert r.status_code == 400 and r.json()["ok"] is False  # was a 500 with a traceback in app.log


@pytest.mark.parametrize("body, call", [
    ({"type": "start"}, ("start",)),
    ({"type": "click", "x": 10, "y": "20"}, ("click", 10.0, 20.0, "left", 1)),
    ({"type": "click", "x": 1, "y": 2, "button": "right", "count": 2}, ("click", 1.0, 2.0, "right", 2)),
    ({"type": "scroll", "dy": -120}, ("scroll", 0.0, 0.0, -120.0)),
    ({"type": "text", "text": "hi"}, ("text", "hi")),
    ({"type": "key", "key": "Enter", "modifiers": 2}, ("key", "Enter", 2)),
    ({"type": "navigate", "url": "https://example.com"}, ("navigate", "https://example.com")),
    ({"type": "back"}, ("back",)),
    ({"type": "reload"}, ("reload",)),
    ({"type": "tab", "id": "t2"}, ("tab", "t2")),
    ({"type": "new_tab"}, ("new_tab", "about:blank")),
    ({"type": "close_tab", "id": "t2"}, ("close_tab", "t2")),
])
def test_browser_input(app, browser, body, call):
    state, client = app
    assert client.post("/api/browser/input", json=body).json() == {"ok": True}
    assert browser.calls == [call]


@pytest.mark.parametrize("body", [
    {"type": "click", "y": 1},  # KeyError
    {"type": "click", "x": "left", "y": 1},  # ValueError
    {"type": "click", "x": None, "y": 1},  # TypeError: was a 500
    {"type": "click", "x": [1], "y": 1},
    {"type": "key", "key": "a", "modifiers": [1]},
])
def test_browser_input_with_bad_values_is_a_short_error(app, browser, body):
    state, client = app
    r = client.post("/api/browser/input", json=body)
    assert r.status_code == 200 and r.json()["ok"] is False and browser.calls == []


def test_browser_input_unknown_or_failing(app, browser):
    from alice.app.builtin_browser import BrowserError

    state, client = app
    assert client.post("/api/browser/input", json={"type": "dance"}).status_code == 400
    browser.fail = BrowserError("no tab")
    assert client.post("/api/browser/input", json={"type": "start"}).json() == {"ok": False, "error": "no tab"}


# -- git branches --------------------------------------------------------------------------------------------------


@pytest.fixture
def branches(monkeypatch):
    from alice.tools import github as gh

    calls = []
    monkeypatch.setattr(gh, "github_token", lambda cfg: "t")
    monkeypatch.setattr(gh, "list_branches", lambda cwd, fetch=False, token="": [f"b{i}" for i in range(80)])

    def switch(cwd, branch, create, token):
        if branch == "bad":
            raise ToolError("no such branch")
        calls.append((branch, create))
        return f"on {branch}"

    monkeypatch.setattr(gh, "switch_branch", switch)
    return calls


def test_git_branches_and_switch(app, branches):
    state, client = app
    q = state.bus.subscribe()
    assert len(client.post("/api/git/branches", json={}).json()["branches"]) == 60
    r = client.post("/api/git/switch", json={"branch": "dev", "create": True}).json()
    assert r["ok"] and r["note"] == "on dev" and branches == [("dev", True)]
    assert any(e.get("type") == "status" for e in iter(lambda: q.get_nowait() if not q.empty() else None, None))
    assert client.post("/api/git/switch", json={"branch": "bad"}).status_code == 400


def test_git_switch_waits_for_background_work(app, branches, monkeypatch):
    state, client = app
    monkeypatch.setattr(state, "running", lambda: ["bg"])
    assert client.post("/api/git/switch", json={"branch": "dev"}).status_code == 409
    assert branches == []


# -- agents panel --------------------------------------------------------------------------------------------------


@pytest.fixture
def agents(monkeypatch):
    from alice import skills, subagents

    calls = []
    subs = {"s1": SimpleNamespace(id="s1")}
    monkeypatch.setattr(subagents, "registry", lambda ctx: subs)
    monkeypatch.setattr(subagents, "stop", lambda sub: calls.append(("stop", sub.id)) or True)

    def resume(ctx, sid, text, background=False):
        if sid not in subs:
            raise ToolError("no such subagent")
        calls.append(("resume", sid, text))
        return subs[sid]

    monkeypatch.setattr(subagents, "resume", resume)
    monkeypatch.setattr(subagents, "snapshots", lambda ctx: [{"id": "s1"}])

    def save(name, desc, prompt, tools, model, max_steps, where, cwd):
        calls.append(("save", name, tools, max_steps, where))
        return SimpleNamespace(name=name)

    monkeypatch.setattr(skills, "save_agent", save)
    monkeypatch.setattr(skills, "delete_agent", lambda name, cwd: calls.append(("delete", name)))
    return calls


def test_agents_view_lists_user_and_project_definitions(state, monkeypatch):
    from alice import skills, subagents
    from alice.config import alice_home

    defs = {
        "mine": SimpleNamespace(name="mine", description="d", prompt="p", tools=["read_file"], model="", max_steps=10,
                                path=alice_home() / "agents" / "mine.md"),
        "repo": SimpleNamespace(name="repo", description="d", prompt="p", tools=[], model="", max_steps=40,
                                path=state.ctx.cwd / ".alice" / "agents" / "repo.md"),
        "builtin": SimpleNamespace(name="builtin", description="d", prompt="p", tools=[], model="", max_steps=40,
                                   path=None),
    }
    monkeypatch.setattr(skills, "load_agents", lambda cwd: defs)
    monkeypatch.setattr(subagents, "snapshots", lambda ctx: [])
    out = state.subagents_view()
    where = {d["name"]: d["where"] for d in out["defs"]}
    assert where == {"mine": "user", "repo": "project", "builtin": "project"}
    assert out["subs"] == [] and out["cwd"] == str(state.ctx.cwd)


def test_agents_actions(app, agents):
    state, client = app
    assert client.get("/api/subagents").status_code == 200
    assert client.post("/api/subagents/stop", json={"id": "s1"}).json() == {"ok": True}
    assert client.post("/api/subagents/stop", json={"id": "zz"}).status_code == 404
    assert client.post("/api/subagents/send", json={"id": "s1", "text": "  "}).status_code == 400
    r = client.post("/api/subagents/send", json={"id": "s1", "text": "go on"}).json()
    assert r["ok"] and r["note"] == "s1 is continuing; its result comes to the chat when it finishes"
    r = client.post("/api/subagents/send", json={"id": "zz", "text": "go on"})
    assert r.status_code == 400 and r.json()["error"] == "no such subagent"
    r = client.post("/api/agents/save", json={"name": "rev", "tools": ["read_file", 3]}).json()
    assert r == {"ok": True, "note": "rev saved"}  # was "rev kaydedildi" in an English interface
    assert ("save", "rev", ["read_file", "3"], 40, "user") in agents
    assert client.post("/api/agents/delete", json={"name": "rev"}).json()["note"] == "deleted"
    assert client.post("/api/agents/other", json={}).status_code == 404


@pytest.mark.parametrize("steps", [[1], {"n": 1}, "many"])
def test_saving_an_agent_with_a_broken_step_limit_is_400(app, agents, steps):
    state, client = app
    r = client.post("/api/agents/save", json={"name": "rev", "max_steps": steps})
    assert r.status_code == 400 and r.json()["ok"] is False  # a list used to give a 500


# -- buddy and kairos ----------------------------------------------------------------------------------------------


def test_buddy_view_and_actions(app, monkeypatch):
    from alice import buddy

    state, client = app
    monkeypatch.setattr(buddy, "view", lambda cfg, router=None: {"name": "Pip", "router": router is not None})
    monkeypatch.setattr(buddy, "act", lambda action, value: f"{action}:{value}")
    assert client.get("/api/buddy").json() == {"name": "Pip", "router": True}
    assert client.post("/api/buddy", json={"action": "rename", "value": "Bo"}).json() == {
        "ok": True, "text": "rename:Bo", "buddy": {"name": "Pip", "router": False}}
    assert client.post("/api/buddy", json={"action": "eat"}).json()["ok"] is False


def test_buddy_view_without_a_router(state, monkeypatch):
    from alice import buddy

    monkeypatch.setattr(buddy, "view", lambda cfg, router=None: {"router": router})
    monkeypatch.setattr(AppState, "agent", property(lambda s: SimpleNamespace()))  # an agent without a router
    assert state.buddy_view() == {"router": None}


def test_kairos_view_and_actions(app, monkeypatch):
    from alice import kairos

    state, client = app
    calls = []
    monkeypatch.setattr(kairos, "view", lambda: {"next": 1})
    monkeypatch.setattr(kairos, "is_enabled", lambda cfg: bool(cfg.data.get("kairos", {}).get("enabled")))
    monkeypatch.setattr(kairos, "request_wake", lambda: calls.append("wake"))
    monkeypatch.setattr(kairos, "set_enabled", lambda cfg, on: calls.append(("on", on)))
    assert client.get("/api/kairos").json() == {"next": 1, "enabled": False}
    assert client.post("/api/kairos", json={"action": "wake"}).json()["ok"] and calls == ["wake"]
    assert client.post("/api/kairos", json={"action": "on"}).json() == {"ok": True, "next": 1, "enabled": True}
    assert calls[-1] == ("on", True)
    assert client.post("/api/kairos", json={"action": "nap"}).json()["ok"] is False


# -- reveal, open, client errors and other small endpoints ---------------------------------------------------------


@pytest.fixture
def sent(monkeypatch, tmp_path):
    from alice.tools import meta

    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF")
    monkeypatch.setattr(meta, "SENT_FILES", [str(f)])
    opened = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, *a, **k: opened.append(argv))
    monkeypatch.setattr(server.os, "startfile", lambda p: opened.append(["startfile", p]), raising=False)
    return f, opened


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_reveal_opens_only_files_alice_sent(app, sent, monkeypatch, platform):
    f, opened = sent
    state, client = app
    monkeypatch.setattr(server.sys, "platform", platform)
    assert client.post("/api/reveal", json={"path": str(f)}).json() == {"ok": True}
    assert client.post("/api/reveal", json={"path": str(f), "folder": True}).json() == {"ok": True}
    if platform == "win32":
        assert opened == [["startfile", str(f)], ["explorer", "/select,", str(f)]]
    else:
        tool = "open" if platform == "darwin" else "xdg-open"
        assert opened == [[tool, str(f)], [tool, str(f.parent)]]
    assert client.post("/api/reveal", json={"path": "/etc/passwd"}).status_code == 404


def test_reveal_of_a_deleted_file_or_a_failing_opener(app, sent, monkeypatch):
    f, opened = sent
    state, client = app

    def fail(argv, *a, **k):
        raise FileNotFoundError("xdg-open")

    monkeypatch.setattr(server.sys, "platform", "linux")
    monkeypatch.setattr(subprocess, "Popen", fail)
    r = client.post("/api/reveal", json={"path": str(f)})
    assert r.status_code == 500 and "xdg-open" in r.json()["error"]
    f.unlink()
    assert client.post("/api/reveal", json={"path": str(f)}).status_code == 404


def test_open_only_follows_web_links(app, monkeypatch):
    import webbrowser

    state, client = app
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url))
    assert client.post("/api/open", json={"url": "https://example.com"}).json() == {"ok": True}
    assert client.post("/api/open", json={"url": "file:///etc/passwd"}).status_code == 400
    assert opened == ["https://example.com"]


def test_client_errors_are_logged_and_rotated(app):
    from alice.config import alice_home

    state, client = app
    log = alice_home() / "phone-errors.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("x" * 500_001, encoding="utf-8")
    assert client.post("/api/client_error", json={"text": "TypeError: y is undefined"}).json() == {"ok": True}
    assert log.with_suffix(".log.1").stat().st_size == 500_001
    assert "TypeError: y is undefined" in log.read_text(encoding="utf-8")


def test_a_client_error_that_cannot_be_logged_is_still_ok(app, monkeypatch):
    from alice.config import alice_home

    state, client = app
    (alice_home() / "phone-errors.log").mkdir(parents=True)  # a folder where the log should be
    assert client.post("/api/client_error", json={"text": "x"}).json() == {"ok": True}


def test_watch_data_is_refused_when_the_phone_server_is_off(app):
    state, client = app
    assert client.post("/api/watch", json={"hr": 60}).status_code == 404


def test_project_template_delete(app, monkeypatch):
    from alice import team

    state, client = app
    deleted = []

    def delete(name):
        if name == "missing":
            raise ToolError("no such template")
        deleted.append(name)

    monkeypatch.setattr(team, "delete_template", delete)
    monkeypatch.setattr(team, "list_templates", lambda: [{"name": "review"}])
    assert client.get("/api/project/templates").json() == [{"name": "review"}]
    assert client.post("/api/project/template/delete", json={"name": "review"}).json() == {"ok": True}
    assert client.post("/api/project/template/delete", json={"name": "missing"}).status_code == 400
    assert deleted == ["review"]


def test_project_check_guess(app, monkeypatch, tmp_path):
    from alice import team

    state, client = app
    monkeypatch.setattr(team, "guess_check", lambda path: f"pytest in {path.name}")
    assert client.get("/api/project/check_guess").json() == {"check": f"pytest in {state.ctx.cwd.name}"}
    assert client.get("/api/project/check_guess", params={"cwd": str(tmp_path / "nope")}).json() == {"check": ""}


def test_unknown_post_path_is_404(app):
    state, client = app
    assert client.post("/api/does-not-exist", json={}).status_code == 404


def test_choice_answer_reaches_the_card(app):
    state, client = app
    assert client.post("/api/choice", json={"id": "nope", "answer": "a"}).json() == {"ok": False}


def test_phone_app_download_before_it_exists(app, monkeypatch):
    from alice.app import phone_apk

    state, client = app
    monkeypatch.setattr(phone_apk, "apk_path", lambda: Path("/no/such/ALICE.apk"))
    r = client.get("/api/phone/app.apk")
    assert r.status_code == 404
    assert r.text == "the phone app has not been downloaded yet"  # was untranslated Turkish without accents


# -- panels that hand the request to their own object -------------------------------------------------------------


class Panel:
    """Stands in for the setup, features and tasks panels: records the call, answers ok unless told not to."""

    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def view(self):
        return {"panel": True}

    def scores_view(self):
        return {"scores": []}

    def approvals(self):
        return {"approvals": []}

    def log(self, tid):
        self.calls.append(("log", tid))
        return {"ok": self.ok, "lines": []}

    def action(self, action, d):
        self.calls.append((action, d.get("id")))
        return {"ok": self.ok}


@pytest.mark.parametrize("ok", [True, False])
def test_features_and_tasks_panels(app, ok):
    state, client = app
    state._features, state._tasks, state._setup = Panel(ok), Panel(ok), Panel(ok)
    code = 200 if ok else 400
    assert client.get("/api/features").json() == {"panel": True}
    assert client.get("/api/tasks").json() == {"panel": True}
    assert client.get("/api/tasks/approvals").json() == {"approvals": []}
    assert client.get("/api/models/scores").json() == {"scores": []}
    assert client.get("/api/tasks/log?id=t1").status_code == (200 if ok else 404)
    assert client.post("/api/features/action", json={"action": "install", "id": "f"}).status_code == code
    assert client.post("/api/tasks/action", json={"action": "pause", "id": "t1"}).status_code == code
    assert state._tasks.calls == [("log", "t1"), ("pause", "t1")]
    assert state._features.calls == [("install", "f")]


def test_tools_list_shows_the_first_line_of_each_description(app):
    state, client = app
    rows = client.get("/api/tools").json()
    assert rows and all(set(r) == {"name", "risk", "description"} and "\n" not in r["description"] for r in rows)


def test_remote_screen_apps_and_windows(app, monkeypatch):
    from alice.app import remote

    _, client = app
    shots = []

    def screen(m):
        shots.append(m)
        if m == 2:
            raise OSError("locked")
        return b"jpg"

    monkeypatch.setattr(remote, "screen_jpeg", screen)
    monkeypatch.setattr(remote, "apps", lambda: ["Notes"])
    monkeypatch.setattr(remote, "windows", lambda: [{"title": "w"}])
    r = client.get("/api/remote/screen")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"jpg", "image/jpeg")
    assert client.get("/api/remote/screen?m=2").status_code == 503
    assert shots == [1, 2]
    assert client.get("/api/remote/apps").json() == {"apps": ["Notes"]}
    assert client.get("/api/remote/windows").json() == {"windows": [{"title": "w"}]}


def test_call_audio_with_a_broken_position_starts_from_the_beginning(app):
    state, client = app
    asked = []

    class Calls:
        def audio(self, cid, n):
            asked.append((cid, n))
            return b"RIFF" if cid == "c1" else None

    state._calls = Calls()
    r = client.get("/api/call/audio?id=c1&n=abc")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"RIFF", "audio/wav")
    assert client.get("/api/call/audio?id=gone").status_code == 404
    assert asked == [("c1", 0), ("gone", 0)]


def test_sessions_list_uses_titles_from_the_meta_file(app, monkeypatch):
    from alice import session as sess

    _, client = app
    monkeypatch.setattr(sess, "list_sessions", lambda n: [("s1", "/w", "first prompt"), ("s2", "/w", "other")])
    monkeypatch.setattr(sess, "load_meta", lambda: {"s1": {"auto_title": "Auto", "pinned": True},
                                                    "s2": {"auto_title": "Auto2", "title": "Mine"}})
    rows = {r["id"]: r for r in client.get("/api/sessions").json()}
    assert rows["s1"]["title"] == "Auto" and rows["s1"]["pinned"] is True
    assert rows["s1"]["updated"] == 0  # no session file: the time is unknown, not an error
    assert (rows["s2"]["title"], rows["s2"]["auto_title"], rows["s2"]["pinned"]) == ("Mine", "Auto2", False)


def test_project_diff_of_an_unknown_project_is_404(app):
    _, client = app
    r = client.get("/api/project/diff?id=nope")
    assert r.status_code == 404 and r.json()["ok"] is False


def test_file_preview_only_shows_files_alice_sent(app, tmp_path, monkeypatch):
    from alice.tools import meta

    _, client = app
    f = tmp_path / "a.txt"
    f.write_text("hello", encoding="utf-8")
    monkeypatch.setattr(meta, "SENT_FILES", {str(f)})
    assert client.get("/api/file_preview", params={"path": str(f)}).json()["ok"] is True
    assert client.get("/api/file_preview", params={"path": str(tmp_path / "b.txt")}).json()["ok"] is False


def test_static_file_not_in_the_list_is_404(app):
    _, client = app
    assert client.get("/static/../server.py").status_code == 404
    assert client.get("/static/nope.js").status_code == 404


def test_phone_manifest_needs_the_token(app):
    state, client = app
    bare = httpx.Client(base_url=str(client.base_url), timeout=10)
    try:
        assert bare.get("/m.webmanifest").status_code in (401, 403)
        r = bare.get("/m.webmanifest", params={"t": state.token})
        assert r.status_code == 200 and r.json()["start_url"] == f"/m?t={state.token}"
    finally:
        bare.close()


# -- POST endpoints that hand the request on ------------------------------------------------------------------------


def test_keys_and_providers_endpoints(app, monkeypatch):
    state, client = app
    seen = []
    monkeypatch.setattr(AppState, "add_key", lambda self, base, value: seen.append(("add", base)) or {"ok": base == "b"})
    monkeypatch.setattr(AppState, "set_key_strategy", lambda self, s: seen.append(("strategy", s)) or {"ok": True})
    monkeypatch.setattr(AppState, "add_provider", lambda self, d: seen.append(("provider", d["name"])) or {"ok": True})
    monkeypatch.setattr(AppState, "remove_provider", lambda self, n: seen.append(("remove", n)) or {"ok": True})
    assert client.post("/api/keys/add", json={"base": "b", "value": "v"}).status_code == 200
    assert client.post("/api/keys/add", json={"base": "x", "value": "v"}).status_code == 400
    assert client.post("/api/keys/strategy", json={"strategy": "round_robin"}).json() == {"ok": True}
    assert client.post("/api/providers/add", json={"name": "p"}).json() == {"ok": True}
    assert client.post("/api/providers/remove", json={"name": "p"}).json() == {"ok": True}
    assert seen == [("add", "b"), ("add", "x"), ("strategy", "round_robin"), ("provider", "p"), ("remove", "p")]


def test_cliproxy_install_and_login_cancel(app, monkeypatch):
    from alice.app import cliproxy, cliproxy_setup

    _, client = app
    monkeypatch.setattr(cliproxy_setup, "install_async", lambda: {"ok": True, "started": True})
    monkeypatch.setattr(cliproxy, "cancel_login", lambda st: {"ok": st == "s1"})
    assert client.post("/api/cliproxy/install", json={}).json() == {"ok": True, "started": True}
    assert client.post("/api/cliproxy/login/cancel", json={"state": "s1"}).json() == {"ok": True}


def test_transcribe_failure_is_502(app, monkeypatch):
    from alice.voice.stt import STTError

    _, client = app

    def fail(self, data, name):
        raise STTError("no speech model")

    monkeypatch.setattr(AppState, "transcribe", fail)
    r = client.post("/api/transcribe", json={"audio": "aGk=", "mime": "audio/ogg"})
    assert r.status_code == 502 and r.json()["error"] == "no speech model"
    assert client.post("/api/transcribe", json={"audio": "@@@"}).status_code == 502  # not base64


def test_work_on_the_chat_waits_while_it_is_busy(app, monkeypatch):
    state, client = app
    monkeypatch.setattr(type(state.chat), "busy", property(lambda self: True))
    for path in ("/api/cwd", "/api/compact", "/api/rewind", "/api/changes/revert", "/api/github/open"):
        assert client.post(path, json={}).status_code == 409


def test_open_github_error_is_400(app, monkeypatch):
    _, client = app

    def fail(self, repo, branch=""):
        raise ToolError("no such repo")

    monkeypatch.setattr(AppState, "open_github", fail)
    r = client.post("/api/github/open", json={"repo": "x/y"})
    assert r.status_code == 400 and r.json()["error"] == "no such repo"


@pytest.mark.parametrize("compacted", [True, False])
def test_compact_saves_the_chat_only_when_something_was_archived(app, monkeypatch, compacted):
    state, client = app
    saved = []
    monkeypatch.setattr(state.agent, "compact", lambda: compacted)
    monkeypatch.setattr(state.chat, "save", lambda: saved.append(1))
    assert client.post("/api/compact", json={}).json()["ok"] is compacted
    assert saved == ([1] if compacted else [])


def test_unknown_thinking_level_is_400(app):
    _, client = app
    r = client.post("/api/thinking", json={"level": "galaxy"})
    assert r.status_code == 400 and "galaxy" not in r.json()["error"]


# -- chats on disk --------------------------------------------------------------------------------------------------


def test_deleting_a_chat_reads_list_content_and_forgets_it_in_memory(state, monkeypatch):
    from alice import session as sess

    msgs = [{"role": "system", "content": ""},
            {"role": "user", "content": [{"type": "text", "text": "find the bug"}]},
            {"role": "user", "content": "look", "_steer": True},
            {"role": "user", "content": "   "}]
    sess.save("del-me-1", msgs, state.ctx.cwd)
    asked = []
    monkeypatch.setattr(state.agent, "memory",
                        SimpleNamespace(forget_session=lambda *a: asked.append(a) or {"episodes": 1, "summaries": 0}),
                        raising=False)
    assert state.delete_session("del-me-1") == {"ok": True, "forgot": {"episodes": 1, "summaries": 0}}
    sid, users, start, end = asked[0]
    assert sid == "del-me-1" and users == ["find the bug"]
    assert end - start == pytest.approx(7 * 86400)  # no start time saved: a week back
    assert not (sess.sessions_dir() / "del-me-1.json").exists()


def test_deleting_an_unreadable_chat_still_deletes_it_when_memory_fails(state, monkeypatch):
    from alice import session as sess

    f = sess.sessions_dir() / "del-me-2.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("{not json", encoding="utf-8")

    def boom(*a):
        raise RuntimeError("db locked")

    monkeypatch.setattr(state.agent, "memory", SimpleNamespace(forget_session=boom), raising=False)
    assert state.delete_session("del-me-2") == {"ok": True, "forgot": {"episodes": 0, "summaries": 0}}
    assert not f.exists()
    assert state.delete_session("") == {"ok": True}
    assert state.delete_session("../x") == {"ok": True}


def test_chat_for_refuses_a_bad_id_and_a_full_background(state, monkeypatch):
    assert state.chat_for("../../etc") is None
    assert state.chat_for(state.chat.sid) is state.chat
    monkeypatch.setattr(AppState, "running", lambda self: ["a", "b", "c"])
    assert state.chat_for("brand-new-chat") is None


def test_history_of_a_chat_that_is_not_anywhere_is_empty(state):
    assert state.history_for("no-such-chat") == []
    assert state.history_for("bad id!") == []


def test_resume_needs_an_id_and_a_saved_chat(state):
    assert state.resume("") is False
    assert state.resume(state.chat.sid) is True
    assert state.resume("never-saved-1") is False


# -- memory panel actions -------------------------------------------------------------------------------------------


class FakeBook:
    def __init__(self, root, full=False):
        self.root, self.full, self.saved, self.restored = root, full, [], []

    def save(self, name, description, type_, body, title="", source=""):
        from alice.memdir import MemoryFull

        if self.full:
            raise MemoryFull("memory is full")
        self.saved.append((name, description, type_, body))

    def restore(self, backup):
        if backup == "bad":
            raise ValueError("no such backup")
        self.restored.append(backup)
        return 3


class FakeMemory:
    def __init__(self, full=False):
        self.notes, self.other = FakeBook("/notes", full), FakeBook("/project")
        self.edits = self.bumps = 0

    def mark_user_edit(self):
        self.edits += 1

    def _bump(self):
        self.bumps += 1

    def dream(self, force, cwd):
        raise RuntimeError("no model")

    def find_note(self, key, cwd):
        if key != "k1":
            return None, None
        return self.notes, SimpleNamespace(name="k1", description="d", type="fact", body="old body", title="T")

    def all_books(self):
        return [self.notes, self.other]

    def done_followup(self, i):
        return {"id": i} if i == 1 else None

    def forget_summary(self, i):
        return i == 2

    def forget_episode(self, i):
        return i == 3


@pytest.fixture
def mem(state, monkeypatch):
    m = FakeMemory()
    monkeypatch.setattr(state.agent, "memory", m, raising=False)
    return m


def test_memory_actions_when_memory_is_off(state, monkeypatch):
    monkeypatch.setattr(state.agent, "memory", None, raising=False)
    assert state.memory_action("tidy", {})["ok"] is False


def test_memory_tidy_without_a_model_says_why(state, mem):
    r = state.memory_action("dream", {})
    assert r["ok"] is False and "no model" in r["error"] and mem.edits == 1


def test_memory_saves_the_instructions_file(state, mem):
    from alice.config import alice_home

    assert state.memory_action("save_instructions", {"text": "Answer briefly."}) == {"ok": True}
    assert (alice_home() / "instructions.md").read_text(encoding="utf-8") == "Answer briefly."


def test_memory_note_save_keeps_the_body_when_none_is_sent(state, mem):
    assert state.memory_action("save", {"key": "missing"})["ok"] is False
    assert state.memory_action("save", {})["ok"] is False
    assert state.memory_action("save", {"key": "k1", "description": "new"}) == {"ok": True}
    assert mem.notes.saved == [("k1", "new", "fact", "old body")] and mem.bumps == 1


def test_memory_note_save_when_memory_is_full(state, monkeypatch):
    m = FakeMemory(full=True)
    monkeypatch.setattr(state.agent, "memory", m, raising=False)
    assert state.memory_action("save", {"key": "k1", "body": "x"}) == {"ok": False, "error": "memory is full"}


def test_memory_restore_picks_the_book_by_its_folder(state, mem):
    assert state.memory_action("restore", {"root": "/project", "backup": "b1"}) == {"ok": True, "count": 3}
    assert mem.other.restored == ["b1"] and mem.notes.restored == []
    assert state.memory_action("restore", {"backup": "bad"}) == {"ok": False, "error": "no such backup"}


@pytest.mark.parametrize("action, good", [("done", 1), ("forget_summary", 2), ("forget_episode", 3)])
def test_memory_id_actions(state, mem, action, good):
    assert state.memory_action(action, {"id": good}) == {"ok": True}
    assert state.memory_action(action, {"id": 99}) == {"ok": False}
    assert state.memory_action(action, {"id": "abc"}) == {"ok": False}
    assert state.memory_action(action, {"id": None}) == {"ok": False}


# -- project actions ------------------------------------------------------------------------------------------------


class FakeTeam:
    def __init__(self, active=False):
        self.id, self.title, self.members, self.done = "p1", "Site", {"dev": object()}, []
        self.councils, self._active, self._save_lock = ["plan"], active, threading.Lock()
        self.deleted = False
        self._path = None

    def __getattr__(self, name):  # every other team call is recorded
        def call(*a, **k):
            self.done.append((name, a))
            return {"save_template": {"name": "tpl"}, "user_vote": "yes", "revert": ["a", "b"],
                    "add_member": SimpleNamespace(name="qa"), "send": "sent", "review_member": "ok"}.get(name)
        return call

    def active(self):
        return self._active

    def timeline_view(self):
        return [{"at": 1}]

    def path(self):
        return self._path


@pytest.fixture
def team(state, tmp_path):
    t = FakeTeam()
    t._path = tmp_path / "p1.json"
    t._path.write_text("{}", encoding="utf-8")
    state._teams()["p1"] = t
    return t


def test_project_actions_reach_the_team(state, team):
    from alice.team import USER

    act = state.project_action
    assert act("p1", "stop", "dev") and act("p1", "stop")
    with pytest.raises(ToolError):
        act("p1", "stop", "ghost")
    assert act("p1", "send", "", "hi") == "sent"
    assert act("p1", "save_template") == "template saved: tpl"
    assert act("p1", "vote", "q1", "yes", {"note": "why"}).endswith("yes")
    assert act("p1", "restart", "dev") == "dev started over"
    assert act("p1", "revert", "dev") == "2 files reverted"
    assert act("p1", "add", agent={"name": "qa"}) == "qa added"
    with pytest.raises(ToolError):
        act("p1", "explode")
    assert ("send", (USER, "all", "hi")) in team.done and ("save_template", ("Site",)) in team.done
    assert ("restart", ("dev",)) in team.done


def test_deleting_a_running_project_is_refused_and_a_stopped_one_goes(state, team):
    team._active = True
    with pytest.raises(ToolError):
        state.project_action("p1", "delete")
    team._active = False
    state.ctx.state["team"] = team
    assert state.project_action("p1", "delete") == "deleted"
    assert team.deleted and not team._path.exists() and "p1" not in state._teams() and "team" not in state.ctx.state


@pytest.mark.parametrize("member, key", [("__council", "council_list"), ("__timeline", "timeline")])
def test_project_detail_panels(state, team, monkeypatch, member, key):
    from alice import site

    team.snapshot = lambda: {"id": "p1"}
    team.log = []
    monkeypatch.setattr(site, "find_entry", lambda cwd: "")
    team.cwd = state.ctx.cwd
    assert state.project_detail("p1", member)[key]


def test_creating_a_project_with_too_many_agents_is_refused(state):
    with pytest.raises(ToolError):
        state.create_project({"goal": "x", "agents": [{"name": str(i)} for i in range(9)]})


# -- turns, side questions and background delivery -----------------------------------------------------------------


def _events(q, until, timeout=10.0):
    import time as _t

    got, end = [], _t.monotonic() + timeout
    while _t.monotonic() < end:
        try:
            e = q.get(timeout=0.1)
        except queue.Empty:
            continue
        got.append(e)
        if until(e):
            return got
    raise AssertionError(f"no matching event in {got}")


def test_a_failing_side_question_says_why_without_touching_the_work(state, monkeypatch):
    q = state.bus.subscribe()

    def fail(*a, **k):
        raise RuntimeError("quota")

    monkeypatch.setattr(type(state.chat.agent.router), "chat", fail)
    state._side_question(state.chat, "what is left?")
    ev = _events(q, lambda e: e.get("type") == "btw" and not e.get("pending"))
    assert ev[-1]["a"] == "could not answer: quota"


def test_deliver_retries_while_the_chat_finishes_and_gives_up_on_other_errors(state, monkeypatch):
    replies = [(False, "the chat is running"), (True, None), (False, "no such chat")]
    monkeypatch.setattr(AppState, "send", lambda self, text, sid="", background=False: replies.pop(0))
    assert state.deliver("s1", "done") == ""
    assert state.deliver("s1", "done") == "no such chat"
    assert replies == []


def test_a_custom_command_shows_what_the_user_typed(state):
    q = state.bus.subscribe()
    state._start_turn(state.chat, "/fix", "Fix the failing test in this repo.", [])
    _events(q, lambda e: e.get("type") == "busy" and e.get("value") is False)
    user = [m for m in state.agent.messages if m.get("role") == "user"]
    assert user[-1]["_display"] == "/fix" and "failing test" in str(user[-1]["content"])


def test_an_unexpected_error_in_a_turn_is_shown_and_the_chat_stays_usable(state, monkeypatch):
    q = state.bus.subscribe()

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(state.agent, "run_turn", boom)
    monkeypatch.setattr(state.chat, "save", lambda: (_ for _ in ()).throw(OSError("read-only")))
    state._start_turn(state.chat, "hi", "hi", [])
    ev = _events(q, lambda e: e.get("type") == "busy" and e.get("value") is False)
    assert any(e.get("type") == "info" and "disk on fire" in e.get("text", "") for e in ev)


def test_transcribe_builds_the_speech_model_once(state, monkeypatch):
    from alice.voice import stt

    made = []

    class STT:
        def transcribe_file(self, data, name):
            return f"{len(data)} bytes from {name}"

    monkeypatch.setattr(stt, "make_stt", lambda cfg: made.append(cfg) or STT())
    assert state.transcribe(b"abc", "speech.webm") == "3 bytes from speech.webm"
    assert state.transcribe(b"", "speech.ogg") == "0 bytes from speech.ogg"
    assert len(made) == 1


def test_changing_folder_when_the_last_folder_cannot_be_remembered(state, monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(server, "alice_home", lambda: blocker / "home")
    target = tmp_path / "proj"
    target.mkdir()
    state.set_cwd(target)
    assert state.ctx.cwd == target


def test_rewind_when_the_chat_cannot_be_saved(state, monkeypatch):
    monkeypatch.setattr(state.agent, "rewind", lambda mi: ("hello", 2))
    monkeypatch.setattr(state.chat, "save", lambda: (_ for _ in ()).throw(OSError("read-only")))
    assert state.rewind(3) == {"text": "hello", "restored": 2}
