"""monitor (return to the chat when an event happens) and session (start a separate session / hand over)."""

from __future__ import annotations

import sys
import threading
import time

import pytest

from alice.tools.base import ToolContext, ToolError
from alice.tools.monitor import Monitor
from tests.conftest import make_config, patch_turn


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


def _ended_process(workdir, out: bytes, err: bytes | None = None):
    from types import SimpleNamespace

    from alice.tools.shell import BgProc

    log, errors = workdir / "p.log", workdir / "p.err"
    log.write_bytes(out)
    if err is not None:
        errors.write_bytes(err)
    return BgProc(7, "build", SimpleNamespace(poll=lambda: 0), log, time.time(), errors if err is not None else None)


def test_output_written_before_the_watch_started_is_seen(workdir):
    ctx, got, ev = ctx_with_inbox(workdir)
    ctx.state["bg_procs"] = {7: _ended_process(workdir, b"BUILD OK\n" + b"noise\n" * 10_000)}
    Monitor().run(ctx, "start", kind="process", target="7", pattern="build ok")
    assert ev.wait(10)
    assert "/build ok/ seen" in got[0] and "BUILD OK" in got[0]


def test_stderr_of_a_process_moved_to_the_background_is_watched(workdir):
    ctx, got, ev = ctx_with_inbox(workdir)
    ctx.state["bg_procs"] = {7: _ended_process(workdir, b"fine\n", b"Traceback: broken\n")}
    Monitor().run(ctx, "start", kind="process", target="7", pattern="traceback")
    assert ev.wait(10)
    assert "Traceback: broken" in got[0]


def test_output_written_just_before_the_exit_is_read(workdir):
    """The process writes its last line and ends between the read of its log and the look at whether it ended."""
    ctx, got, ev = ctx_with_inbox(workdir)
    proc = _ended_process(workdir, b"")

    def poll():
        proc.log.write_bytes(b"last line\n")
        return 0

    proc.popen.poll = poll
    ctx.state["bg_procs"] = {7: proc}
    Monitor().run(ctx, "start", kind="process", target="7", pattern="last line")
    assert ev.wait(10)
    assert "/last line/ seen" in got[0]


@pytest.mark.parametrize("error, said", [
    (FileNotFoundError("no such folder"), "could not be started: no such folder"),
    (None, "could not be started: nope: not found"),
    ("timeout", "did not finish within 20 s, 3 times in a row"),
])
def test_a_command_that_never_runs_is_reported_once(workdir, monkeypatch, error, said):
    import subprocess

    from alice.tools import monitor

    runs, enough = [], threading.Event()

    def run(argv, **kw):
        runs.append(argv)
        if len(runs) > 5:
            enough.set()
        if error is None:
            return subprocess.CompletedProcess(argv, 127, b"", b"nope: not found\n")
        raise subprocess.TimeoutExpired(argv, kw["timeout"]) if error == "timeout" else error

    monkeypatch.setattr(monitor.subprocess, "run", run)
    clock = iter(range(1000, 100_000, 100))  # each look is long after the last one
    monkeypatch.setattr(monitor.time, "monotonic", lambda: float(next(clock)))
    monkeypatch.setattr(threading.Event, "wait", lambda self, t=None, wait=threading.Event.wait: wait(self, 0.01 if t == 1.0 else t))
    ctx, got, ev = ctx_with_inbox(workdir)
    Monitor().run(ctx, "start", kind="command", target="nope", pattern="done", every=5)
    assert ev.wait(10) and enough.wait(10)
    assert len(got) == 1 and said in got[0] and "The watch goes on" in got[0]
    Monitor().run(ctx, "stop", id=next(iter(ctx.state["monitors"])))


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

    patch_turn(monkeypatch, workdir, fake_turn)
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
    from alice.app.server import AppState

    patch_turn(monkeypatch, workdir, fake_turn)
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


def _idle(state, sid) -> bool:
    """The wait for the limit is planned while the first turn is still winding down; a model switch is only allowed
    once that turn is over, so tests that switch the model wait for it."""
    return _wait(lambda: (c := state.find_chat(sid)) is None or not c.busy)


def _limit_app(monkeypatch, workdir, release: threading.Event, prompts: list[tuple[str, str]]):
    """A task whose first turn stops at a short usage limit; later turns record (prompt, model) and wait for release."""
    reset = time.time() + 3600

    def fake_turn(self, prompt, images=None, max_steps=None):
        if prompt.startswith("[Session finished]"):
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        if prompt == "big job":
            self.halt_reason, self.limit_reset = "limit", reset
            return "usage limit"
        self.halt_reason = ""
        prompts.append((prompt, self.router.model_for("brain")))
        while not release.is_set() and not self.cancel.is_set():
            time.sleep(0.02)
        return "done"

    return _app(monkeypatch, workdir, fake_turn), reset


def test_stop_cancels_a_tasks_wait_for_its_usage_limit(monkeypatch, workdir):
    """#1225: a task waiting for its limit isn't running, but stop must still cancel its automatic resume, or it wakes
    up later and works next to whoever took its work over."""
    from alice.tools.sessions import Session

    release, prompts = threading.Event(), []
    state, reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        row = api.linked()[0]
        assert "continues by itself at" in row["state"] and "model=" in row["state"]
        res = Session().run(state.chat.ctx, "stop", id=sid)
        assert "automatic resume is cancelled" in res.text
        assert state.resumer.planned(sid) == 0
        assert api.state_of(sid) == "stopped by hand"
        assert "not running" in api.stop(sid)  # nothing left to cancel
    finally:
        release.set()
        state.shutdown()


def test_a_stop_while_the_turn_runs_into_its_limit_plans_no_resume(monkeypatch, workdir):
    """#1284: Stop cancelled the wait before it stopped the turn, and the turn's own end then counted as "limit": a
    turn that hit the usage limit just as the user stopped it planned the automatic resume anyway."""
    stopping = threading.Event()

    def fake_turn(self, prompt, images=None, max_steps=None):
        if prompt.startswith("[Session finished]"):
            return "ok"
        self.messages.append({"role": "user", "content": prompt})
        stopping.set()
        assert self.cancel.wait(5)  # the Stop arrives, and the provider answers with its usage limit at that moment
        self.halt_reason, self.limit_reset = "limit", time.time() + 3600
        return "usage limit"

    state = _app(monkeypatch, workdir, fake_turn)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert stopping.wait(5)
        assert api.stop(sid) == ""
        assert _idle(state, sid)
        assert state.resumer.planned(sid) == 0
        assert _outcome(sid) == "stopped"
    finally:
        state.shutdown()


def _outcome(sid: str) -> str:
    from alice import session as sess

    return str(((sess.load_meta().get(sid) or {}).get("task") or {}).get("outcome") or "")


def test_the_cards_cancel_leaves_the_task_stopped_not_waiting(monkeypatch, workdir):
    """#1272: the resume card's Cancel dropped the plan but kept the outcome "limit", so the task said "continues by
    itself" forever, nothing continued it, and stop refused it as not running."""
    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        assert _outcome(sid) == "limit" and state.waits_for_limit(sid)
        assert state.resume_answer(sid, "cancel")
        assert state.resumer.planned(sid) == 0 and not state.waits_for_limit(sid)
        assert _outcome(sid) == "stopped"
        assert api.state_of(sid) == "stopped by hand"
        assert "not running" in api.stop(sid)  # nothing left to stop: said so, not a silent success
        assert prompts == []  # and nothing woke it up
    finally:
        release.set()
        state.shutdown()


def test_a_task_left_waiting_with_no_plan_reads_stopped_and_can_be_stopped(monkeypatch, workdir):
    """#1272: a task already stuck (outcome "limit" kept, its plan gone without the card's callback, as in the rows
    stuck before this fix or a lost resume.json) is shown as stopped, and stop marks it so instead of refusing."""
    from alice.tools.sessions import Session

    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        assert state.resumer._drop(sid)  # the plan is gone, the kept outcome is not
        assert _outcome(sid) == "limit"
        assert "continues by itself" not in api.state_of(sid) and "automatic resume was cancelled" in api.state_of(sid)
        assert not state.waits_for_limit(sid)
        res = Session().run(state.chat.ctx, "stop", id=sid)
        assert "already been cancelled" in res.text and "marked stopped" in res.text
        assert _outcome(sid) == "stopped" and api.state_of(sid) == "stopped by hand"
        assert "not running" in api.stop(sid)
    finally:
        release.set()
        state.shutdown()


def test_app_stop_ends_the_wait_of_a_chat_that_is_not_live(monkeypatch, workdir):
    """#1272: /api/stop for a task that isn't live (the core restarted, the chat was closed) was a silent no-op: it
    neither cancelled its planned resume nor ended a wait whose plan was gone. It does both now and says whether
    anything stopped."""
    from alice import session as sess

    state = _app(monkeypatch, workdir, lambda self, prompt, images=None, max_steps=None: "ok")
    try:
        waiting, stuck, plain = "20261217-184437", "20261217-184438", "20261217-184439"
        for sid in (waiting, stuck, plain):
            sess.set_meta(sid, task={"parent": state.sid, "started": 1.0, "outcome": "limit" if sid != plain else "done"})
        state.resumer.plan(waiting, time.time() + 3600)
        assert state.find_chat(waiting) is None and state.waits_for_limit(waiting) and not state.waits_for_limit(stuck)
        assert state.stop(waiting) is True
        assert state.resumer.planned(waiting) == 0 and _outcome(waiting) == "stopped"
        assert state.stop(stuck) is True and _outcome(stuck) == "stopped"
        assert state.stop(plain) is False and _outcome(plain) == "done"  # a finished task stays finished
        assert state.stop(stuck) is False  # stopping again does nothing and says so
        assert state.stop("") is False  # the idle front chat: nothing to stop
    finally:
        state.shutdown()


def test_a_new_task_is_told_about_an_old_one_waiting_for_its_limit(monkeypatch, workdir):
    from alice.tools.sessions import Session

    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)  # the usage-limit plan exists before the turn finishes
        assert _wait(lambda: any(r.get("id") == sid and "continues by itself" in str(r.get("state") or "")
                                 for r in api.linked()))
        text = Session().run(state.chat.ctx, "start", prompt="the deploy again", title="Deploy 2").text
        assert f"{sid} ('Deploy') still waits for its usage limit" in text and "action=stop" in text
    finally:
        release.set()
        state.shutdown()


def test_resume_a_stopped_task_with_another_model_keeps_one_task(monkeypatch, workdir):
    """#1225: stop on quota, pick another model, resume twice in quick succession: one task, one running turn, the
    same history, the picked model honored."""
    from alice.tools.sessions import Session

    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        res = Session().run(state.chat.ctx, "message", id=sid, prompt="continue", model="b:m2")
        assert "started a new turn with model b:m2 in the same task" in res.text
        assert state.resumer.planned(sid) == 0  # the wait is over: it won't wake up a second time
        assert _wait(lambda: len(prompts) == 1)
        assert prompts[0] == ("continue", "b:m2")
        # a second resume right after: it joins the running turn, no second task and no second turn (#1398)
        from alice.agent import Agent

        monkeypatch.setattr(Agent, "steer", lambda self, text, images=None, note="", mid="": True)
        res = Session().run(state.chat.ctx, "message", id=sid, prompt="continue", model="b:m2")
        assert "joins its current work; it already uses b:m2" in res.text
        assert [r["id"] for r in api.linked()] == [sid]
        chat = state.find_chat(sid)
        assert chat.router.role_overrides["brain"] == ["b:m2"]
        assert [m["content"] for m in chat.agent.messages if m.get("role") == "user"][:2] == ["big job", "continue"]
        assert len(prompts) == 1
    finally:
        release.set()
        state.shutdown()


def test_a_running_task_switches_model_when_its_turn_ends(monkeypatch, workdir):
    """#1398: a model asked for while a task runs waits for the turn's end (shown as pending), a later ask replaces
    it, an unknown model is refused before anything changes, and the same task goes on with the new model."""
    from alice.agent import Agent

    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    steered: list[str] = []
    monkeypatch.setattr(Agent, "steer", lambda self, text, images=None, note="", mid="": (steered.append(text), True)[1])
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        assert api.message(sid, "continue", model="b:m2") == ""
        assert _wait(lambda: len(prompts) == 1)
        chat = state.find_chat(sid)
        assert chat.busy
        assert "no model 'nope:x'" in api.message(sid, "and this", model="nope:x")
        assert chat.pending_model is None and steered == []  # refused before the message went
        assert api.message(sid, "use the bigger one", model="b:m3") == ""
        assert "changes from b:m2 to b:m3 when this turn ends" in api.last_send and steered == ["use the bigger one"]
        assert chat.router.role_overrides["brain"] == ["b:m2"]  # not in the middle of the turn
        assert state.status(sid)["pending_model"] == "b:m3"
        assert "switches to model b:m3 when this turn ends" in api.state_of(sid)
        assert sess_extra(sid)["pending_model"]["chain"] == ["b:m3"]  # kept if the app closes now
        assert api.message(sid, "no, this one", model="b:m4") == ""
        assert "this replaces the pending change to b:m3" in api.last_send
        release.set()
        assert _wait(lambda: not chat.busy)
        assert chat.router.role_overrides["brain"] == ["b:m4"] and chat.pending_model is None
        assert state.status(sid)["pending_model"] == ""
        assert len(prompts) == 1 and [r["id"] for r in api.linked()] == [sid]  # no new turn, no second task
    finally:
        release.set()
        state.shutdown()


def test_a_model_picked_from_a_running_tasks_menu_waits_for_its_turn(monkeypatch, workdir):
    import httpx

    from alice.app.server import AppServer

    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        assert api.message(sid, "continue", model="b:m2") == ""
        assert _wait(lambda: len(prompts) == 1)
        r = client.post("/api/model", json={"role": "brain", "ref": "b:m7", "sid": sid}).json()
        assert r == {"ok": True, "pending": True}
        chat = state.find_chat(sid)
        assert chat.router.role_overrides["brain"] == ["b:m2"]
        release.set()
        assert _wait(lambda: not chat.busy)
        assert chat.router.role_overrides["brain"] == ["b:m7"]
    finally:
        release.set()
        srv.stop()
        state.shutdown()


def test_a_pending_model_saved_before_a_restart_takes_over_when_reopened(monkeypatch, workdir):
    from alice import session as sess

    state = _app(monkeypatch, workdir, lambda self, prompt, images=None, max_steps=None: "ok")
    try:
        sid = "20261221-101010"
        sess.save(sid, [{"role": "system", "content": "s"}, {"role": "user", "content": "job"}], workdir,
                  {"pending_model": {"chain": ["b:m9"], "at": 1.0}})
        chat = state.chat_for(sid)
        assert chat.router.role_overrides["brain"] == ["b:m9"] and chat.pending_model is None
    finally:
        state.shutdown()


def sess_extra(sid):
    from alice import session as sess

    return sess.load_extra(sid)


def test_resume_with_model_mine_and_unknown_models(monkeypatch, workdir):
    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        assert "no model 'nope:x'" in api.message(sid, "continue", model="nope:x")
        assert state.resumer.planned(sid) > 0  # a refused switch leaves the wait as it was
        state.chat.router.role_overrides["brain"] = ["b:astra"]  # the user switched this chat's model
        assert api.message(sid, "continue", model="mine") == ""
        assert _wait(lambda: len(prompts) == 1)
        assert prompts[0] == ("continue", "b:astra")
    finally:
        release.set()
        state.shutdown()


def test_a_model_switch_is_undone_when_its_message_is_not_sent(monkeypatch, workdir):
    """#1284: message(model=...) switched the task's model before sending; a send that failed left the switch, and the
    next resume used that model although nobody had sent anything with it."""
    release, prompts = threading.Event(), []
    state, _reset = _limit_app(monkeypatch, workdir, release, prompts)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Deploy", fork=False)
        assert _wait(lambda: state.resumer.planned(sid) > 0)
        assert _idle(state, sid)
        real_send = state.send
        monkeypatch.setattr(state, "send", lambda text, **kw: (False, "the PC is busy"))
        assert api.message(sid, "continue", model="b:m2") == "the PC is busy"
        chat = state.find_chat(sid)
        assert chat is None or chat.router.role_overrides.get("brain") != ["b:m2"]
        monkeypatch.setattr(state, "send", real_send)
        assert api.message(sid, "continue") == ""
        assert _wait(lambda: len(prompts) == 1)
        assert prompts[0][0] == "continue" and prompts[0][1] != "b:m2"
    finally:
        release.set()
        state.shutdown()


def test_detached_session_with_unfinished_todos_is_not_marked_done(monkeypatch, workdir):
    """#1349: a background session whose turn ends with unfinished todos is marked 'unfinished', not 'done'."""
    from alice import session as sess

    def fake_turn(self, prompt, images=None, max_steps=None):
        # The turn itself leaves the unfinished todo, as a real agent does (#1418): written from the test after
        # api.start, it raced the turn, which could end and be judged before the todos existed.
        self.ctx.state["todos"] = [{"content": "Fix #1336", "status": "pending"}]
        return "Partial progress report."

    state = _app(monkeypatch, workdir, fake_turn)
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("big job", "Issues", fork=False)
        assert state.find_chat(sid) is not None
        assert _wait(lambda: _idle(state, sid))
        assert ((sess.load_meta().get(sid) or {}).get("task") or {}).get("outcome") == "unfinished"
        assert "unfinished" in api.state_of(sid).lower()
    finally:
        state.shutdown()


def test_detached_session_asking_question_is_marked_needs_user(monkeypatch, workdir):
    """#1349: a background session that ends a turn with a question is marked 'needs_user', not 'done'."""
    from alice import session as sess

    state = _app(monkeypatch, workdir, lambda self, prompt, images=None, max_steps=None: "Which branch should I push to?")
    try:
        api = state.chat.ctx.state["sessions"]
        sid, _ = api.start("deploy", "Deploy", fork=False)
        assert _wait(lambda: _idle(state, sid))
        assert ((sess.load_meta().get(sid) or {}).get("task") or {}).get("outcome") == "needs_user"
        assert "user input" in api.state_of(sid).lower()
    finally:
        state.shutdown()


def test_task_session_falls_back_on_pinned_timeout_and_reopen(workdir):
    """A background task inherits the parent's pinned model, yet falls back to the role's strong chain on timeout/limit
    instead of stopping mid-work; reopening the task from disk preserves task_fallback."""
    from alice import session as sess
    from alice.app.server import AppState
    from alice.providers.openai_compat import ProviderError
    from tests.conftest import FakeProvider

    reports: list[str] = []

    class _Fake(FakeProvider):
        def chat(self, model, messages, **kw):
            text = str(messages[-1].get("content") or "")
            if text.startswith("[Session finished]"):
                reports.append(text)
                return super().chat(model, messages, **kw)
            return super().chat(model, messages, **kw)

    cfg = make_config({"brain": ["a:m1", "b:m2"], "fast": ["b:m2"]}, stream=False)
    provs = {
        "a": _Fake("a", [ProviderError("network", "timed out")]),
        "b": _Fake("b", ["completed via fallback", "reported"]),
    }
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: provs[pc.name])
    try:
        state.chat.router.role_overrides["brain"] = ["a:m1"]
        api = state.chat.ctx.state["sessions"]
        sid, err = api.start("run job", "Job", fork=False)
        assert sid and not err
        assert _wait(lambda: _idle(state, sid))
        assert ((sess.load_meta().get(sid) or {}).get("task") or {}).get("outcome") == "done"
        assert _wait(lambda: len(reports) == 1)
        assert "completed via fallback" in reports[0]
        assert _wait(lambda: state.find_chat(sid) is None)
        reopened = state.chat_for(sid)
        assert reopened is not None and reopened.router.task_fallback is True
    finally:
        state.shutdown()
