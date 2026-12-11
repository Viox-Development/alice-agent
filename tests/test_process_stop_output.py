"""process_stop's description says it returns the process's last output; process_wait's summary is shown in the
English interface. Both used to answer in Turkish, and process_stop gave no output at all."""

from __future__ import annotations

import subprocess
import sys
import time
from unittest.mock import MagicMock

import pytest

from alice.tools.base import ToolContext
from alice.tools.shell import BgProc, ProcessStop, ProcessWait


@pytest.fixture
def ctx(tmp_path):
    config = MagicMock()
    config.agent = {}
    return ToolContext(cwd=tmp_path, config=config)


def _bg(ctx, tmp_path, text, err=""):
    pop = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    log = tmp_path / "out.log"
    log.write_text(text, encoding="utf-8")
    errlog = None
    if err:
        errlog = tmp_path / "err.log"
        errlog.write_text(err, encoding="utf-8")
    p = BgProc(pop.pid, "server", pop, log, time.time(), err=errlog)
    ctx.state.setdefault("bg_procs", {})[pop.pid] = p
    return p


def test_process_stop_returns_the_last_output(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "listening on 8000\nTraceback: port in use\n")
    res = ProcessStop().run(ctx, pid=p.pid)
    assert res.text.startswith(f"stopped pid={p.pid}")
    assert "Traceback: port in use" in res.text and "durduruldu" not in res.text
    assert p.popen.poll() is not None and p.notify is False


def test_process_stop_includes_stderr_of_a_moved_command(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "out line\n", err="err line\n")
    res = ProcessStop().run(ctx, pid=p.pid)
    assert "out line" in res.text and "[stderr]\nerr line" in res.text


def test_process_stop_keeps_only_the_end_of_long_output(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "a" * 10000 + "THE END")
    res = ProcessStop().run(ctx, pid=p.pid)
    assert res.text.endswith("THE END") and len(res.text) < 4100


def test_process_stop_with_no_output(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "")
    assert ProcessStop().run(ctx, pid=p.pid).text.endswith("(no output)")


def test_process_wait_summary_is_english():
    assert ProcessWait().summary({"pid": 7}) == "pid 7 until it finishes"
    assert ProcessWait().summary({"pid": 7, "pattern": "ready|error"}) == "pid 7 ready|error"
