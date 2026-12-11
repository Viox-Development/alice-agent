"""A background command's log holds everything the command prints (tokens, file contents, command output). It lives in
the shared temp folder, so it must be readable only by the user who started ALICE, like the foreground logs."""

from __future__ import annotations

import os
import stat
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from alice.tools import shell as sh
from alice.tools.base import ToolContext
from alice.tools.shell import ProcessOutput, RunCommand


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    from alice import sandbox

    monkeypatch.setattr(sandbox, "applies", lambda ctx, args: False)
    monkeypatch.setattr(sh.time, "sleep", lambda s: None)
    config = MagicMock()
    config.agent = {}
    c = ToolContext(cwd=tmp_path, config=config)
    yield c
    for p in c.state.get("bg_procs", {}).values():
        p.popen.wait(10)
        p.log.unlink(missing_ok=True)


def _start(ctx, code="print('secret-output')"):
    call = "& " if sys.platform == "win32" else ""  # PowerShell: & is needed for a quoted exe
    res = RunCommand().run(ctx, command=f'{call}"{sys.executable}" -c "{code}"', background=True)
    return res, next(iter(ctx.state["bg_procs"].values()))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_background_log_is_private(ctx):
    _, proc = _start(ctx)
    assert stat.S_IMODE(os.stat(proc.log).st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_background_log_is_private_under_a_loose_umask(ctx):
    old = os.umask(0)
    try:
        _, proc = _start(ctx)
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(proc.log).st_mode) == 0o600


def test_background_log_still_has_the_output_and_its_path_is_reported(ctx):
    res, proc = _start(ctx)
    proc.popen.wait(10)
    assert f"log: {proc.log}" in res.text
    assert proc.log.parent == Path(sh.tempfile.gettempdir())
    assert proc.log.name.startswith("alice-bg-") and proc.log.suffix == ".log"
    deadline = time.time() + 5
    while "secret-output" not in proc.log.read_text(encoding="utf-8") and time.time() < deadline:
        pass
    assert "secret-output" in ProcessOutput().run(ctx, pid=proc.pid).text


def test_two_background_commands_get_separate_logs(ctx):
    _start(ctx, "print(1)")
    _start(ctx, "print(2)")
    logs = [p.log for p in ctx.state["bg_procs"].values()]
    assert len(set(logs)) == 2 and all(p.exists() for p in logs)
