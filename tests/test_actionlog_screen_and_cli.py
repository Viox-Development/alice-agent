"""Sends made with the mouse, the keyboard and the GitHub CLI are in the record of what went to whom."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import actionlog
from alice.safety import asked
from alice.safety.gate import SafetyGate


@pytest.mark.parametrize("command, want", [
    ("gh pr comment 12 --body 'the secret plan'", "gh pr comment 12"),
    ("cd repo && gh issue create -R deniz/notes -t Hi -b 'x; y'", "gh issue create deniz/notes"),
    ("echo ok\ngh pr review 3 --approve", "gh pr review 3"),
    ("gh pr list", ""), ("gh pr create --web", ""), ("echo 'gh pr comment 1'", ""), ("grep \"gh issue create\" x", ""),
])
def test_which_commands_send(command, want):
    assert actionlog.command_sends(command) == want


def test_a_send_button_and_a_sending_enter_are_noted_without_the_text():
    asked.take_sends()
    gate = SafetyGate()
    asked.note_send(gate.check("click", label="Send", role="button"), "Deniz - Chat")
    asked.note_send(gate.check("key", keys="enter", label="Type a message", role="edit", context="Deniz - Chat"))
    asked.note_send(gate.check("click", label="Share", role="button"))  # only opens a dialog
    asked.note_send(gate.check("click", label="Delete", role="button"))
    assert asked.take_sends() == ["send: 'Send' (Deniz - Chat)", "send: enter in 'Type a message' (Deniz - Chat)"]
    assert asked.take_sends() == []


@pytest.mark.parametrize("fails", [False, True])
def test_the_record_says_when_a_screen_send_is_unsure(fails):
    from alice.agent import Agent
    from alice.tools.base import ToolResult

    def run(tool, args):
        asked.note_send(SafetyGate().check("click", label="Send"), "Deniz - Chat")
        return ToolResult("no" if fails else "done", is_error=fails)

    agent = SimpleNamespace(
        ui=SimpleNamespace(tool_start=lambda *a: None, tool_end=lambda *a: None), _watch=lambda t, a: None, _run_tool=run,
        _note_read=lambda *a: None, cloud=True, kasa=False, is_child=False, hooks=SimpleNamespace(has=lambda n: False),
        _log_outward=Agent._log_outward, _fence=lambda t, r: r, _keep=lambda c, r: r)
    tool = SimpleNamespace(name="hands", risk_for=lambda a: "computer")
    Agent._execute(agent, {"id": "1"}, tool, {"steps": [{"do": "click"}], "note": "private words"}, "hands")
    rows = actionlog.recent()
    assert [(r["summary"], r["outcome"]) for r in rows] == [("hands · send: 'Send' (Deniz - Chat)", "failed" if fails else "sent")]
    assert ("may have been sent" in str(rows)) is fails  # the click was made before the step failed
    assert "private words" not in str(rows)


def test_a_command_is_recorded_by_kind_and_place_only():
    from alice.agent import Agent

    tool = SimpleNamespace(name="run_command", risk_for=lambda a: "exec")
    args = {"command": "gh issue create -R deniz/notes -b 'private words'"}
    assert Agent._log_outward(tool, args, "run_command " + args["command"], "sent", "private words")
    assert not Agent._log_outward(tool, {"command": "dir"}, "run_command dir", "sent")
    (row,) = actionlog.recent()
    assert row["summary"] == "gh issue create deniz/notes" and "private words" not in str(row)


def test_the_screen_agent_notes_its_send_click():
    from alice.reflex.agent import _note_send

    asked.take_sends()
    scr = SimpleNamespace(title="Deniz - Chat", focused="")
    _note_send("click", SimpleNamespace(label="Gönder", role="button", context=""), "", scr)
    _note_send("click", SimpleNamespace(label="Back", role="button", context=""), "", scr)
    assert asked.take_sends() == ["send: 'Gönder' (Deniz - Chat)"]


@pytest.mark.parametrize("tool, text, waits", [
    ("reflex", "reflex: needs_confirmation (2 steps) - 'Send' sends a message", True),
    ("reflex", "reflex: stopped (1 steps) - the user stopped it", True),
    ("reflex", "reflex: done (3 steps) - the message is in the chat", False),
    ("reflex", "reflex: acted (3 steps) - pressed Send", False),
    ("computer_task", "fail: the chat isn't there", True),
    ("browser", "stopped", False),
])
def test_a_job_that_ended_before_the_send_is_not_called_sent(tool, text, waits):
    assert actionlog.unfinished(tool, text) is waits
