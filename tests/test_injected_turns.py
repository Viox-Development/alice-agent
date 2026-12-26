"""#1219: a task's result and other system notes go to ALICE only. The model reads them (as user turns, the only role
that can carry them), but the chat never shows them as the user's bubbles: the user sees ALICE's reply. A result that
arrives while the chat works waits for the next turn instead of going in as "the user wrote this while you were
working". Old saved chats are recognized by the reports' heads."""

from __future__ import annotations

import threading
import time

from alice import session as sess
from alice.agent import STEER_HEAD
from alice.app.server import display_history
from tests.conftest import make_config, patch_turn
from tests.test_agent import make_agent

REPORT = "[Session finished] 'Çeviri' (20261217-123618):\nbitti: README çevrildi"


def _wait(cond, secs=10.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def test_injected_kind_by_head():
    for text in (REPORT, "[Oturum bitti] 'x' (s): ok", "[Subagent a1 · tara finished]\nok",
                 "[Workflow w1 · denetim finished]\n3 agents", "[Command pid=12 finished: exit code 0, 4 s]\nmake"):
        assert sess.injected_kind(text) == sess.TASK_RESULT, text
    for text in ("[continuation check] devam", "[devam kontrolü] devam", "[Watch #2] file app.log: /ERR/ seen.",
                 "[PR watch] There is work for o/r PR #3", "[PR takibi] eski"):
        assert sess.injected_kind(text) == sess.SYSTEM_NOTE, text
    for text in ("selam", "[not] benim notum", "", None, ["x"]):
        assert sess.injected_kind(text) == ""


def test_hidden_kind_reads_the_mark_and_old_chats():
    assert sess.hidden_kind({"role": "user", "content": "bir şey", "_kind": "system_note"}) == sess.SYSTEM_NOTE
    assert sess.hidden_kind({"role": "user", "content": "devam", "_nudge": True}) == sess.SYSTEM_NOTE
    # a chat saved before the mark: a report steered into a running turn kept the report as what to show
    old = {"role": "user", "content": f"{STEER_HEAD}\n{REPORT}", "_display": REPORT, "_steer": True}
    assert sess.hidden_kind(old) == sess.TASK_RESULT
    assert sess.hidden_kind({"role": "user", "content": [{"type": "text", "text": REPORT}]}) == sess.TASK_RESULT
    # the user's own message written while ALICE worked stays theirs
    mine = {"role": "user", "content": f"{STEER_HEAD}\nREADME'yi de oku", "_display": "README'yi de oku", "_steer": True}
    assert sess.hidden_kind(mine) == ""


def test_history_never_shows_a_report_as_the_users_message():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": "README'yi çevir"},
            {"role": "assistant", "content": "Tamam, bir göreve verdim."},
            {"role": "user", "content": REPORT + "\n[saat 12:36]", "_display": REPORT, "_kind": "task_result"},
            {"role": "assistant", "content": "Çeviri bitti."},
            {"role": "user", "content": f"{STEER_HEAD}\n[Watch #1] file a.log: /ERR/ seen.",
             "_display": "[Watch #1] file a.log: /ERR/ seen.", "_steer": True},
            {"role": "assistant", "content": "Logda hata var."}]
    items = display_history(msgs)
    assert [it["type"] for it in items] == ["user", "assistant", "report", "assistant", "report", "assistant"]
    assert [it["text"] for it in items if it["type"] == "user"] == ["README'yi çevir"]
    assert items[2] == {"type": "report", "kind": "task_result", "text": REPORT}
    assert items[4]["kind"] == "system_note"


def test_first_prompt_and_recap_skip_reports():
    msgs = [{"role": "user", "content": REPORT, "_kind": "task_result"}, {"role": "user", "content": "asıl istek"}]
    assert sess.first_prompt(msgs) == "asıl istek"
    chat = [{"role": "system", "content": ""}, {"role": "user", "content": "çevir"},
            {"role": "assistant", "content": "göreve verdim"}, {"role": "user", "content": REPORT},
            {"role": "assistant", "content": "bitti"}]
    prompt = sess.recap_prompt(chat)
    assert "Report: [Session finished]" in prompt and "User: [Session finished]" not in prompt


def test_agent_keeps_the_kind_on_the_message(workdir):
    agent, _, _ = make_agent(lambda model, messages, tools, **kw: "Çeviri bitti.", workdir)
    agent.ctx.state["msg_kind"] = sess.TASK_RESULT
    agent.run_turn(REPORT)
    msg = next(m for m in agent.messages if m.get("role") == "user")
    assert msg["_kind"] == sess.TASK_RESULT and "msg_kind" not in agent.ctx.state
    agent.run_turn("teşekkürler")  # the next message is the user's own again
    assert "_kind" not in [m for m in agent.messages if m.get("role") == "user"][-1]


def test_a_result_arriving_while_the_chat_works_waits_for_the_next_turn(monkeypatch, workdir):
    from alice.app.server import AppState

    started, go = threading.Event(), threading.Event()
    turns: list[tuple[str, str]] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        turns.append((prompt, str(self.ctx.state.pop("msg_kind", ""))))
        if prompt == "uzun iş":
            started.set()
            go.wait(10)
        return "ok"

    patch_turn(monkeypatch, workdir, fake_turn)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}, suggestions=False), workdir, "auto",
                     provider_factory=lambda pc: None)
    chat = state.chat
    events: list[dict] = []
    monkeypatch.setattr(chat.ui, "publish", lambda ev: events.append(ev))
    try:
        assert state.send("uzun iş") == (True, None)
        assert started.wait(10)
        assert state.send(REPORT, background=True) == (True, None)
        # not steered into the running turn as the user's words, and not shown as a pending user message
        assert chat.agent.take_inbox() == []
        assert not [e for e in events if e.get("type") == "user" and e.get("text") == REPORT]
        go.set()
        assert _wait(lambda: len(turns) == 2)
        assert turns == [("uzun iş", ""), (REPORT, sess.TASK_RESULT)]
        assert {"type": "report", "kind": sess.TASK_RESULT, "text": REPORT} in events
        assert not [e for e in events if e.get("type") == "user" and e.get("text") == REPORT]
    finally:
        go.set()
        state.shutdown()


def test_an_idle_chat_takes_a_system_note_as_a_hidden_turn(monkeypatch, workdir):
    from alice.app.server import AppState

    turns: list[tuple[str, str]] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        turns.append((prompt, str(self.ctx.state.pop("msg_kind", ""))))
        return "ok"

    patch_turn(monkeypatch, workdir, fake_turn)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}, suggestions=False), workdir, "auto",
                     provider_factory=lambda pc: None)
    events: list[dict] = []
    monkeypatch.setattr(state.chat.ui, "publish", lambda ev: events.append(ev))
    try:
        assert state.send("[PR watch] There is work for o/r PR #3", background=True) == (True, None)
        assert _wait(lambda: len(turns) == 1)
        assert turns[0][1] == sess.SYSTEM_NOTE
        assert not [e for e in events if e.get("type") == "user"]
    finally:
        state.shutdown()


def test_a_step_alice_takes_by_herself_is_not_the_users_message():
    from alice import session as sess
    from alice.agent import _last_request, user_words
    from alice.voice.one_model_bar import _wish, own_step

    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "otel oyununu oyna"}, {"role": "assistant", "content": "Tamam."},
            {"role": "user", "content": own_step('"2048" sekmesine tıkla')}]
    assert sess.hidden_kind(msgs[-1]) == sess.SYSTEM_NOTE
    assert [i["type"] for i in display_history(msgs)].count("user") == 1
    assert user_words(msgs, 5) == ["otel oyununu oyna"] and _last_request(msgs) == "otel oyununu oyna" and _wish(msgs) == "otel oyununu oyna"
