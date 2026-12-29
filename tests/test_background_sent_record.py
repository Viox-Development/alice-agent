"""A background command that sends goes on the sent record when it has ended well, and only then."""
from __future__ import annotations

import sys

import pytest

from alice import actionlog
from alice.tools import shell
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
