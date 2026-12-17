"""monitor (return to the chat when an event happens) and session (start a separate session / hand over)."""

from __future__ import annotations

import sys
import threading
import time

import pytest

from alice.tools.base import ToolContext, ToolError
from alice.tools.monitor import Monitor
from tests.conftest import make_config


def ctx_with_inbox(workdir):
    got: list[str] = []
    ev = threading.Event()
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["deliver"] = lambda text: (got.append(text), ev.set())
    return ctx, got, ev


def test_file_monitor_reports_matching_new_lines_once(workdir):
    ctx, got, ev = ctx_with_inbox(workdir)
    log = workdir / "app.log"
    log.write_text("eski ERROR satırı\n", encoding="utf-8")  # lines written earlier are not counted
    out = Monitor().run(ctx, "start", kind="file", target=str(log), pattern="error", note="hatayı düzelt")
    assert "Watch #" in out.text
    with open(log, "a", encoding="utf-8") as f:
        f.write("bilgi\nERROR: veritabanı yok\n")
    assert ev.wait(10)
    assert "veritabanı yok" in got[0] and "eski" not in got[0] and "hatayı düzelt" in got[0]
    assert "no watches running" in Monitor().run(ctx, "list").text


def test_process_monitor_reports_exit(workdir):
    import subprocess

    from alice.tools.shell import BgProc

    ctx, got, ev = ctx_with_inbox(workdir)
    log = workdir / "p.log"
    with open(log, "wb") as f:
        p = subprocess.Popen([sys.executable, "-c", "print('derleme tamam')"], stdout=f, stderr=subprocess.STDOUT)
    ctx.state["bg_procs"] = {7: BgProc(7, "derle", p, log, time.time())}
    Monitor().run(ctx, "start", kind="process", target="7")
    assert ev.wait(10)
    assert "process ended" in got[0] and "derleme tamam" in got[0]


def test_monitor_validation_and_stop(workdir):
    ctx, _, _ = ctx_with_inbox(workdir)
    with pytest.raises(ToolError, match="pattern"):
        Monitor().run(ctx, "start", kind="file", target=str(workdir / "x.log"))
    with pytest.raises(ToolError, match="no background process"):
        Monitor().run(ctx, "start", kind="process", target="99")
    Monitor().run(ctx, "start", kind="file", target=str(workdir / "y.log"), pattern="x")
    w = next(iter(ctx.state["monitors"].values()))
    assert "durduruldu" in Monitor().run(ctx, "stop", id=w.id).text and w.stop.is_set()


def test_fork_drops_the_unanswered_call_that_started_the_session():
    from alice.app.server import fork_messages

    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "iş"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "function": {"name": "read_file"}}]},
            {"role": "tool", "tool_call_id": "a", "content": "içerik"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "b", "function": {"name": "session"}}]}]
    out = fork_messages(msgs)
    assert [m["role"] for m in out] == ["user", "assistant", "tool"]


def test_session_runs_separately_and_reports_back(monkeypatch, workdir):
    from alice.agent import Agent
    from alice.app.server import AppState

    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: None)
    parent = state.chat
    reported = threading.Event()
    seen: dict[str, list[str]] = {}

    def fake_turn(self, prompt, images=None, max_steps=None):
        seen.setdefault(self.ctx.state.get("session_id"), []).append(prompt)
        self.messages.append({"role": "user", "content": prompt})
        self.messages.append({"role": "assistant", "content": f"bitti: {prompt[:20]}"})
        if prompt.startswith(("[Session finished]", "[Oturum bitti]")):
            reported.set()
        return "ok"

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    api = parent.ctx.state["sessions"]
    sid, err = api.start("README'yi Türkçeye çevir", "Çeviri", fork=False)
    assert sid and not err
    assert reported.wait(10)
    assert seen[sid] == ["README'yi Türkçeye çevir"]
    back = seen[parent.sid][-1]
    assert back.startswith("[Session finished] 'Çeviri'") and "bitti: README" in back
    assert api.linked()[0]["id"] == sid
    assert "no such session" in api.message("baska", "x")
    state.shutdown()


def _app(monkeypatch, workdir, fake_turn):
    from alice.agent import Agent
    from alice.app.server import AppState

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    return AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: None)


def _wait(cond, secs=10.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_every_end_is_reported_with_how_it_ended(monkeypatch, workdir):
    """#966: a task that stopped at the step limit or on an error reports that, not just a plain 'finished'."""
    reports: list[str] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        if prompt.startswith("[Session finished]"):
            reports.append(prompt)
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        if prompt == "limit":
            self.halt_reason = "step_limit"
            self.messages.append({"role": "assistant", "content": "I reached the step limit (80)"})
            return "I reached the step limit (80)"
        raise RuntimeError("auth_unavailable")

    state = _app(monkeypatch, workdir, fake_turn)
    api = state.chat.ctx.state["sessions"]
    a, _ = api.start("limit", "Long job", fork=False)
    assert _wait(lambda: len(reports) == 1)
    assert "stopped at the step limit, the work is not done" in reports[0] and a in reports[0]
    # the report can reach the parent a moment before the task's row says how it ended (flaky on Windows CI)
    assert _wait(lambda: "stopped at the step limit" in api.linked()[0]["state"]), api.linked()[0]["state"]
    b, _ = api.start("boom", "Broken job", fork=False)
    assert _wait(lambda: len(reports) == 2)
    assert "stopped on an error" in reports[1] and "auth_unavailable" in reports[1]
    state.shutdown()


def test_a_finished_task_messaged_again_reports_again_and_says_it_resumed(monkeypatch, workdir):
    reports: list[str] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        if prompt.startswith("[Session finished]"):
            reports.append(prompt)
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        self.messages.append({"role": "assistant", "content": f"did: {prompt}"})
        return f"did: {prompt}"

    state = _app(monkeypatch, workdir, fake_turn)
    api = state.chat.ctx.state["sessions"]
    sid, _ = api.start("first", "Job", fork=False)
    assert _wait(lambda: len(reports) == 1)
    assert _wait(lambda: state.find_chat(sid) is None)  # the finished background chat is closed
    assert api.message(sid, "second") == ""
    assert "started a new turn" in api.last_send and "finished" in api.last_send
    assert _wait(lambda: len(reports) == 2)  # reopened from disk, it still reports to its parent
    assert "did: second" in reports[1]
    state.shutdown()


def test_list_survives_a_restart_and_stop_stops_a_running_task(monkeypatch, workdir):
    from alice.app.server import SessionsAPI

    release = threading.Event()

    def fake_turn(self, prompt, images=None, max_steps=None):
        if prompt.startswith("[Session finished]"):
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        while not release.is_set() and not self.cancel.is_set():
            time.sleep(0.02)
        return "stopped" if self.cancel.is_set() else "done"

    state = _app(monkeypatch, workdir, fake_turn)
    api = state.chat.ctx.state["sessions"]
    sid, _ = api.start("work", "Job", fork=False)
    assert _wait(lambda: (state.find_chat(sid) is not None) and state.find_chat(sid).busy)
    assert api.linked()[0]["state"] == "running"
    state.find_chat(sid).last_step -= 3600  # quiet for an hour
    assert "no step for" in api.linked()[0]["state"]
    fresh = SessionsAPI(state, state.chat)  # the list in memory is gone (an app restart)
    state.chat.ctx.state.pop("linked_sessions", None)
    assert [r["id"] for r in fresh.linked()] == [sid]
    assert fresh.stop("other") == "no such session was started from this chat"
    assert fresh.stop(sid) == ""
    assert _wait(lambda: not state.find_chat(sid) or not state.find_chat(sid).busy)
    assert "not running" in fresh.stop(sid)
    release.set()
    state.shutdown()


def test_session_tool_stop_and_message_reply(workdir):
    from alice.tools.sessions import Session

    class Api:
        last_send = "it had finished; it started a new turn"

        def message(self, sid, text):
            return ""

        def stop(self, sid):
            return "" if sid == "s1" else "no such session was started from this chat"

    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["sessions"] = Api()
    assert "started a new turn" in Session().run(ctx, "message", prompt="go on", id="s1").text
    assert "is stopping" in Session().run(ctx, "stop", id="s1").text
    with pytest.raises(ToolError, match="no such session"):
        Session().run(ctx, "stop", id="s2")
    with pytest.raises(ToolError, match="needs id"):
        Session().run(ctx, "stop")
