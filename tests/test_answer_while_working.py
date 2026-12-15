"""ALICE keeps talking while she works, the way Claude Duet's coordinator does: a message written during a job gets an
answer at once (quick reply) and the job takes it into account; a long job in the main chat is handed to a background
task, whose label (title · Working/Finished) sits over ALICE's line about it; a message that needs no words gets an emoji
reaction.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from alice.app.server import QUICK_REPLY_NOTE, display_history, side_history
from alice.tools import sessions as sessions_tool
from alice.tools.base import ToolContext, ToolError
from alice.tools.groups import CORE, select_groups
from alice.tools.react import LOOKING, REACTIONS, React, set_reaction, target_index
from tests.conftest import tool_call
from tests.test_agent import make_agent
from tests.test_app import app, collect  # noqa: F401 - the app fixture


def _wait(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


# ------------------------------------------------------------------------------------------ quick reply (agent)
def test_quick_reply_goes_into_the_turn_with_the_message(workdir):
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        seen.append(json.dumps(messages, ensure_ascii=False))
        if len(seen) == 1:
            assert agent.steer("kaç dosya var?")
            assert agent.note_reply("kaç dosya var?", "Şu an iki dosya görüyorum, bakmaya devam ediyorum.")
            return tool_call("list_dir", {"path": "."})
        return "bitti"

    agent, _, _ = make_agent(script, workdir)
    assert agent.run_turn("klasöre bak") == "bitti"
    steer = [m for m in agent.messages if m.get("_steer")]
    assert len(steer) == 1 and steer[0]["_reply"].startswith("Şu an iki dosya")
    # The working model is told the message was answered, so it doesn't answer it again.
    assert "you already answered them right away" in seen[1] and "Şu an iki dosya" in seen[1]


def test_quick_reply_that_comes_after_the_message_went_in(workdir):
    calls = {"n": 0}

    def script(model, messages, tools, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            agent.steer("dur, README'yi de oku")
            return tool_call("list_dir", {"path": "."})
        if calls["n"] == 2:  # the message is in the history now; the reply arrives late
            assert agent.note_reply("dur, README'yi de oku", "Tamam, README'yi de okuyorum.")
            return tool_call("list_dir", {"path": "."}, cid="c2")
        return "bitti"

    agent, _, _ = make_agent(script, workdir)
    agent.run_turn("klasöre bak")
    steer = next(m for m in agent.messages if m.get("_steer"))
    assert steer["_reply"] == "Tamam, README'yi de okuyorum."
    assert "already answered" in steer["content"] and "[The user wrote this while you were working; take" not in steer["content"]
    assert steer["_display"] == "dur, README'yi de oku"
    assert not agent.note_reply("hiç yazılmadı", "x") and not agent.note_reply("dur, README'yi de oku", "  ")


def test_side_history_drops_the_step_that_is_running():
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "iş"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "function": {"name": "x", "arguments": "{}"}}]}]
    out = side_history(msgs)
    assert out == [{"role": "system", "content": "sys"}, {"role": "user", "content": "iş"}]  # no unanswered tool_calls
    assert out[0] is not msgs[0]


# ------------------------------------------------------------------------------------------ quick reply (app)
def test_message_written_while_working_is_answered_at_once(app):  # noqa: F811
    state, srv, client, prov = app
    release = threading.Event()
    main_calls = {"n": 0}

    def script(model, messages, tools, **kw):
        last = messages[-1].get("content")
        if isinstance(last, str) and last.startswith(QUICK_REPLY_NOTE):
            return "Şu an dosyaları tarıyorum, sonra sorunu yazarım."
        if not tools:  # title, suggestions: not the turn
            return "x"
        main_calls["n"] += 1
        if main_calls["n"] == 1:
            release.wait(10)  # a long step: the user writes meanwhile
            return tool_call("list_dir", {"path": "."})
        return "Bitti: üç dosya var."

    prov.script = script
    assert client.post("/api/send", json={"text": "klasörü incele"}).json()["ok"]
    assert _wait(lambda: state.agent.busy and main_calls["n"] == 1)
    events, t = collect(state, lambda e: e["type"] == "reply")
    assert client.post("/api/send", json={"text": "ne yapıyorsun?"}).json()["ok"]
    t.join()
    assert [e["text"] for e in events if e["type"] == "reply"] == ["Şu an dosyaları tarıyorum, sonra sorunu yazarım."]
    release.set()
    assert _wait(lambda: not state.agent.busy)
    hist = client.get("/api/history").json()
    asked = next(i for i, h in enumerate(hist) if h["type"] == "user" and h["text"] == "ne yapıyorsun?")
    assert hist[asked + 1] == {"type": "assistant", "text": "Şu an dosyaları tarıyorum, sonra sorunu yazarım."}
    assert hist[-1]["text"] == "Bitti: üç dosya var."


def test_quick_replies_can_be_turned_off(app):  # noqa: F811
    state, srv, client, prov = app
    state.cfg.data["agent"]["quick_replies"] = False
    release = threading.Event()

    def script(model, messages, tools, **kw):
        if tools and not release.is_set():
            release.wait(10)
            return tool_call("list_dir", {"path": "."})
        return "bitti"

    prov.script = script
    client.post("/api/send", json={"text": "iş"})
    assert _wait(lambda: state.agent.busy)
    n = len(prov.calls)
    assert client.post("/api/send", json={"text": "soru?"}).json()["ok"]
    time.sleep(0.3)
    assert not [c for c in prov.calls[n:] if str(c["messages"][-1].get("content")).startswith(QUICK_REPLY_NOTE)]
    release.set()
    assert _wait(lambda: not state.agent.busy)


# ------------------------------------------------------------------------------------------ hand-off to a task
class _Sessions:
    pass


def _long_job(workdir, steps: int, **state: Any):
    calls = {"n": 0}

    def script(model, messages, tools, **kw):
        calls["n"] += 1
        return tool_call("list_dir", {"path": "."}, cid=f"c{calls['n']}") if calls["n"] <= steps else "bitti"

    agent, _, _ = make_agent(script, workdir, handoff_after_steps=3)
    agent.ctx.state.update(state)
    agent.run_turn("büyük iş")
    return [m for m in agent.messages if "hand the rest to a background task" in str(m.get("content"))]


def test_long_job_in_the_main_chat_is_told_once_to_go_to_a_task(workdir):
    notes = _long_job(workdir, 6, sessions=_Sessions())
    assert len(notes) == 1 and notes[0]["_nudge"] and "session action=handoff" in notes[0]["content"]


@pytest.mark.parametrize("state", [{}, {"sessions": _Sessions(), "report_to": "parent"}])
def test_no_hand_off_note_outside_the_main_chat(workdir, state):
    # outside the app (no sessions) and inside a task (report_to) the work goes on where it is
    assert not _long_job(workdir, 6, **state)


def test_short_job_gets_no_hand_off_note(workdir):
    assert not _long_job(workdir, 2, sessions=_Sessions())


# ------------------------------------------------------------------------------------------ task label
def test_session_start_result_is_parsed_and_tells_the_model_to_say_one_line():
    from tests.test_session_review_tools import FakeSessions, _ctx

    out = sessions_tool.Session().run(_ctx(__import__("pathlib").Path("."), sessions=FakeSessions()), action="start",
                                      prompt="v0.5.0'ı yayınla", title="Release v0.5.0")
    assert sessions_tool.started(out.text) == ("s1", "Release v0.5.0")
    assert "one short, natural line" in out.text
    assert sessions_tool.started("Separate session started: x") is None and sessions_tool.started("") is None


def _start(cid: str, title: str, sid: str, said: str = "") -> list[dict[str, Any]]:
    return [{"role": "assistant", "content": said, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": "session", "arguments": json.dumps(
            {"action": "start", "title": title, "prompt": "p"})}}]},
            {"role": "tool", "tool_call_id": cid, "content": f"Separate session started: {sid} ('{title}'). It shows "
                                                             "in the sidebar. When it's done ..."}]


def test_history_puts_the_task_label_on_alices_line_about_it():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "yayınla"},
            *_start("c1", "Release v0.5.0", "sid1"),
            {"role": "assistant", "content": "Tamam, şimdi yayınlatıyorum, hazır olunca haber vereceğim."},
            {"role": "user", "content": "bir de PR'ları merge et"},
            *_start("c2", "Merge PRs", "sid2", said="Merge'leri başlatıyorum, bitince yazarım.")]
    items = display_history(msgs)
    said = [it for it in items if it["type"] == "assistant"]
    assert said[0] == {"type": "assistant", "text": "Tamam, şimdi yayınlatıyorum, hazır olunca haber vereceğim.",
                       "task": {"id": "sid1", "title": "Release v0.5.0"}}
    assert said[1]["task"] == {"id": "sid2", "title": "Merge PRs"}


def test_history_shows_a_quick_reply_and_reactions_under_the_message():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": "x", "_display": "ne durumda?", "_steer": True, "_reply": "Yarısı bitti.",
             "_reactions": ["👀"]}]
    items = display_history(msgs)
    assert items[0]["text"] == "ne durumda?" and items[0]["reactions"] == ["👀"]
    assert items[1] == {"type": "assistant", "text": "Yarısı bitti."}


# ------------------------------------------------------------------------------------------ reactions
def test_reaction_set_is_small_and_react_opens_where_no_words_are_needed():
    assert 10 <= len(REACTIONS) <= 20 and LOOKING in REACTIONS and all(REACTIONS.values())
    assert "react" not in CORE  # every request would carry it; it opens on the messages that need no words
    for text in ("tamam teşekkürler", "eline sağlık", "ok", "süper 👍", "bilgin olsun, toplantı 3'te"):
        assert "chat" in select_groups(text), text
    assert "chat" not in select_groups("fix the failing test in parser.py and run pytest")


def test_react_only_ends_the_turn_without_words(workdir):
    agent, provs, ui = make_agent([tool_call("react", {"emoji": "👌", "only": True})], workdir)
    published: list[dict[str, Any]] = []
    agent.ui.publish = published.append  # type: ignore[attr-defined]
    assert agent.run_turn("tamam, teşekkürler") == ""
    user = next(m for m in agent.messages if m.get("role") == "user" and str(m.get("content")).startswith("tamam, teş"))
    assert user["_reactions"] == ["👌"]
    assert len(provs["a"].calls) == 1  # no model call after the reaction
    assert published == [{"type": "reaction", "mi": agent.messages.index(user), "text": "tamam, teşekkürler",
                          "emojis": ["👌"]}]


def test_react_targets_the_users_own_message_and_checks_the_emoji(tmp_path):
    class A:
        messages = [{"role": "user", "content": "selam"}, {"role": "assistant", "content": "a"},
                    {"role": "user", "content": "[Session finished] 'x' (s): ok"},
                    {"role": "user", "content": "[continuation check] go", "_nudge": True}]
        ui = None
        end_turn = False

    ctx = ToolContext(cwd=tmp_path, config=None, state={"agent": A})  # type: ignore[arg-type]
    assert target_index(A.messages) == 0
    assert React().run(ctx, emoji="🎉").text == "Reacted 🎉." and A.messages[0]["_reactions"] == ["🎉"]
    assert not A.end_turn
    with pytest.raises(ToolError, match="use one of"):
        React().run(ctx, emoji="🤡")
    with pytest.raises(ToolError, match="no conversation"):
        React().run(ToolContext(cwd=tmp_path, config=None, state={}), emoji="👍")  # type: ignore[arg-type]
    A.messages = [{"role": "assistant", "content": "a"}]
    with pytest.raises(ToolError, match="no message"):
        React().run(ctx, emoji="👍")


def test_reactions_stay_few_and_come_off():
    msgs = [{"role": "user", "content": "x"}]
    for e in ("👍", "👌", "🎉", "🔥", "👍"):
        set_reaction(msgs, 0, e)
    assert msgs[0]["_reactions"] == ["🎉", "🔥", "👍"]
    for e in ("🎉", "🔥", "👍"):
        set_reaction(msgs, 0, e, remove=True)
    assert "_reactions" not in msgs[0]


def test_looking_comes_off_when_alice_answers(app):  # noqa: F811
    state, srv, client, prov = app
    steps = iter([tool_call("react", {"emoji": "👀"}), tool_call("list_dir", {"path": "."}, cid="c2"),
                  "Baktım: iki dosya var."])
    prov.script = lambda model, messages, tools, **kw: next(steps) if tools else "x"
    events, t = collect(state, lambda e: e["type"] == "reaction" and e["emojis"] == [])
    assert client.post("/api/send", json={"text": "klasöre bak"}).json()["ok"]
    t.join()
    shown = [e["emojis"] for e in events if e["type"] == "reaction"]
    assert shown == [["👀"], []]
    assert _wait(lambda: not state.agent.busy)
    user = next(h for h in client.get("/api/history").json() if h["type"] == "user")
    assert "reactions" not in user
