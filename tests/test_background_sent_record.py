"""A background command that sends goes on the sent record when it has ended well, and only then."""
from __future__ import annotations

import sys

import pytest

from alice import actionlog
from alice.tools import shell
from alice.tools.base import ToolResult
from tests.test_background_commands import chat, until  # noqa: F401 - fixture

SAID = "gh pr comment 12"


@pytest.fixture
def sending(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.setattr(actionlog, "command_sends", lambda _command: SAID)  # nothing is really sent


def start(ctx, monkeypatch, code):
    monkeypatch.setattr(shell, "shell_argv", lambda _command: [sys.executable, "-c", code])  # no system shell
    shell.RunCommand().run(ctx, command="job", background=True)


def sent():
    return [(r["summary"], r["outcome"]) for r in actionlog.recent()]


@pytest.mark.parametrize("sleep", [0, 3])  # ends before the call returns, and after it
def test_recorded_when_it_ends_well(chat, sending, monkeypatch, sleep):  # noqa: F811
    ctx, _ = chat
    start(ctx, monkeypatch, f"import time\ntime.sleep({sleep})")
    assert until(lambda: sent())
    assert sent() == [(SAID, "sent")]


def test_a_failed_one_is_not_recorded(chat, sending, monkeypatch):  # noqa: F811
    ctx, got = chat
    start(ctx, monkeypatch, "import time, sys\ntime.sleep(2)\nsys.exit(1)")
    assert until(lambda: got)  # its end has been told
    assert not sent()


@pytest.mark.parametrize("code", [0, 1])
def test_one_moved_to_the_background_is_recorded_only_if_it_ends_well(chat, sending, monkeypatch, code):  # noqa: F811
    ctx, got = chat
    monkeypatch.setattr(shell, "shell_argv",
                        lambda _command: [sys.executable, "-c", f"import time, sys\ntime.sleep(4)\nsys.exit({code})"])
    result = shell.RunCommand().run(ctx, command="job", timeout=1)
    assert result.still_running and not sent()
    assert until(lambda: got)
    if code:
        assert not sent()
    else:
        assert until(lambda: sent()) and sent() == [(SAID, "sent")]


@pytest.mark.parametrize("running", [True, False])
def test_the_agent_leaves_a_still_running_send_to_the_shell(sending, workdir, running):
    from tests.conftest import tool_call
    from tests.test_agent import make_agent

    class Moved(shell.RunCommand):
        def run(self, ctx, **_args):
            return ToolResult("moved", still_running=running)

    agent, _, _ = make_agent([tool_call("run_command", {"command": "job"}), "ok"], workdir)
    agent.tools["run_command"] = Moved()
    agent.run_turn("go")
    assert sent() == ([] if running else [(SAID, "sent")])
