"""ALICE's own day cards reach the model as her earlier turns (#984): the brief, the Tool of the day and the limit card
are drawn from feed.json, and a reply to one used to reach a model that had never written it."""
from __future__ import annotations

import queue
import time

import pytest

from alice import work
from alice.app.server import AppState, card_notes, display_history
from tests.conftest import FakeProvider, make_config

BRIEF = {"title": "Good morning, Hayat", "lead": "Two tasks wait for a look.",
         "items": [{"title": "Review the report", "body": "It is ready in Tasks."}], "foot": "Have a good day."}


@pytest.fixture
def state(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    st.prov = prov
    yield st
    st.shutdown()


def _turn(state, text):
    q = state.bus.subscribe()
    state._start_turn(state.chat, text, text, [])
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            e = q.get(timeout=0.2)
        except queue.Empty:
            continue
        if e.get("type") == "busy" and e.get("value") is False:
            return
    raise AssertionError("the turn did not end")


def _sent(state, text):
    """The assistant turns of the chat call that carried the user's text (a background call, like a chat title, can
    come after it)."""
    call = next(c for c in reversed(state.prov.calls)
                if any(m.get("role") == "user" and str(m.get("content") or "").startswith(text) for m in c["messages"]))
    return [m for m in call["messages"] if m.get("role") == "assistant"]


def test_the_morning_brief_is_in_what_the_model_reads_before_the_users_reply(state):
    _turn(state, "hi")
    card = work.add_card(state.chat.sid, len(state.agent.messages), "brief", BRIEF)
    _turn(state, "which task?")
    said = [m["content"] for m in _sent(state, "which task?")]
    brief = next(t for t in said if "morning brief" in t)
    assert "Two tasks wait for a look." in brief and "- Review the report: It is ready in Tasks." in brief
    # her note comes right before the user's reply, and only once
    i = next(i for i, m in enumerate(state.agent.messages) if m.get("_card_note") == card["id"])
    assert state.agent.messages[i + 1]["content"].startswith("which task?")
    _turn(state, "thanks")
    assert sum(1 for m in state.agent.messages if m.get("_card_note") == card["id"]) == 1


def test_a_choice_pressed_on_a_card_reaches_the_model_before_and_after_it_was_told(state):
    sid = state.chat.sid
    tool = work.add_card(sid, 1, "tool", {"title": "Schedules", "body": "ALICE can run things on a timer."})
    work.answer_card(tool["id"], "Not now")
    _turn(state, "hi")
    note = next(m for m in state.agent.messages if m.get("_card_note") == tool["id"])
    assert "Tool of the day" in note["content"] and "The user's choice on this card: Not now" in note["content"]
    brief = work.add_card(sid, len(state.agent.messages), "brief", BRIEF)
    _turn(state, "ok")
    work.answer_card(brief["id"], "Open Tasks")
    _turn(state, "done")
    answers = [m["content"] for m in state.agent.messages if m.get("_card_answer") == brief["id"]]
    assert answers == ["(The user answered my morning brief card: Open Tasks)"]
    # the tool card's choice was told with the card, not a second time
    assert sum(1 for m in state.agent.messages if m.get("_card_answer") == tool["id"]) == 1


def test_the_drawn_chat_shows_each_card_once_and_the_rewind_points_still_fit(state):
    _turn(state, "hi")
    card = work.add_card(state.chat.sid, len(state.agent.messages), "brief", BRIEF)
    _turn(state, "which task?")
    items = display_history(state.agent.messages, cards=work.feed_for(state.chat.sid))
    assert [it["card"]["id"] for it in items if it["type"] == "card"] == [card["id"]]
    assert not any("morning brief" in str(it.get("text")) for it in items)
    reply = next(it for it in items if it["type"] == "user" and it["text"] == "which task?")
    assert state.agent.messages[reply["mi"]]["content"].startswith("which task?")
    # rewinding that reply keeps the card's note: it is not told again on the next turn
    state.agent.rewind(reply["mi"])
    _turn(state, "which one again?")
    assert sum(1 for m in state.agent.messages if m.get("_card_note") == card["id"]) == 1


def test_card_notes_skip_old_and_unknown_cards_and_tell_the_limit_card():
    now = time.time()
    cards = [{"id": "a", "kind": "brief", "ts": now - 3 * 86400, **BRIEF},
             {"id": "b", "kind": "mystery", "ts": now},
             {"id": "c", "kind": "resume", "ts": now, "at": now + 600, "answer": "Cancelled"},
             {"id": "d", "kind": "tool", "ts": now, "title": "", "body": ""}]
    notes = card_notes([], cards, now)
    assert [n["_card_note"] for n in notes] == ["c"]
    assert "usage limit" in notes[0]["content"] and "The user's choice on this card: Cancelled" in notes[0]["content"]
    assert card_notes(notes, cards, now) == []


def test_a_broken_feed_does_not_stop_the_turn(state, monkeypatch):
    monkeypatch.setattr(work, "feed_for", lambda sid: (_ for _ in ()).throw(OSError("disk")))
    _turn(state, "hi")
    assert state.agent.messages[-1]["content"] == "ok"
