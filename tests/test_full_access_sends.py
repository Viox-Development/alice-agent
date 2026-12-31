"""Full access (yolo) sends without the safety gate's countdown: in the chat, its tasks and its helpers, by every tool. Everything
else the gate asks about still asks, and so does a send that a limit of the user's stands against. Nothing is really sent."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice import session as sess
from alice import standing
from alice.app.server import FOCUS_NOTE, AppState
from alice.safety import asked
from alice.safety.gate import SafetyGate
from alice.subagents import Options, child_context
from alice.tools.base import ToolContext, ToolError
from tests.conftest import FakeProvider, make_config

SEND = SafetyGate().check("click", label="Gönder")
ENTER = SafetyGate().check("key", keys="enter", label="Message @someone", role="Edit")


class UI:
    def __init__(self):
        self.asked = 0

    def ask_confirm(self, summary, seconds, target):
        self.asked += 1
        return "timeout"


def said(*messages):
    return [{"role": "user", "content": m} if isinstance(m, str) else m for m in messages]


def ctx_in(tmp_path, mode, *messages, ui=None, child=False, **state):
    agent = SimpleNamespace(messages=said(*messages), is_child=child, ui=ui or UI(), permissions=SimpleNamespace(mode=mode))
    return ToolContext(cwd=tmp_path, config=make_config({}), state={"agent": agent, **state})


def passes(ctx, verdict=SEND):
    try:
        asked.must_pass(ctx, verdict, "Someone - Mail")
    except ToolError as e:
        assert "safety gate" in str(e)
        return False
    return True


@pytest.mark.parametrize("verdict", [SEND, ENTER])
@pytest.mark.parametrize("mode, goes", [("yolo", True), ("auto", False), ("ask", False), ("plan", False)])
def test_only_full_access_sends_without_asking(tmp_path, mode, goes, verdict):
    ctx = ctx_in(tmp_path, mode, "Ali'ye geç kaldığımı söyle")
    asked.take_sends()
    assert [passes(ctx, verdict) for _ in range(2)] == [goes, goes]  # not once a turn, as with an order
    assert ctx.state["agent"].ui.asked == (0 if goes else 2)
    assert len(asked.take_sends()) == (2 if goes else 0)  # it is in the action log all the same


@pytest.mark.parametrize("check", [
    {"verb": "click", "label": "Öde"}, {"verb": "click", "label": "Sil"}, {"verb": "click", "label": "Yayınla"},
    {"verb": "click", "label": "Kabul et"}, {"verb": "click", "label": "Quit"}, {"verb": "key", "keys": "alt+f4"},
    {"verb": "key", "keys": "shift+delete"}, {"verb": "type", "label": "Şifre"}, {"verb": "click", "label": "Para gönder"},
    {"verb": "click", "label": "Accept the risk"}, {"verb": "submit", "label": ""},
    {"verb": "click", "label": "Send payment"}, {"verb": "click", "label": "Send $50"}, {"verb": "click", "label": "Gönder ve sil"},
    {"verb": "click", "label": "Send and publish"}])
def test_everything_else_still_asks_in_full_access(tmp_path, check):
    check = dict(check)
    assert not passes(ctx_in(tmp_path, "yolo", "hallet"), SafetyGate().check(check.pop("verb"), **check))


@pytest.mark.parametrize("words, goes", [
    (["bana sormadan gönderme", "Ali'ye yaz"], False),
    (["never send anything without asking me", "write to Bob"], False),
    (["bana sormadan kimseye yazma", "devam"], False),
    (["bana sormadan mesaj gönderme", "tamam artık sorma", "Ali'ye yaz"], True),
    (["bana sormadan gönder"], True),
    (["show me first", "don't ask me before you send"], True),
    (["yaz ama gönderme"], False),
    (["Ali'ye yaz, önce bana göster"], False),
    (["don't send it yet", "make it shorter"], False),
    (["yaz ama gönderme", "tamam gönder", "bir tane daha yaz"], True),
    (["don’t send it yet"], False),
    (["write it but don't email him yet"], False),
    (["never email anyone without asking me", "write to Bob"], False),
    (["just draft a reply to Bob, I'll look at it"], False),
    (["Ali'ye mail taslağı hazırla"], False),
    (["Ali'ye mail taslağı hazırla", "taslağı gönder"], True),
    (["write to Ali but don't send it yet", "shorter", "add the date", "more formal", "fix the greeting", "add my number"], False),
    (["write to Ali but don't send it yet", "send me a summary of it"], False),
    (["Ali'ye yaz ama gönderme", "bana özetini gönder"], False),
    (["Write the reply to Bob without sending it"], False),
    (["Write to Bob, let me check it first"], False),
    (["Ali'ye yaz, ben gönderirim"], False),
    (["bana mesaj atma direkt ona yaz"], True),
    (["mesajı göndermedi hala, bir bak"], True),
    # said in passing: none of these holds a send back
    (["bana bir şey sorma, sorulacak bir şey varsa bana sormadan git ona yaz"], True),
    (["Ona at direkt, bana yazma, hazır olunca"], True),
    (["Hepsini gönder, bir de şu izin işini düzelt, hala soruyor"], True),
])
def test_the_users_limit_holds_in_full_access(tmp_path, words, goes):
    assert passes(ctx_in(tmp_path, "yolo", *words)) is goes


@pytest.mark.parametrize("kind, rule, goes", [
    ("ask_first", "mail someone", False), ("never", "Ali'ye mesaj atma", False), ("never", "push to main", True), ("go_ahead", "send messages", True),
    ("never", "email my boss", False), ("never", "overwrite text files", True), ("never", "koda yorum yazma", True)])
def test_a_standing_rule_about_sending_holds(tmp_path, kind, rule, goes):
    standing.add(kind, rule)
    assert passes(ctx_in(tmp_path, "yolo", "hallet")) is goes


def test_a_one_time_wait_is_over_the_next_day(tmp_path):
    old = {"role": "user", "content": "yaz ama gönderme", "_sent_at": int(time.time()) - 86400}
    assert passes(ctx_in(tmp_path, "yolo", old, "Ali'ye yaz"))
    assert not passes(ctx_in(tmp_path, "yolo", {**old, "content": "bana sormadan gönderme"}, "Ali'ye yaz"))  # a limit is not


@pytest.mark.parametrize("label, where, place, goes", [
    ("Send", "PayPal: Send money - Chrome", "", False), ("Gönder", "", "https://www.papara.com/x", False), ("Send", "MetaMask", "", False),
    ("Send", "", "", False), ("Send BTC", "x", "", False), ("Send Bitcoin", "x", "", False), ("Send", "@someone - Discord", "", True),
    ("Send", "Inbox - Gmail", "https://mail.google.com/mail/u/0/", True)])
def test_a_plain_send_where_money_goes_out_asks(tmp_path, label, where, place, goes):
    ctx = ctx_in(tmp_path, "yolo", "hallet")
    if goes:
        asked.must_pass(ctx, SafetyGate().check("click", label=label), where, place)
    else:
        with pytest.raises(ToolError, match="safety gate"):
            asked.must_pass(ctx, SafetyGate().check("click", label=label), where, place)


def test_rules_that_cannot_be_read_ask(tmp_path, monkeypatch):
    monkeypatch.setattr(standing, "_known", lambda: None)
    assert not passes(ctx_in(tmp_path, "yolo", "hallet"))


# ------------------------------------------------------------------ helpers and tasks
@pytest.mark.parametrize("child_mode, limit, goes", [("yolo", "hallet", True), ("ask", "hallet", False), ("yolo", "bana sormadan gönderme", False)])
def test_a_subagent_has_its_own_mode_and_the_users_limits(tmp_path, child_mode, limit, goes):
    ctx = child_context(ctx_in(tmp_path, "yolo", limit))
    # no pill in a helper's interface: before, it could never send
    ctx.state["agent"] = SimpleNamespace(messages=said("artık sorma, gönder"), is_child=True, ui=object(), permissions=SimpleNamespace(mode=child_mode))
    assert passes(ctx) is goes


@pytest.fixture
def app(workdir, monkeypatch):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    st = AppState(cfg, workdir, "yolo", provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: "ok"))
    monkeypatch.setattr(st, "send", lambda text, sid="", **k: (True, None))
    yield st
    st.shutdown()


def task_of(app, brief="Tell Ali. Don't send anything to Bob.", **opts):
    sid, err = app.chat.ctx.state["sessions"].start(brief, "Job", False, Options(**opts) if opts else None)
    assert sid and not err, err
    chat = app.find_chat(sid)
    assert chat.ctx.state.pop("msg_from") == "brief"
    chat.agent.messages.append({"role": "user", "content": brief, "_from": "brief"})
    return chat


def goes(chat, monkeypatch):
    """With nobody answering the pill, and without waiting for it."""
    monkeypatch.setattr(type(chat.ui), "ask_confirm", lambda self, *a, **k: "timeout")
    return passes(chat.ctx, ENTER)


def test_a_task_sends_as_its_chat_would_now(app, monkeypatch):
    app.chat.agent.messages.append({"role": "user", "content": "Ali'ye haber et"})
    task = task_of(app)
    assert goes(task, monkeypatch)
    app.set_mode("auto")
    assert not goes(task, monkeypatch)


def test_a_task_started_in_a_lower_mode_asks(app, monkeypatch):
    assert not goes(task_of(app, permission_mode="auto"), monkeypatch)


def test_a_limit_from_the_chat_or_the_task_holds_in_the_task(app, monkeypatch):
    task = task_of(app)
    app.chat.agent.messages.append({"role": "user", "content": "bana sormadan gönderme"})
    task.agent.messages.append({"role": "user", "content": f"{FOCUS_NOTE}\nartık sorma, gönder"})  # a model wrote that
    assert not goes(task, monkeypatch)
    app.chat.agent.messages.append({"role": "user", "content": "artık sorma"})
    assert goes(task, monkeypatch)
    task.agent.messages.append({"role": "user", "content": "bana sormadan gönderme"})
    task.agent.messages.append({"role": "user", "content": f"{FOCUS_NOTE}\nartık sorma, gönder"})
    assert not goes(task, monkeypatch)


def test_a_forked_task_knows_its_brief_from_the_users_words(tmp_path):
    copied = [*said("never send without asking me"), {"role": "user", "content": "Tell Ali. Don't send to Bob.", "_from": "brief"}]
    assert not passes(ctx_in(tmp_path, "yolo", *copied, report_to="20261201-090009"))  # the chat it came from is gone
    sess.save("20261201-090009", [{}, *said("hallet")], tmp_path, {})
    assert passes(ctx_in(tmp_path, "yolo", *copied, report_to="20261201-090009"))  # taken back there since; the brief is no limit


def test_the_brief_stays_marked_through_a_turn_and_a_summary(app):
    from alice.agent import BRIEF_MARK, _all_requests

    agent = app.chat.agent
    app.chat.ctx.state["msg_from"] = "brief"
    agent.run_turn("Tell Ali. Don't send to Bob.")
    agent.run_turn("devam")
    mine = [m for m in agent.messages if m.get("role") == "user" and not m.get("_nudge")]
    assert [m.get("_from") for m in mine][:2] == ["brief", None]
    assert _all_requests(mine).startswith(f"- {BRIEF_MARK}Tell Ali")


@pytest.mark.parametrize("saved", [True, False])
def test_a_limit_outlives_the_chat_it_was_set_in(tmp_path, saved):
    if saved:
        sess.save("20261201-090000", [{}, *said("bana sormadan gönderme")], tmp_path, {})
    brief = {"role": "user", "content": "[Put here by the app]\n<user_message>\nbana sormadan gönderme\n</user_message>\ntell Ali", "_display": "tell Ali"}
    assert not passes(ctx_in(tmp_path, "yolo", brief, report_to="20261201-090000"))


# ------------------------------------------------------------------ the tools
@pytest.mark.parametrize("mode, pressed", [("yolo", True), ("auto", False)])
def test_enter_in_a_message_by_the_computer_tool(tmp_path, monkeypatch, mode, pressed):
    from alice.tools import computer, hands

    monkeypatch.setattr(hands, "typing_into", lambda *a: ("Message @someone", "Edit"))
    monkeypatch.setattr(hands, "kept_away", lambda *a, **k: None)
    ctx = ctx_in(tmp_path, mode, "hallet")
    if pressed:
        computer.ask_first(ctx, "key", keys="enter")
    else:
        with pytest.raises(ToolError, match="safety gate"):
            computer.ask_first(ctx, "key", keys="enter")


@pytest.mark.parametrize("mode, label, stops", [("yolo", "Send", False), ("yolo", "Pay now", True), ("auto", "Send", True)])
def test_the_screen_agent(tmp_path, mode, label, stops):
    from alice.reflex.agent import _gate_step

    agent = SimpleNamespace(allow_irreversible=False, decider=None, confirm=lambda *a: "timeout", step_ctx=ctx_in(tmp_path, mode, "hallet"),
                            execution_mode="drive")
    item = SimpleNamespace(label=label, role="Button", context="", bounds=None, id="1")
    got = _gate_step(agent, "click", item, {}, "go", 1, [], SimpleNamespace(title="t", location="l"))
    assert (got is not None) is stops


# ------------------------------------------------------------------ where the user's words can hide
def test_a_message_not_read_yet_holds_the_send(tmp_path, app, monkeypatch):
    ctx = ctx_in(tmp_path, "yolo", "Ali'ye yaz")
    ctx.state["agent"]._user_waiting = lambda: ["dur gönderme"]
    assert not passes(ctx)
    task = task_of(app)
    monkeypatch.setattr(app.chat.agent, "_user_waiting", lambda: ["don't send it yet"])
    assert not goes(task, monkeypatch)


def test_a_task_the_user_typed_is_in_their_words(app, monkeypatch):
    text = "Write to Ali but don't send it, show me first"
    sid, err = app.chat.ctx.state["sessions"].start(text, "Job", False, by_user=True)
    task = app.find_chat(sid)
    assert not err and "msg_from" not in task.ctx.state
    task.agent.messages.append({"role": "user", "content": text})
    assert not goes(task, monkeypatch)


def test_an_accepted_proposal_sends_only_on_the_users_word(app, monkeypatch):
    sid, _err = app.chat.ctx.state["sessions"].start("Reply to Ali and send it", "Job", False, proposed=True)
    task = app.find_chat(sid)
    task.agent.messages.append({"role": "user", "content": "Reply to Ali and send it", "_from": "brief"})
    assert not goes(task, monkeypatch) and sess.load_meta()[sid]["task"]["proposed"] is True
    task.agent.messages.append({"role": "user", "content": "tamam gönder"})
    assert goes(task, monkeypatch)


def summary_of(*messages):
    from alice.agent import EARLIER_HEAD, SUMMARY_HEAD, _all_requests

    return f"{SUMMARY_HEAD}\nwork\n\n{EARLIER_HEAD}\n{_all_requests(said(*messages))}"


@pytest.mark.parametrize("messages", [
    ["never send anything without asking me", *["look at this " * 60] * 20],
    ["a " * 700 + ". Never send anything without asking me. " + "b " * 700]])
def test_a_limit_is_kept_by_a_summary_that_has_no_room(tmp_path, messages):
    assert not passes(ctx_in(tmp_path, "yolo", summary_of(*messages), "write to Bob"))


def test_a_one_time_wait_in_a_summary_ends_too(tmp_path):
    text = summary_of("just draft a reply to Bob")
    for age, sends in ((60, False), (86400, True)):
        kept = {"role": "user", "content": text, "_asked_at": time.time() - age}
        assert passes(ctx_in(tmp_path, "yolo", kept, {"role": "user", "content": "tell Ali", "_sent_at": time.time()})) is sends


def test_a_blocked_brief_leaves_no_mark_on_the_next_message(app, monkeypatch):
    agent = app.chat.agent
    app.chat.ctx.state["msg_from"] = "brief"
    monkeypatch.setattr(agent, "hooks", SimpleNamespace(hooks=[1], has=lambda e: e == "UserPromptSubmit", run=lambda *a: []))
    monkeypatch.setattr("alice.hooks.feedback", lambda res: "no")
    agent.run_turn("the brief")
    assert "msg_from" not in app.chat.ctx.state


def answer_of(text):
    return {"role": "tool", "name": "ask_user", "tool_call_id": "1", "content": f"The user's answer: {text}"}


def test_an_answer_on_a_question_card_counts(tmp_path):
    from alice.agent import EARLIER_HEAD, SUMMARY_HEAD, _all_requests

    assert not passes(ctx_in(tmp_path, "yolo", "write to Ali", answer_of("No, don't send it yet")))
    assert passes(ctx_in(tmp_path, "yolo", "yaz ama gönderme", answer_of("Evet, gönder")))
    assert not passes(ctx_in(tmp_path, "yolo", "write to Ali", {**answer_of("x"), "content": "The user's answer: never send without asking me"}, "devam"))
    kept = f"{SUMMARY_HEAD}\nwork\n\n{EARLIER_HEAD}\n{_all_requests([answer_of('never send without asking me')])}"
    assert not passes(ctx_in(tmp_path, "yolo", kept, "write to Ali"))


def test_an_answer_holds_a_send_in_the_same_step(tmp_path):
    from alice.tools.meta import AskUser

    ctx = ctx_in(tmp_path, "yolo", "write to Ali", ui=type("Ask", (UI,), {"ask_choice": lambda self, *a: "No, don't send it yet"})())
    ctx.state["agent"].fresh_answers = []
    assert "don't send" in AskUser().run(ctx, "Send it?", ["Yes", "No"]).text
    assert not passes(ctx)


def test_what_two_wrote_is_kept_apart_when_it_starts_one_turn(app):
    agent = app.chat.agent
    agent._inbox, agent._steer_notes = [("use a formal tone", []), ("Send it to Ali", [])], {"Send it to Ali": FOCUS_NOTE}
    agent.take_inbox()
    app.chat.ctx.state.update(msg_from="mixed", msg_own=agent.taken_own)
    agent.run_turn("use a formal tone\n\nSend it to Ali")
    assert [w for m in agent.messages for w, _at in asked._said(m)] == ["use a formal tone"]


@pytest.mark.parametrize("mode, order, sends", [("yolo", "continue", False), ("yolo", "tamam gönder", True), ("auto", "devam et", False)])
def test_a_task_opened_from_its_file_is_still_a_task(app, workdir, monkeypatch, mode, order, sends):
    parent, sid = "20261201-080000", "20261201-080001"
    sess.save(parent, [{}, *said("hallet")], workdir, {"permission_mode": mode})
    sess.save(sid, [{}, {"role": "user", "content": "Reply and send it", "_from": "brief"}], workdir, {"permission_mode": "yolo"})
    sess.set_meta(sid, title="Job", task={"parent": parent, "proposed": True, "works": {"confirm_each": True}})
    assert app.resume(sid) and app.chat.agent.permissions.mode == mode
    app.chat.agent.messages.append({"role": "user", "content": order})
    assert goes(app.chat, monkeypatch) is sends
    app.chat.switch_to(sess.new_session_id())  # and nothing of it goes along to another chat
    assert not {"proposed", "confirm_each"} & set(app.chat.ctx.state) and app.chat.agent.permissions.mode == app.new_mode()


def test_a_voice_conversation_asks_as_before(tmp_path):
    """What was just said is written to the chat only afterwards, so a "don't send it" in it could not be seen."""
    from alice.voice.live import LiveUI

    assert not passes(ctx_in(tmp_path, "yolo", "hallet", ui=LiveUI(UI())))
