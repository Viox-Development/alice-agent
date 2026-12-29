"""The last AppState and request-handler paths of alice/app/server.py that no other test reaches: saving and switching
chats when the disk or the model fails, detached sessions at their limit, the startup switches, the workflow, call,
assistant and key actions, the update loop and the raw request parsing.

Everything outside the app (models, sessions on disk, threads that restart ALICE, the network) is faked.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from types import SimpleNamespace

import pytest

from alice import session as sess
from alice.app import server
from alice.app.server import AppServer, AppState, Chat
from alice.tools.base import ToolError
from tests.conftest import FakeProvider, make_config


def _state(workdir, **agent):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, **agent)
    prov = FakeProvider("a", lambda *a, **k: "ok")
    return AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)


@pytest.fixture
def state(workdir):
    st = _state(workdir)
    yield st
    st.shutdown()


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


# -- Chat ------------------------------------------------------------------------------------------------------


def test_checkpoints_that_cant_be_written_are_tried_again_on_the_next_save(state, monkeypatch):
    def full(sid, cps):
        raise OSError("disk full")

    monkeypatch.setattr(sess, "save_checkpoints", full)
    state.chat.agent.checkpoints = {0: {"a.txt": b"x"}}
    state.chat.save()
    assert state.chat._ckpt_sig == (0, 0)  # not marked as saved, so the next save writes them


def test_a_saved_chat_whose_extra_data_is_broken_still_opens(state, monkeypatch):
    def broken(sid):
        raise ValueError("bad json")

    monkeypatch.setattr(sess, "load_extra", broken)
    chat = Chat(state, state.ctx.cwd, "auto", sid="saved-chat-1", messages=[{"role": "user", "content": "hi"}])
    try:
        assert chat.agent.messages[-1]["content"] == "hi"
    finally:
        chat.close(wait=2)


def test_the_title_is_made_once_and_a_failure_is_ignored(state, monkeypatch):
    calls = []
    done = threading.Event()

    def ensure_title(router, sid, msgs):
        calls.append(sid)
        done.set()
        raise RuntimeError("model down")

    monkeypatch.setattr(sess, "ensure_title", ensure_title)
    monkeypatch.setattr(state.router, "_real_clients", True, raising=False)
    state.chat._title_once()
    assert done.wait(5)
    state.chat._title_once()  # already titled: no second thread
    time.sleep(0.1)
    assert calls == [state.chat.sid]


def test_a_job_that_raises_is_logged_and_the_chat_thread_keeps_working(state, monkeypatch):
    logged = []
    monkeypatch.setattr(server, "log_error", lambda *a, **k: logged.append(1))
    state.chat.run(lambda: 1 / 0, wait=5)
    ran = []
    state.chat.run(lambda: ran.append(1), wait=5)
    assert logged == [1] and ran == [1]


# -- detached sessions -----------------------------------------------------------------------------------------


def test_no_detached_session_starts_when_the_background_is_full(state):
    state.MAX_BACKGROUND = 0
    sid, err = state.ctx.state["sessions"].start("do it", "Job", fork=False)
    assert sid == "" and "limit of 0 background chats" in err


def test_a_detached_session_that_cant_be_sent_reports_why(state, monkeypatch):
    def no_disk(*a, **k):
        raise OSError("read-only")

    monkeypatch.setattr(sess, "set_meta", no_disk)
    monkeypatch.setattr(state, "send", lambda text, sid="", **k: (False, None))
    sid, err = state.ctx.state["sessions"].start("do it", "Job", fork=False)
    assert sid == "" and err == "could not start the session"


def test_a_message_to_a_linked_session_reports_a_send_failure(state, monkeypatch):
    api = state.ctx.state["sessions"]
    state.ctx.state["linked_sessions"] = ["linked-1"]
    monkeypatch.setattr(state, "send", lambda text, sid="", **k: (False, ""))
    assert api.message("linked-1", "hi") == "could not send"
    monkeypatch.setattr(state, "send", lambda text, sid="", **k: (True, None))
    assert api.message("linked-1", "hi") == ""


# -- startup switches ------------------------------------------------------------------------------------------


def test_the_pinned_main_model_is_restored_at_startup(workdir):
    st = _state(workdir, pinned_brain="a:m")
    try:
        assert st.router.role_overrides["brain"] == ["a:m"]
    finally:
        st.shutdown()


def test_quota_warning_and_proxy_start_can_be_turned_off_or_fail_quietly(state, monkeypatch):
    from alice.app import cliproxy

    started = []
    monkeypatch.setattr(cliproxy, "start_in_background", lambda **k: started.append(k))
    state.cfg.data["cliproxy"] = {"quota_warn": False, "auto_start": False}
    state._quota_watch = None
    state._watch_quota()
    state._start_cliproxy()
    assert state._quota_watch is None and started == []
    state.cfg.data["cliproxy"] = "not a table"  # a hand-edited config: neither may stop ALICE
    state._watch_quota()
    state._start_cliproxy()
    assert started == []


def test_mcp_tools_reach_the_background_chats_too(state, monkeypatch):
    from alice.tools.base import Tool

    class McpTool(Tool):
        name = "mcp_x"
        description = "x"
        parameters = {"type": "object", "properties": {}}

        def run(self, ctx, **kw):
            return "x"

    bg = state.chat_for("background-1")

    def attach(agent, ctx, emit):
        agent.tools["mcp_x"] = McpTool()

    monkeypatch.setattr(server, "attach_mcp", attach)
    state._attach_mcp()
    assert "mcp_x" in bg.agent.tools and any(t.name == "mcp_x" for t in state.tools)


def test_the_foreground_shortcuts_read_and_write_the_foreground_chat(state):
    assert state.ui is state.chat.ui
    state._queued = True
    assert state.chat.queued is True
    state._queued = False


# -- history, switching and stopping ---------------------------------------------------------------------------


def test_history_of_a_live_background_chat_comes_from_memory_not_disk(state):
    bg = state.chat_for("background-2")
    bg.agent.messages.append({"role": "user", "content": "still running"})
    rows = state.history_for("background-2")
    assert any("still running" in json.dumps(r) for r in rows)


def test_a_running_chat_is_moved_to_the_background_even_if_it_cant_be_saved(state, monkeypatch):
    state.chat.queued = True
    monkeypatch.setattr(state.chat, "save", lambda: (_ for _ in ()).throw(OSError("disk")))
    assert state._make_room() == ""
    assert state.chat.sid in state.background
    state.chat.queued = False
    # _make_room alone leaves the chat both in front and in the background (the swap that follows it is not called
    # here): the fixture's shutdown would close it twice and wait 10 s on its ended worker.
    del state.background[state.chat.sid]


def test_deleting_a_chat_removes_its_file(state):
    sid = "parts-chat-1"
    sess.sessions_dir().mkdir(parents=True, exist_ok=True)
    msgs = [{"role": "user", "content": [{"type": "text", "text": "remember the blue car"}, "junk"]}]
    (sess.sessions_dir() / f"{sid}.json").write_text(json.dumps({"messages": msgs}), encoding="utf-8")
    assert state.delete_session(sid) == {"ok": True}
    assert not (sess.sessions_dir() / f"{sid}.json").exists()


def test_returning_to_a_background_chat_waits_when_there_is_no_room(state):
    bg = state.chat_for("background-3")
    state.chat.queued = True  # the foreground chat is running and would have to move out
    state.MAX_BACKGROUND = 0
    try:
        assert state.resume("background-3") is False
        assert state.background["background-3"] is bg  # put back where it was
    finally:
        state.chat.queued = False


def test_opening_a_saved_chat_while_the_foreground_runs(state):
    sess.save("saved-chat-2", [{"role": "system", "content": ""}, {"role": "user", "content": "old"}], state.ctx.cwd)
    old = state.chat
    old.queued = True
    state.MAX_BACKGROUND = 0
    assert state.resume("saved-chat-2") is False  # no room to move the running chat out
    state.MAX_BACKGROUND = 3
    assert state.resume("saved-chat-2") is True
    assert state.chat is not old and state.chat.sid == "saved-chat-2" and old.sid in state.background
    old.queued = False


def test_process_actions_on_a_closed_chat_or_a_bad_pid(state, monkeypatch):
    assert state.procs_action("stop", {"sid": "not-open-1"}) == {"ok": False, "error": "this chat is not open"}
    assert state.procs_action("stop", {"pid": "abc"})["ok"] is False  # read as pid 0: not running
    killed = []
    monkeypatch.setattr(server.shell, "kill_tree", lambda pid: killed.append(pid))
    state.ctx.state["fg_jobs"] = {4242: object()}
    assert state.procs_action("stop", {"pid": 4242}) == {"ok": True} and killed == [4242]
    state.ctx.state["fg_jobs"] = {}


def test_abandoning_a_stuck_chat_logs_a_failed_save_and_aborts_its_browser(state, monkeypatch):
    logged, aborted = [], []
    monkeypatch.setattr(server, "log_error", lambda *a, **k: logged.append(1))
    chat = state.chat
    monkeypatch.setattr(chat, "save", lambda: (_ for _ in ()).throw(RuntimeError("disk")))
    chat.ctx.state["browser"] = SimpleNamespace(abort=lambda why: aborted.append(why))
    state._abandon(chat)
    assert logged == [1] and aborted == ["stop"]
    assert chat.abandoned and state.chat is not chat and state.chat.sid == chat.sid


# -- model menu ------------------------------------------------------------------------------------------------


def test_ultracode_prepares_the_providers_model_list_in_the_background(state, monkeypatch):
    asked = threading.Event()
    monkeypatch.setattr(state.router, "_real_clients", True, raising=False)
    monkeypatch.setattr(type(state.router), "_catalog_refs",
                        lambda self, providers: asked.set() if providers == ["a"] else None)
    state.chat.router.role_overrides["brain"] = ["a:m"]
    state.set_ultracode(True)
    assert asked.wait(5) and state.chat.router.ultracode is True


def test_thinking_levels_of_a_claude_style_endpoint_and_of_a_model_that_refused_them(state, monkeypatch):
    from alice.providers import reasoning_caps, thinking

    # "checking" reads the module's running detections: another test in this worker that detects an "a:m" of its own
    # can still be running one (#1493), and this chat must not see it.
    monkeypatch.setattr(reasoning_caps, "_running", {})
    state.chat.router.role_overrides["brain"] = ["a:m"]
    monkeypatch.setattr(state.chat.router.providers_cfg["a"], "kind", "anthropic", raising=False)
    opts = state._thinking_options()
    claude = thinking.static_caps("anthropic", "m")
    assert opts["thinking_levels"] == thinking.legacy_levels(claude)[0]
    assert opts["thinking_modes"] == ["default", "off", "auto"] and opts["effort_when_off"] is True
    monkeypatch.setattr(state.router, "no_thinking", {"a:m"}, raising=False)
    opts = state._thinking_options()
    assert opts["thinking_levels"] == ["default"] and opts["thinking_kind"] == "none"
    assert opts["thinking_modes"] == [] and opts["effort_levels"] == []
    assert "rejected the thinking setting" in opts["thinking_note"] and opts["thinking_checking"] is False


def test_thinking_set_by_hand_and_detected_again(state, monkeypatch):
    """#1227: the menu's "Set by hand" writes [models."ref"] thinking_style; "" goes back to detection."""
    from alice.config import alice_home
    from alice.providers import reasoning_caps

    state.chat.router.role_overrides["brain"] = ["a:m"]
    assert "unknown" in state.set_thinking_style("warp")
    assert state.set_thinking_style("thinking_type") == ""
    opts = state._thinking_options()
    assert opts["thinking_style"] == "thinking_type" and opts["thinking_source"] == "manual"
    assert opts["thinking_modes"] == ["default", "off", "on"]
    assert 'thinking_style = "thinking_type"' in (alice_home() / "config.toml").read_text(encoding="utf-8")
    state.set_thinking_style("")
    assert state._thinking_options()["thinking_style"] == ""
    cleared = []
    monkeypatch.setattr(reasoning_caps, "clear", cleared.append)
    state.chat.router.no_thinking.add("a:m")
    state.detect_thinking_again()
    assert cleared == ["a:m"] and "a:m" not in state.chat.router.no_thinking


def test_model_set_by_hand_context_tools_and_vision(state):
    """#1227: "Set by hand" also covers the context window, tools and vision; Automatic removes the line again."""
    from alice.config import alice_home

    state.chat.router.role_overrides["brain"] = ["a:m"]
    cfg = alice_home() / "config.toml"
    assert "unknown model setting" in state.set_model_settings({"price": 1})
    assert "between 1024" in state.set_model_settings({"context": 12})
    assert "number of tokens" in state.set_model_settings({"context": "lots"})
    assert "true or false" in state.set_model_settings({"vision": "maybe"})
    assert state.set_model_settings({"context": 200_000, "tools": False, "vision": True}) == ""
    info = state._thinking_options()["model_info"]
    assert info["context"] == 200_000 and info["context_source"] == "manual"
    assert info["tools"] is False and info["tools_source"] == "manual"
    assert info["vision_source"] == "manual" and info["set"] == {"context": 200_000, "tools": False, "vision": True}
    assert state.chat.router.context_limit("a:m") == 200_000 and state.chat.router.tools_off("a:m")
    text = cfg.read_text(encoding="utf-8").split('[models."a:m"]')[1]
    assert "context = 200000" in text and "tools = false" in text and "vision = true" in text
    state.chat.router.no_tools.add("a:m")
    assert state.set_model_settings({"context": None, "tools": True, "vision": ""}) == ""
    assert "a:m" not in state.chat.router.no_tools and not state.chat.router.tools_off("a:m")
    text = cfg.read_text(encoding="utf-8").split('[models."a:m"]')[1]
    assert "context =" not in text and "vision =" not in text and "tools = true" in text
    info = state._thinking_options()["model_info"]
    assert info["set"] == {"tools": True} and info["context_source"] != "manual"


def test_remove_config_value_keeps_the_rest_of_the_section():
    from alice.config import alice_home, remove_config_value, set_config_value

    set_config_value('models."a:m"', "context", 4096)
    set_config_value('models."a:m"', "extra", {"x": 1})
    assert remove_config_value('models."a:m"', "context")
    assert not remove_config_value('models."a:m"', "context")
    assert not remove_config_value('models."b:m"', "context")
    text = (alice_home() / "config.toml").read_text(encoding="utf-8")
    section = text.split('[models."a:m"]')[1]
    assert "extra" in section and "context" not in section


# -- workflows -------------------------------------------------------------------------------------------------


def test_workflows_of_a_closed_chat_need_a_valid_id(state):
    assert state.workflows_view("../bad id") == {"runs": []}


def test_workflow_actions_stop_resume_and_their_errors(state, monkeypatch):
    from alice.tools import workflow

    entry = SimpleNamespace()
    monkeypatch.setattr(workflow, "registry", lambda ctx: {"r1": entry})
    monkeypatch.setattr(workflow, "stop", lambda e: True)
    assert state.workflows_action("/api/workflows/stop", {"id": "r1"}) == ({"ok": True}, 200)
    # resume needs the chat open
    monkeypatch.setattr(workflow, "live", lambda run_id, sid: None)
    body, code = state.workflows_action("/api/workflows/resume", {"id": "r1", "sid": "closed-chat-1"})
    assert code == 400 and body["error"] == "open the chat first"
    body, code = state.workflows_action("/api/workflows/resume", {"id": "nope"})
    assert code == 404 and body["error"] == "no such workflow run"

    def broken(ctx, resume_from=""):
        raise ToolError("the script is gone")

    monkeypatch.setattr(workflow, "source_of", broken)
    body, code = state.workflows_action("/api/workflows/resume", {"id": "r1"})
    assert code == 400 and body["error"] == "the script is gone"
    assert state.workflows_action("/api/workflows/other", {"id": "r1"})[1] == 404


# -- connections, assistant and voice --------------------------------------------------------------------------


def test_an_oauth_connection_that_fails_tells_the_user_why(state, monkeypatch):
    from alice.connect import manifest, oauth

    m = SimpleNamespace(name="drive", label="Drive",
                        auth=SimpleNamespace(kind="oauth2", client_id_env="DRIVE_ID", client_secret_env=""))
    monkeypatch.setattr(manifest, "discover", lambda cfg: ({"drive": m}, []))
    monkeypatch.setenv("DRIVE_ID", "client-0000")

    def refuse(auth, name, cid, secret, emit):
        raise oauth.OAuthError("access denied")

    monkeypatch.setattr(oauth, "authorize", refuse)
    q = state.bus.subscribe()
    assert state.connect_auth("drive")["ok"]
    texts = []
    assert _wait(lambda: texts.extend(e.get("text") for e in iter(lambda: q.get_nowait() if q.qsize() else None, None))
                 or "Drive: access denied" in texts)


def test_assistant_actions_trust_rules_and_connect_gmail(state, monkeypatch):
    from alice import permissions
    from alice.tools import gmail

    monkeypatch.setattr(permissions, "trust_project_rules", lambda cwd: True)
    assert state.assistant_action("rules_trust", {}) == {"ok": True}
    assert state.assistant_action("dance", {}) == {"ok": False, "error": "unknown action: dance"}
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-0000")
    infos = []
    levels = []
    monkeypatch.setattr(state.chat.ui, "info", lambda s, level="": (infos.append(s), levels.append(level)))
    accounts = iter([("me@example.com", None), (None, RuntimeError("no browser"))])

    def connect(acc, emit):
        email, err = next(accounts)
        if err:
            raise err
        return email

    monkeypatch.setattr(gmail, "connect", connect)
    assert state.assistant_action("gmail_connect", {"account": "School"}) == {"ok": True, "started": True}
    assert _wait(lambda: infos == ["Gmail connected: school (me@example.com)"])
    state.assistant_action("gmail_connect", {"account": "work"})
    assert _wait(lambda: len(infos) == 2) and infos[1] == "Gmail could not connect (work): no browser"
    assert levels == ["", "err"]  # #1120: the failure says it failed, in any language


def test_a_voice_sample_that_cant_be_made_and_an_unknown_voice(state, monkeypatch):
    from alice.voice import tts

    class Broken:
        def synth(self, text, mood):
            raise tts.TTSError("quota")

    monkeypatch.setattr(tts, "make_cloud", lambda cfg, ref: Broken())
    name = next(iter(tts.ALL_GEMINI_VOICES))
    out = state.voice_preview(name)
    assert out == {"ok": False, "error": "could not make the sample: quota"}
    assert state.set_voice("Nobody") == {"ok": False, "error": "unknown voice: Nobody"}


# -- panels, memory and calls ----------------------------------------------------------------------------------


def test_panels_are_made_once_and_the_core_restart_needs_a_hook(state, monkeypatch):
    for name in ("features", "tasks", "automations"):
        first = getattr(state, name)
        assert getattr(state, name) is first, name  # built on first use, then the same panel every time
    state.restart_hook = None
    assert state._restart_core() is False
    started = threading.Event()
    monkeypatch.setattr(state, "_restart_soon", started.set)
    state.restart_hook = lambda: None
    assert state._restart_core() is True and started.wait(5)


def test_call_actions_answer_and_unknown(state):
    class Mgr:
        def answer(self, cid):
            return {"ok": True, "answered": cid}

    state._calls = Mgr()
    assert state.call_action("answer", {"id": "c1"}) == {"ok": True, "answered": "c1"}
    assert state.call_action("dance", {}) == {"ok": False, "error": "unknown action: dance"}


# -- keys and providers ----------------------------------------------------------------------------------------


@pytest.fixture
def keyed(workdir, monkeypatch):
    monkeypatch.delenv("A_API_KEY", raising=False)
    monkeypatch.delenv("A_API_KEY_2", raising=False)
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]},
                      providers={"a": {"base_url": "http://a", "api_key_env": "A_API_KEY", "custom": True}})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    yield st
    st.shutdown()


def test_keys_bad_values_extra_slots_and_strategy(keyed, monkeypatch):
    from alice.providers.router import Router

    monkeypatch.setattr(Router, "read_lists", lambda *a, **k: None)
    assert keyed.set_key("A_API_KEY", "two\nlines")["ok"] is False
    assert keyed.add_key("GEMINI_API_KEY", "sk-test-0000")["ok"] is False  # not a provider's base key here
    assert keyed.add_key("A_API_KEY", "  ") == {"ok": False, "error": "key is empty"}
    assert keyed.add_key("A_API_KEY", "sk-test-0001") == {"ok": True}  # first key goes to the base name
    out = keyed.add_key("A_API_KEY", "sk-test-0002")
    assert out == {"ok": True, "key": "A_API_KEY_2"}
    pool = SimpleNamespace(strategy="round-robin")
    monkeypatch.setitem(keyed.router._clients, "a", pool)
    assert keyed.set_key_strategy("fill-first") == {"ok": True} and pool.strategy == "fill-first"


def test_a_provider_address_must_be_http(state):
    out = state.add_provider({"name": "lmstudio", "base_url": "ftp://x"})
    assert out["ok"] is False and "http://" in out["error"]


# -- updates and restarts --------------------------------------------------------------------------------------


def test_restarting_shuts_down_quietly_and_uses_the_core_hook_or_a_new_process(state, monkeypatch):
    from alice import updater
    from tests.conftest import patch_sleep

    patch_sleep(monkeypatch, server, lambda s: None)
    state.shutdown = lambda: (_ for _ in ()).throw(RuntimeError("busy"))  # removed below: the fixture shuts down
    hooked, restarted = [], []
    state.restart_hook = lambda: hooked.append(1)
    state._restart_soon()
    assert hooked == [1]
    state.restart_hook = None
    monkeypatch.setattr(updater, "restart", lambda argv, env=None: restarted.append((argv[1:3], env)))
    state._restart_soon()
    del state.shutdown
    assert restarted == [(["-m", "alice"], {"ALICE_RESTARTED": ""})]


def test_the_update_watch_is_off_or_shows_the_first_result_and_survives_a_failed_check(state, monkeypatch):
    from alice import updater
    from tests.conftest import patch_sleep

    monkeypatch.setattr(updater, "settings", lambda cfg: {"mode": "off"})
    state.watch_updates(first=SimpleNamespace(available=True))
    assert state.update is None  # off: not even the first result is kept

    patch_sleep(monkeypatch, server, lambda s: None)
    monkeypatch.setattr(updater, "settings", lambda cfg: {"mode": "notify"})
    checks = []

    def check():
        checks.append(1)
        raise OSError("offline")

    monkeypatch.setattr(state, "check_update", check)
    state._update_waits = (0.01, 0.01)
    q = state.bus.subscribe()
    first = SimpleNamespace(available=True, stale=False, as_dict=lambda: {"available": True})
    state.watch_updates(first=first)
    assert _wait(lambda: len(checks) >= 2)  # the failed check did not end the loop
    state._update_stop.set()
    events = []
    while q.qsize():
        events.append(q.get_nowait())
    assert {"type": "update", "available": True} in events


# -- small AppState paths --------------------------------------------------------------------------------------


def test_context_window_is_zero_when_no_model_is_available(state, monkeypatch):
    from alice.providers.router import Router

    monkeypatch.setattr(Router, "first_available", lambda self, role: (_ for _ in ()).throw(KeyError(role)))
    state.chat.router.role_overrides.pop("brain", None)
    state.chat.router.last_ref.clear()
    assert state.chat.router.model_for("brain") == ""
    assert state._choices(state.chat.router)["ctx_window"] == 0


def test_sending_to_a_new_chat_when_the_background_is_full(state):
    state.MAX_BACKGROUND = 0
    ok, err = state.send("hi", sid="another-chat-1")
    assert ok is False and "limit of 0 background chats" in err


def test_recap_is_empty_when_the_model_fails(state, monkeypatch):
    state.chat.agent.messages += [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                                  {"role": "user", "content": "c"}, {"role": "assistant", "content": "d"}]
    monkeypatch.setattr(type(state.chat.agent.router), "chat",
                        lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert state.recap() == {"text": ""}


# -- request handler -------------------------------------------------------------------------------------------


def _handler(state, headers=None, body=b""):
    import io

    h = object.__new__(server.make_handler(state))
    h.headers = headers or {}
    h.rfile, h.wfile = io.BytesIO(body), io.BytesIO()
    h.request_version, h.requestline, h.command, h.path = "HTTP/1.1", "GET / HTTP/1.1", "GET", "/"
    h.client_address = ("127.0.0.1", 1)
    return h


def test_an_empty_body_reads_as_no_fields(state):
    assert _handler(state, {"Content-Length": "0"})._body() == {}


def test_draining_skips_a_bad_length_and_stops_at_the_end_of_a_short_body(state):
    h = _handler(state, {"Content-Length": "abc"}, b"left")
    h._drain()
    assert h.rfile.read() == b"left"  # not a number: nothing read
    h = _handler(state, {"Content-Length": "100"}, b"short")
    h._drain()  # the client sent less than it announced: stops at the end instead of waiting
    assert h.rfile.read() == b""

    class Gone:
        def read(self, n):
            raise ConnectionResetError

    h = _handler(state, {"Content-Length": "5"})
    h.rfile = Gone()
    h._drain()  # the client went away: nothing to do


def test_preview_of_an_unknown_project_or_an_unreadable_file_is_not_found(state, monkeypatch):
    from alice import site

    h = _handler(state)
    monkeypatch.setattr(state, "get_team", lambda pid: (_ for _ in ()).throw(ToolError("no such project")))
    h._preview(f"/preview/{state.preview_token}/nope/index.html")
    assert h.wfile.getvalue().split(b"\r\n")[0].endswith(b"404 Not Found")

    monkeypatch.setattr(state, "get_team", lambda pid: SimpleNamespace(cwd=state.ctx.cwd))
    gone = SimpleNamespace(read_bytes=lambda: (_ for _ in ()).throw(OSError("deleted")))
    monkeypatch.setattr(site, "safe_path", lambda root, rel: gone)
    h = _handler(state)
    h._preview(f"/preview/{state.preview_token}/p1/index.html")
    assert h.wfile.getvalue().split(b"\r\n")[0].endswith(b"404 Not Found")


def test_a_server_error_to_a_client_that_left_and_a_closed_connection(state, monkeypatch):
    monkeypatch.setattr(server, "log_error", lambda *a, **k: None)
    h = _handler(state)
    h._json = lambda obj, code=200: (_ for _ in ()).throw(BrokenPipeError())
    h._fail()  # nothing to answer, nothing raised
    h = _handler(state)
    h._get = lambda: (_ for _ in ()).throw(ConnectionResetError())
    h.do_GET()
    assert h.wfile.getvalue() == b""


def test_a_pinned_model_is_kept_for_this_run_when_the_config_cant_be_written(state, monkeypatch):
    from alice import config

    srv = AppServer(state, owns_state=False).start()
    try:
        monkeypatch.setattr(config, "set_config_value", lambda *a: (_ for _ in ()).throw(OSError("read-only")))
        conn = http.client.HTTPConnection("127.0.0.1", srv.httpd.server_address[1], timeout=10)
        conn.request("POST", "/api/model", body=json.dumps({"role": "brain", "ref": "a:m", "default": True}),
                     headers={"X-Alice-Token": state.token, "Content-Type": "application/json"})
        res = conn.getresponse()
        assert res.status == 200 and json.loads(res.read())["ok"]
        assert state.cfg.agent["default_model"] == "a:m" and state.router.role_overrides["brain"] == ["a:m"]
    finally:
        srv.stop()
