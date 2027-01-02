"""ALICE Live's own chat (#1546, #1547, #1552, #1561): what the bar sends runs in a chat of its own, with a small
system prompt and tool core, out of the chat list; the bar draws only that chat and can show its history."""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest

from alice import session as sess
from alice.agent import Agent
from alice.app import live
from alice.app.server import AppServer, AppState
from alice.modes.policy import current_mode
from alice.permissions import Permissions
from alice.prompts import build_live_prompt, build_system_prompt
from alice.providers.router import Router
from alice.tools import ToolContext, all_tools
from alice.tools.groups import CORE, LIVE_CORE, LIVE_PRELOAD, LoadTools
from tests.conftest import FakeProvider, make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8") + (STATIC / "live-view.js").read_text(encoding="utf-8")


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda model, messages, tools, **kw: "done")
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    base = srv.url.split("/?")[0]
    client = httpx.Client(base_url=base, headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, prov
    srv.stop()


def wait_idle(chat, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if not chat.busy:
            return
        time.sleep(0.05)
    raise AssertionError("the chat kept working")


# ------------------------------------------------------------------------------------------------ the chat
def test_the_bar_runs_in_lives_own_chat_not_the_one_in_front(app):
    state, client, prov = app
    front = state.chat
    # not "open YouTube": that needs no model, and it opened the computer's own browser (#1967)
    r = client.post("/api/send", json={"text": "tell me a joke", "sid": sess.LIVE_SID}).json()
    assert r["ok"], r
    chat = state.live
    assert chat is not None and chat is not front and chat.sid == sess.LIVE_SID
    wait_idle(chat)
    assert not [m for m in front.agent.messages[1:] if m.get("role") == "user"]  # nothing landed in front (#1546)
    assert any("tell me a joke" in str(m.get("content")) for m in chat.agent.messages if m.get("role") == "user")
    assert state.find_chat(sess.LIVE_SID) is chat and state.chat_for(sess.LIVE_SID) is chat
    # it stays open between turns, unlike a background chat
    assert state.live is chat and sess.LIVE_SID not in state.background


def test_lives_chat_has_its_own_small_prompt_and_tools(app):
    state, _client, _prov = app
    chat = state.live_chat()
    assert chat.agent.profile == "live" and chat.live
    system = chat.agent.messages[0]["content"]
    assert system.startswith(build_live_prompt(chat.ctx.cwd, state.cfg)[:200])
    assert "ALICE Live" in system and "Claude Code" not in system
    assert not chat.agent.kasa  # no vault context added to each spoken command


def test_lives_chat_stays_out_of_the_chat_list_and_is_never_the_latest(app):
    state, client, _prov = app
    state.live_chat().save()
    assert (sess.sessions_dir() / f"{sess.LIVE_SID}.json").exists()
    ids = [i for i, _c, _t in sess.list_sessions(60)]
    assert sess.LIVE_SID not in ids
    loaded = sess.load()
    assert loaded is None or loaded[0] != sess.LIVE_SID
    assert sess.load(sess.LIVE_SID)[0] == sess.LIVE_SID  # by its id it still opens
    assert sess.LIVE_SID not in [r["id"] for r in client.get("/api/sessions").json()]
    assert state.resume(sess.LIVE_SID) is False and state.chat.sid != sess.LIVE_SID  # never opened in front


def test_the_bars_mode_is_lives_own_and_kept(app):
    state, client, _prov = app
    r = client.post("/api/live/mode", json={"mode": "guide"}).json()
    assert r["ok"] and r["mode"] == "guide" and r["sid"] == sess.LIVE_SID
    assert current_mode(state.live.ctx) == "guide"
    assert current_mode(state.chat.ctx) == "drive"  # the chat in front keeps its own
    assert sess.load_meta()[sess.LIVE_SID]["live_mode"] == "guide"
    # a new start of the app: Live's chat comes back in the mode chosen last
    state.live = None
    assert current_mode(state.live_chat().ctx) == "guide"


def test_reading_the_state_does_not_start_lives_chat(app):
    state, client, _prov = app
    snap = client.get("/api/live/state").json()
    assert snap["sid"] == sess.LIVE_SID and snap["busy"] is False and snap["step"] == ""
    assert state.live is None  # the phone reads it every two seconds; the chat starts with the first request


def test_stop_and_clear_reach_lives_chat(app):
    state, client, _prov = app
    client.post("/api/send", json={"text": "hello", "sid": sess.LIVE_SID})
    wait_idle(state.live)
    assert client.post("/api/stop", json={"sid": sess.LIVE_SID}).json()["ok"]
    r = client.post("/api/clear", json={"sid": sess.LIVE_SID}).json()
    assert r["ok"] and r["sid"] == sess.LIVE_SID
    assert state.live.agent.messages[1:] == []
    assert client.get("/api/history", params={"sid": sess.LIVE_SID}).json() == []


def test_lives_history_is_its_own(app):
    state, client, _prov = app
    client.post("/api/send", json={"text": "play some music", "sid": sess.LIVE_SID})
    wait_idle(state.live)
    items = client.get("/api/history", params={"sid": sess.LIVE_SID, "brief": "1"}).json()
    assert [it["text"] for it in items if it["type"] == "user"][0].startswith("play some music")
    assert any(it["type"] == "assistant" for it in items)
    front = client.get("/api/history").json()
    assert not any("play some music" in str(it.get("text")) for it in front)


# ------------------------------------------------------------------------------------------------ the agent
def live_agent(cfg):
    ctx = ToolContext(cwd=Path.home(), config=cfg, router=None)
    agent = Agent(cfg, Router(cfg), all_tools(), ctx, Permissions("auto"), system_prompt=build_live_prompt(ctx.cwd, cfg))
    agent.profile = "live"
    ctx.state["agent"] = agent
    agent.sync_catalog()
    return agent


def test_live_sends_a_small_core_with_short_definitions():
    cfg = make_config({"brain": ["a:m"]})
    agent = live_agent(cfg)
    names = {s["function"]["name"] for s in agent._specs()}
    assert names <= set(LIVE_CORE | LIVE_PRELOAD) | {"youtube"}
    assert LIVE_CORE <= names and "read_file" not in names and "run_command" not in names
    # the other core tools are listed, so ALICE knows them
    system = agent.messages[0]["content"]
    assert "- core (" in system and "read_file" in system and "run_command" in system


def test_live_turn_is_far_smaller_than_the_main_chats():
    """#1552: a short Live turn was ~18K tokens of prompt; the target is under ~6K (about 24K characters)."""
    cfg = make_config({"brain": ["a:m"]})
    agent = live_agent(cfg)
    agent._enable_groups_for("youtube'u aç")
    size = len(agent.messages[0]["content"]) + len(json.dumps(agent._specs()))
    assert size < 24000, size
    main = Agent(cfg, Router(cfg), all_tools(), ToolContext(cwd=Path.home(), config=cfg, router=None),
                 Permissions("auto"), system_prompt=build_system_prompt(Path.home(), config=cfg))
    main.sync_catalog()
    main._enable_groups_for("youtube'u aç")
    assert size * 2 < len(main.messages[0]["content"]) + len(json.dumps(main._specs()))


def test_a_hidden_core_tool_opens_by_name_or_with_load_tools():
    cfg = make_config({"brain": ["a:m"]})
    agent = live_agent(cfg)
    LoadTools().run(agent.ctx, "read_file")
    assert "read_file" in {s["function"]["name"] for s in agent._specs()}
    agent2 = live_agent(cfg)
    agent2._autoload("run_command")  # called by name, it joins the list
    assert "run_command" in {s["function"]["name"] for s in agent2._specs()}
    agent3 = live_agent(cfg)
    LoadTools().run(agent3.ctx, "core")
    assert set(CORE) <= {s["function"]["name"] for s in agent3._specs()}


def test_the_main_chat_keeps_its_whole_core():
    cfg = make_config({"brain": ["a:m"]})
    agent = Agent(cfg, Router(cfg), all_tools(), ToolContext(cwd=Path.home(), config=cfg, router=None),
                  Permissions("auto"), system_prompt="x")
    assert set(CORE) <= {s["function"]["name"] for s in agent._specs()}


def test_live_prompt_keeps_the_users_live_instructions():
    cfg = make_config({"brain": ["a:m"]})
    cfg.data.setdefault("live", {})["instructions"] = "Always use Firefox."
    assert "Always use Firefox." in build_live_prompt(Path.home(), cfg)


# ------------------------------------------------------------------------------------------------ the page
def test_the_bar_sends_to_and_draws_only_lives_chat():
    assert 'session: "alice-live"' in JS
    assert 'const body = { text, sid: live.session };' in JS and 'api("/api/send", body)' in JS
    assert '"/api/stop", { sid: live.session }' in JS
    assert 'ev.type !== "live" && ev.sid !== live.session' in JS
    assert '"/api/state"' not in JS  # the chat in front is never read (#1547)


def test_the_phone_card_talks_to_lives_chat():
    dm = (STATIC / "dm.js").read_text(encoding="utf-8")
    card = dm[dm.index("function dmLiveCard"):dm.index("function dmLiveWhy")]
    assert '"/api/send", { text, sid }' in card and '"/api/stop", { sid:' in card


def test_the_bar_is_no_chat_and_starts_over_from_its_menu():
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    assert 'id="hist' not in html and "/api/history" not in JS
    assert '_("New conversation"), "", newConversation)' in JS and '"/api/clear", { sid: live.session }' in JS


def test_live_state_names_lives_chat_without_a_front_chat_step():
    from types import SimpleNamespace

    st = SimpleNamespace(cfg=SimpleNamespace(data={}), ctx=SimpleNamespace(state={}), agent=SimpleNamespace(busy=True),
                         _queued=True, live=None, ui=SimpleNamespace(activity={"kind": "tool", "text": "x"}))
    snap = live.live_state(st)
    assert snap["sid"] == sess.LIVE_SID and snap["busy"] is False and snap["step"] == ""
