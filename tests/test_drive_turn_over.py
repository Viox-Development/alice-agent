"""Once a job is done the user's hand is their own (#1623): no "You have control", no frame for a job that is over."""

from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

import pytest

from alice import computer_agent
from alice.hud import client
from alice.modes import drive
from alice.tools import computer
from tests.conftest import tool_call
from tests.test_agent import make_agent
from tests.test_drive_question import hand  # noqa: F401 - the simulated mouse and keyboard
from tests.test_live_paths import ScriptWS, agent_ns, offline, session  # noqa: F401 - Hey Alice with a scripted service


@pytest.fixture
def desk(hand, monkeypatch, workdir):  # noqa: F811
    """A turn of the chat model with one click, and what the HUD's frame was told."""
    frames = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda m: frames.append((m["kind"], m.get("tint") or m.get("id"))) or True)
    monkeypatch.setattr(computer, "_pyautogui", lambda: SimpleNamespace(click=lambda *a, **k: None))
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor: None)

    def turn(script):
        agent, _provs, _ui = make_agent([], workdir, mode="yolo")
        _provs["a"].script = script
        agent.ctx.state["screen"] = {"scale": 1.0, "left": 0, "top": 0}
        agent.ctx.config.data["drive"]["speed"] = "fast"
        return agent

    return SimpleNamespace(turn=turn, frames=frames, hand=hand)


def click():
    return tool_call("computer", {"action": "click", "x": 10, "y": 10})


def test_moving_the_mouse_after_the_job_is_not_a_takeover(desk):
    during = []

    def look(_model, messages, _tools, **_kw):
        if any(m.get("role") == "tool" for m in messages):
            during.append(desk.hand.m.armed)  # the model may still take another step
            return "Tıkladım."
        return click()

    agent = desk.turn(look)
    agent.run_turn("bunu benim için hallet")
    assert during == [True] and not desk.hand.m.armed
    desk.hand.move((900, 700))
    assert not desk.hand.m.taken
    kinds = [f for f in desk.frames if f[0] in ("frame", "clear")]
    assert ("frame", "blue") in kinds and ("frame", "green") not in kinds and desk.frames[-1][0] == "clear"


def test_another_chats_job_keeps_its_watch(desk):
    ctx, other = desk.turn([]).ctx, desk.turn([]).ctx
    with drive.driving(ctx):
        pass
    drive.turn_over(other)
    assert desk.hand.m.armed
    with drive.driving(ctx):
        drive.turn_over(ctx)  # one of its own workers is in the middle of an input
        assert desk.hand.m.armed
    drive.turn_over(ctx)
    assert not desk.hand.m.armed


def test_a_screen_task_in_the_background_keeps_the_watch(desk):
    ctx = desk.turn([]).ctx
    with drive.driving(ctx):
        pass
    with computer_agent._RUNNING:
        drive.turn_over(ctx)
        assert desk.hand.m.armed
    drive.turn_over(ctx)
    assert not desk.hand.m.armed


@pytest.mark.parametrize("answered", [True, False])
def test_hey_alice_lets_go_when_her_answer_is_complete_or_the_conversation_ends(hand, monkeypatch, answered):  # noqa: F811
    ws = ScriptWS()
    agent = agent_ns()
    seen = []

    def execute(_batch):
        from alice.tools.base import ToolResult

        with drive.driving(agent.ctx):
            pass
        seen.append(hand.m.armed)
        return [ToolResult("ok")]

    agent._execute_calls = execute
    s, _logs = session(ws, agent)
    over = []
    real = drive.turn_over
    monkeypatch.setattr(drive, "turn_over", lambda ctx: (real(ctx), over.append(hand.m.armed)))
    if answered:  # she says what she did once the result is there
        ws.send_error = lambda m: ws.inbox.put({"serverContent": {"turnComplete": True}}) if "toolResponse" in m else None
    ws.script = [{"toolCall": {"functionCalls": [{"id": "a", "name": "reflex", "args": {"goal": "x"}}]}}]
    s.converse("tıkla", queue.Queue(), threading.Event())
    assert seen == [True] and over == [False] * (2 if answered else 1)
