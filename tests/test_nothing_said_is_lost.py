"""Answers and reports that used to get lost: a follow-up without a model, a report for a full house, a cut stream."""

from __future__ import annotations

import pytest

from alice import prompts
from alice.app.server import AppState
from alice.providers.openai_compat import ProviderError
from alice.tools import hands, shell
from alice.tools.base import ToolError
from tests.test_agent import make_agent
from tests.test_app_server_paths import state  # noqa: F401 - fixture
from tests.test_phone_live_stream import page
from tests.test_window_double_send import run


def test_a_follow_up_without_a_model_leaves_the_answer_alone(workdir, monkeypatch):
    from alice.providers.router import AllProvidersFailed
    from tests.test_agent import tool_call

    script = [tool_call("list_dir", {"path": "."}), "Kurulum indirildi, hazır.", '{"unsupported": ["Kurulum indirildi"]}']
    agent, _provs, _ui = make_agent(script, workdir, verify_claims=True)
    real = agent.router.chat

    def chat(role, messages, *a, **k):
        if "no basis" in str(messages[-1].get("content")):
            raise AllProvidersFailed(role, [f"a:m: {ProviderError('unreachable', 'down')}"])
        return real(role, messages, *a, **k)

    monkeypatch.setattr(agent.router, "chat", chat)
    assert agent.run_turn("indir") == "Kurulum indirildi, hazır."
    assert agent.messages[-1]["content"] == "Kurulum indirildi, hazır."
    assert not any(m.get("_hidden") for m in agent.messages)


def test_a_report_waits_for_room_and_for_a_move(state, monkeypatch):  # noqa: F811
    from alice.app import server

    full = f"the limit of {state.MAX_BACKGROUND} background chats is reached; try again when one finishes"
    replies = [(False, full)] * 700 + [(False, "This chat is moving right now.")] * 3 + [(True, None)]
    monkeypatch.setattr(AppState, "send", lambda self, text, sid="", background=False: replies.pop(0))
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    assert state.deliver("s1", "done") == "" and replies == []


def test_a_late_report_does_not_bring_back_a_chat_deleted_before_the_restart(state):  # noqa: F811
    ok, why = state.send("[Session finished]", sid="20260101-000000-gone", background=True)
    assert not ok and why == "this chat was deleted"


def test_an_undelivered_command_report_goes_with_the_next_message(workdir):
    agent, _provs, _ui = make_agent([], workdir)
    agent.ctx.state["session_id"] = "s1"
    shell.undelivered(agent.ctx, "s1", "report", "")
    shell.undelivered(agent.ctx, "other", "report", "no room")
    assert not agent.ctx.state.get("bg_notes")
    shell.undelivered(agent.ctx, "s1", "report", "no room")
    assert agent.ctx.state["bg_notes"] == ["report"]


def test_the_same_project_text_is_read_once(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    assert [p.split("\n", 1)[1] for p in prompts.project_rules(tmp_path)] == ["rules"]
    (tmp_path / "CLAUDE.md").write_text("rules", encoding="utf-8")
    assert len(prompts.project_rules(tmp_path)) == 1
    (tmp_path / "CLAUDE.md").write_text("others", encoding="utf-8")
    assert len(prompts.project_rules(tmp_path)) == 2


def test_a_key_is_not_let_go_early_in_silence():
    with pytest.raises(ToolError, match="60 s at most"):
        hands.read_plan([{"do": "key", "keys": "w", "seconds": 90}], hands.Region(0, 0, 100, 100))


def test_the_quick_bar_shows_an_answer_that_ended_while_it_was_cut_off():
    run("""
    let es, rows = [{ type: "user", text: "q" }, { type: "assistant", text: "the answer" }];
    ctx.EventSource = class { constructor() { es = this; } close() {} };
    ctx.EventSource.CLOSED = 2;
    ctx.fetch = async (path) => ({ json: async () => (path.startsWith("/api/history") ? rows : {}) });
    load("quick.js");
    found["#out"].querySelectorAll = () => [];
    const say = async (ev) => { es.onmessage({ data: JSON.stringify(ev) }); for (let i = 0; i < 5; i++) await flush(); };
    const shown = () => made.filter((n) => n.innerHTML === "the answer").length;
    await say({ type: "status", session: "A" });
    await say({ type: "busy", value: true });
    es.onerror();
    await say({ type: "status", session: "A", busy: false });
    assert.strictEqual(shown(), 1);
    await say({ type: "busy", value: true });
    es.onerror();
    await say({ type: "status", session: "A", busy: false });
    assert.strictEqual(shown(), 1);
    """)


def test_a_call_that_loses_its_live_voice_listens_on():
    page(r"""
      await open();
      p.eval(`window.heard = 0; startCallListening = () => { heard++; CALL.mode = "listening"; };
        playNext = () => { window.played = CALL.queue.shift(); };
        newCall("c1", { state: "active", live: true, mode: "speaking" }); CALL.srcs = [{ stop() {} }];`);
      await say({ type: "call_state", id: "c1", state: "active", live: false });
      eq(p.eval("[CALL.live, CALL.mode, CALL.srcs.length]"), [false, "thinking", 0]);
      await say({ type: "call_audio", id: "c1", turn: 0, n: 1, text: "Go ahead." });
      eq(p.eval("played.text"), "Go ahead.");
      await say({ type: "call_turn_done", id: "c1", turn: 0 });
      eq(p.eval("heard"), 1);
    """)


def test_a_message_written_after_a_restart_joins_the_waiting_draft():
    page(r"""
      await open();
      p.eval(`window.added = []; AliceBackend.outbox = { reserve: async () => 2, add: async (i) => { added.push(i); }, kick() {},
        list: async () => [{ id: "1", draftId: "d-old", text: "a" }] }; S.sid = ""; S.draftId = "";`);
      await write("b"); await p.settle();
      eq(p.eval("added.map((i) => i.draftId)"), ["d-old"]);
    """)


def test_a_project_page_stays_when_it_cannot_be_read_again():
    page(r"""
      await open();
      p.eval(`window.d = { id: "p", title: "T", status: "active", goal: "the goal", members: [], questions: [] };
        api = async (path) => path.startsWith("/api/project?") ? d : { ok: true }; openProject({ id: "p", title: "T" });`);
      await p.settle();
      const text = () => p.eval("STACK.proj[STACK.proj.length - 1].pg.textContent");
      if (!text().includes("the goal")) throw new Error(text());
      p.eval(`d = { ok: false, error: "gone" }; STACK.proj[STACK.proj.length - 1].refresh();`);
      await p.settle();
      if (!text().includes("the goal") || text().includes("gone")) throw new Error(text());
    """)


def _reopened(state, workdir, sid):  # noqa: F811
    from tests.conftest import FakeProvider

    state.shutdown()
    state.shutdown = lambda: None  # the fixture would wait for it a second time
    again = AppState(state.cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: "ok"))
    try:
        return again.chat_for(sid).ctx.state.get("bg_notes")
    finally:
        again.shutdown()


def _talked(chat):
    chat.agent.messages += [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    chat.save()
    return chat.sid


def test_what_alice_has_not_read_yet_outlives_a_restart(state, workdir):  # noqa: F811
    from types import SimpleNamespace

    sid = _talked(state.chat)
    state.chat.ctx.state["bg_notes"] = ["a report"]
    state.chat.later.append("a late one")
    state._on_the_way.append((sid, "one on its way"))
    proc = SimpleNamespace(pid=1, command="npm run dev", notify=True, popen=SimpleNamespace(poll=lambda: None))
    state.chat.ctx.state["bg_procs"] = {1: proc}
    state._keep_unread(state.chat)
    state.chat.ctx.state["bg_procs"] = {}
    state._on_the_way.clear()
    notes = _reopened(state, workdir, sid)
    assert notes[:2] == ["a report", "one on its way"] and "npm run dev" in notes[2] and notes[3] == "a late one"


def test_a_report_that_waited_for_room_is_kept_for_its_closed_chat(state, workdir):  # noqa: F811
    sid = _talked(state.chat)
    state.new_session()
    assert state.chat.sid != sid
    state._on_the_way.append((sid, "done"))
    assert _reopened(state, workdir, sid) == ["done"]


def test_a_note_stays_with_its_chat(state):  # noqa: F811
    from alice import session as sess

    sid = _talked(state.chat)
    state.chat.ctx.state["bg_notes"] = ["for the first chat"]
    state.new_session()
    assert not state.chat.ctx.state.get("bg_notes")
    assert sess.load_extra(sid)["waiting"] == ["for the first chat"]


def test_a_note_is_read_once(state):  # noqa: F811
    from alice import session as sess

    sid = _talked(state.chat)
    state.chat.ctx.state["bg_notes"] = ["the build is done"]
    state.chat.agent.run_turn("and?")
    state.chat.save()
    assert "the build is done" in str(state.chat.agent.messages) and sess.load_extra(sid)["waiting"] == []


@pytest.mark.parametrize("asked,seconds", [("", 15), ("40", 40), ("9999", 15), ("200", 45), ("1", 15), ("x", 15)])
def test_a_phone_in_a_pocket_gets_fewer_signs_of_life(state, monkeypatch, asked, seconds):  # noqa: F811
    from alice.app.server import AppServer

    waits = []

    class Quiet:
        behind = False

        def get(self, timeout):
            waits.append(timeout)
            raise ConnectionResetError

    monkeypatch.setattr(state.bus, "subscribe", Quiet)
    monkeypatch.setattr(state.bus, "unsubscribe", lambda q: None)
    srv = AppServer(state, owns_state=False).start()
    try:
        import httpx

        try:
            httpx.get(srv.url.split("/?")[0] + f"/api/events?every={asked}", headers={"X-Alice-Token": state.token}, timeout=1)
        except httpx.HTTPError:
            pass  # the stream was cut on purpose: only the time it waited matters
    finally:
        srv.stop()
    assert waits == [seconds]
