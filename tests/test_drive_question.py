"""Answering ALICE's own question is not a takeover (#1581), and one step is asked about once (#1612)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.modes import drive, step_confirm
from alice.modes.drive import InjectedInputTag, UserResumed, UserTakeover, UserTakeoverMonitor
from alice.safety import gate, killswitch
from tests.conftest import make_config

BAR, ELSEWHERE = (500.0, 950.0), (300.0, 300.0)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def hand(monkeypatch):
    """The user's hand, on the process's monitor: a simulated clock, no OS listener. Below y=900 is ALICE's bar."""
    clock = Clock()
    m = UserTakeoverMonitor(clock=clock, tag=InjectedInputTag(clock=clock))
    m.listen = lambda: True
    front = {"alice": True}
    m.own_window = lambda at: front["alice"] if at is None else at[1] > 900
    monkeypatch.setattr(drive, "monitor", m)
    monkeypatch.setattr(drive, "_pointer", lambda mon=None: m.anchor or (10.0, 10.0))
    killswitch.global_kill_switch.reset()

    def move(to):
        clock.t += 0.3
        m.mouse(*to)

    def click(at):
        move(at)
        m.click(at=at)
        clock.t += 0.1

    def key(name="enter", alice=True):
        clock.t += 0.3
        front["alice"] = alice
        m.key(name)
        clock.t += 0.1

    yield SimpleNamespace(m=m, clock=clock, move=move, click=click, key=key)
    killswitch.global_kill_switch.reset()


def context(answer, **drive_cfg):
    """answer(): what the user does while the question is open; returns "now" | "cancel" | "timeout"."""

    class UI:
        asked: list[str] = []

        def ask_confirm(self, summary, seconds, target=None):
            type(self).asked = [*self.asked, summary]
            return answer()

    config = make_config({})
    config.data["drive"] = {**config.data.get("drive", {}), **drive_cfg}
    ui = UI()
    return SimpleNamespace(config=config, state={"agent": SimpleNamespace(ui=ui), step_confirm.STATE_KEY: True}), ui


def each_step(ctx):
    assert step_confirm.gate(ctx, "computer", "click", target="Save") is None


def safety(ctx):
    verdict = gate.SafetyGate().check("click", label="Gönder")
    assert gate.confirm(verdict, gate.context_asker(ctx), hud=False).confirmed


def send(ctx, hand):
    with drive.driving(ctx):
        hand.clock.t += 0.05
    hand.clock.t += 0.3


@pytest.mark.parametrize("on_takeover", ["pause", "stop"])
@pytest.mark.parametrize("ask", [each_step, safety])
@pytest.mark.parametrize("by", ["mouse", "keyboard"])
def test_every_allowed_step_is_sent(hand, on_takeover, ask, by):
    def answer():
        hand.click(BAR) if by == "mouse" else hand.key()
        return "now"

    ctx, _ui = context(answer, on_takeover=on_takeover)
    for _step in range(4):
        ask(ctx)
        send(ctx, hand)
        hand.m.mouse(400.0, 400.0, injected=True)  # ALICE's own pointer, back at work
    assert not hand.m.taken and not killswitch.global_kill_switch.aborted


@pytest.mark.parametrize("on_takeover, error", [("pause", UserResumed), ("stop", UserTakeover)])
def test_moving_on_after_the_answer_takes_control(hand, on_takeover, error):
    def answer():
        hand.click(BAR)
        return "now"

    ctx, _ui = context(answer, on_takeover=on_takeover, resume_after=0.5)
    send(ctx, hand)
    each_step(ctx)
    hand.m.mouse(BAR[0] + 3, BAR[1])  # the hand rests on the mouse
    assert not hand.m.taken
    hand.move((700.0, 400.0))
    assert hand.m.taken
    hand.clock.t += 1
    with pytest.raises(error):
        send(ctx, hand)


@pytest.mark.parametrize("on_takeover, error", [("pause", UserResumed), ("stop", UserTakeover)])
@pytest.mark.parametrize("by", ["mouse", "keyboard"])
def test_working_in_another_window_while_it_is_open_takes_control(hand, on_takeover, error, by):
    def answer():
        hand.click(ELSEWHERE) if by == "mouse" else hand.key("a", alice=False)
        hand.clock.t += 1
        hand.click(BAR)
        return "now"

    ctx, _ui = context(answer, on_takeover=on_takeover, resume_after=0.5)
    send(ctx, hand)
    each_step(ctx)
    assert hand.m.taken and "another window" in hand.m.why
    hand.clock.t += 1
    with pytest.raises(error):
        send(ctx, hand)


def test_a_press_in_a_window_nobody_can_name_is_the_answer(hand):
    """The bar in a browser with a title of its own, or a system that can't say whose window it is."""
    def answer():
        hand.click(ELSEWHERE)
        return "now"

    ctx, _ui = context(answer)
    send(ctx, hand)
    each_step(ctx)
    hand.m.own_window = lambda at: None
    each_step(ctx)
    send(ctx, hand)


def test_a_hand_on_its_way_before_the_question_came_up(hand):
    """The user moves towards the bar a moment early; Allow gives the mouse back. A click before it does not."""
    def answer():
        hand.click(BAR)
        return "now"

    ctx, _ui = context(answer, resume_after=0.5)
    send(ctx, hand)
    hand.move((450.0, 700.0))
    assert hand.m.paused
    each_step(ctx)
    send(ctx, hand)

    hand.move((450.0, 700.0))
    hand.click(ELSEWHERE)
    each_step(ctx)
    hand.clock.t += 1
    with pytest.raises(UserResumed):
        send(ctx, hand)


def test_skip_and_no_answer_allow_nothing(hand):
    for what in ("cancel", "timeout"):
        ctx, _ui = context(lambda what=what: what)
        send(ctx, hand)
        hand.move((450.0, 700.0))
        assert step_confirm.gate(ctx, "computer", "click").startswith("SKIPPED")
        assert hand.m.paused  # the user still has the mouse
        hand.m.reset()


def test_a_choice_never_ends_the_job(hand):
    ctx, _ui = context(lambda: "now", on_takeover="stop")
    send(ctx, hand)
    with drive.question(step=False) as q:
        hand.click(ELSEWHERE)  # looks something up before choosing
        hand.clock.t += 1
        hand.click(BAR)
        q.allowed = True
    assert not hand.m.taken and not killswitch.global_kill_switch.aborted


def test_a_tool_permission_and_ask_user_are_questions_too(hand, tmp_path):
    from alice.tools.base import ToolContext
    from alice.tools.meta import AskUser

    class UI:
        def ask_choice(self, question, options, multi=False):
            hand.click(BAR)
            return options[0]

    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.state["agent"] = SimpleNamespace(ui=UI())
    drive.before_input(ctx)
    assert "red" in AskUser().run(ctx, "Which?", ["red", "blue"]).text
    drive.before_input(ctx)
    assert not hand.m.taken


# ---------------------------------------------------------------------- one step, one question
def observer(ctx, sent):
    from alice.reflex.observers import DesktopObserver

    ob = DesktopObserver.__new__(DesktopObserver)
    ob.ctx, ob._epoch, ob._rect = ctx, None, (0, 0, 1000, 1000)
    ob._frame = lambda item, action: None

    def deliver(action, item, text, keys, drop):
        from alice.modes.dry_run import intercept

        assert intercept(ctx, "ui_act", action, target="element 7") is None  # what ui_act asks for the same step
        sent.append(action)

    ob._send = deliver
    return ob


def test_a_reflex_step_is_asked_about_once(hand):
    from alice.reflex.perceive import Item

    ctx, ui = context(lambda: "now")
    ctx.state["execution_mode"] = "drive"
    sent: list[str] = []
    ob, item = observer(ctx, sent), Item("1", "ax", "Button", "Save", (0.4, 0.4, 0.6, 0.6), ref=7)
    ob.act("click", item)
    assert sent == ["click"] and len(ui.asked) == 1
    with step_confirm.allowed():  # the loop has asked already
        ob.act("click", item)
    assert sent == ["click", "click"] and len(ui.asked) == 1
    ob.act("click", item)  # the next one is a new step
    assert len(ui.asked) == 2


def test_a_skipped_step_is_not_reported_as_done(hand):
    from alice.reflex.recovery import FailureKind, classify

    ctx, _ui = context(lambda: "cancel")
    sent: list[str] = []
    with pytest.raises(step_confirm.StepSkipped) as e:
        observer(ctx, sent).act("press_key", keys="enter")
    assert sent == [] and "pressed Skip" in str(e.value) and classify(error=e.value) is FailureKind.MODE_REFUSED


def test_whose_window_it_is_can_be_asked_anywhere():
    assert drive._alices_window((0.0, 0.0)) in (True, False, None)
    assert drive._alices_window(None) in (True, False, None)
