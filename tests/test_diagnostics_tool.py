"""app_state, service_diagnose and test_run: every branch, offline, with the service state, store and processes faked."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import alice.core.service as service
from alice.tools import diagnostics
from alice.tools.base import ToolContext, ToolError
from alice.tools.diagnostics import AppState, ServiceDiagnose, TestRun
from alice.tools.shell import BgProc


@pytest.fixture
def ctx(tmp_path):
    config = SimpleNamespace(agent={}, roles={"brain": ["model-a"]}, data={})
    return ToolContext(cwd=tmp_path, config=config)


@pytest.fixture
def state(monkeypatch):
    """What the core service last wrote; the tool imports read_state at call time."""
    current: dict[str, Any] = {"running": False}
    monkeypatch.setattr(service, "read_state", lambda: dict(current))
    return current


class FakePopen:
    def __init__(self, code: int | None = None):
        self.returncode = code

    def poll(self):
        return self.returncode


def bg(tmp_path: Path, pid: int, command: str, log: str | None = "", code: int | None = None,
       err: str | None = None) -> BgProc:
    log_path = tmp_path / f"{pid}.log"
    if log is not None:
        log_path.write_text(log, encoding="utf-8")
    err_path = None
    if err is not None:
        err_path = tmp_path / f"{pid}.err"
        err_path.write_text(err, encoding="utf-8")
    return BgProc(pid=pid, command=command, popen=FakePopen(code), log=log_path, started=0.0,  # type: ignore[arg-type]
                  err=err_path)


class FakeEvent:
    def __init__(self, severity: str, title: str):
        self.severity = severity
        self.title = title

    def line(self) -> str:
        return f"{self.severity}: {self.title}"


class FakeStore:
    def __init__(self, events=None, fail: Exception | None = None, close_fails: bool = False):
        self._events = events or []
        self._fail = fail
        self._close_fails = close_fails
        self.closed = False
        self.limits: list[int] = []

    def events(self, limit: int = 0):
        self.limits.append(limit)
        if self._fail:
            raise self._fail
        return self._events

    def close(self):
        self.closed = True
        if self._close_fails:
            raise RuntimeError("close broke")


# ---------------------------------------------------------------- app_state


def test_app_state_running_core_shows_pid_and_pinned_mode(ctx, state):
    state.update(running=True, mode="focus", forced=True, pid=4242, start_time="10:00")
    text = AppState().run(ctx, section="service").text
    assert "focus (pinned by hand)" in text
    assert "Core status: Running" in text
    assert "PID: 4242, Started: 10:00" in text
    assert "### Tool groups" not in text and "### Configuration summary" not in text


def test_app_state_stopped_core_hides_the_pid_line(ctx, state):
    text = AppState().run(ctx, section="mode").text
    assert "Core status: Stopped" in text
    assert "PID:" not in text and "pinned by hand" not in text


def test_app_state_tools_lists_groups_sorted_and_foreground_processes(ctx, state):
    ctx.state["tool_groups"] = {"web", "desktop"}
    ctx.state["fg_procs"] = {1, 2}
    text = AppState().run(ctx, section="tools").text
    assert "Loaded: desktop, web" in text
    assert "Active foreground process: 2" in text


def test_app_state_tools_without_groups(ctx, state):
    text = AppState().run(ctx, section="tools").text
    assert "Loaded: (basic tools only)" in text
    assert "foreground" not in text


def test_app_state_processes_shows_running_and_finished(ctx, state, tmp_path):
    long_cmd = "npm run dev " + "x" * 200
    ctx.state["bg_procs"] = {11: bg(tmp_path, 11, long_cmd), 12: bg(tmp_path, 12, "make", code=2)}
    text = AppState().run(ctx, section="processes").text
    assert "### Background processes" in text
    assert "- pid=11: running :: " + long_cmd[:100] in text and long_cmd[:101] not in text
    assert "- pid=12: finished (code 2) :: make" in text


def test_app_state_processes_section_says_when_none(ctx, state):
    assert "No active background processes." in AppState().run(ctx, section="processes").text
    # The whole report stays quiet about an empty process list.
    assert "No active background processes." not in AppState().run(ctx).text


def test_app_state_config_prefers_a_brain_list(tmp_path, state, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "home"))
    cfg = SimpleNamespace(brain=["chain-first", "chain-second"], roles={"brain": "ignored"})
    text = AppState().run(ToolContext(cwd=tmp_path, config=cfg), section="config").text
    assert "Model: chain-first" in text
    assert f"Working folder: {tmp_path}" in text
    assert f"ALICE Home: {tmp_path / 'home'}" in text


@pytest.mark.parametrize("cfg", [SimpleNamespace(brain=[], roles=None), SimpleNamespace(roles={}),
                                 SimpleNamespace(brain="not-a-list", roles={"brain": None})])
def test_app_state_config_falls_back_to_default_model(tmp_path, state, cfg):
    text = AppState().run(ToolContext(cwd=tmp_path, config=cfg), section="config").text
    assert "Model: default" in text


def test_app_state_all_has_every_section(ctx, state):
    text = AppState().run(ctx).text
    for header in ("Core status", "### Tool groups", "### Configuration summary", "Model: "):
        assert header in text


def test_app_state_unknown_section_is_empty(ctx, state):
    assert AppState().run(ctx, section="nope").text == ""


# ---------------------------------------------------------- service_diagnose


def test_service_core_running_lists_only_warnings_and_errors(ctx, state):
    state.update(running=True, pid=77, mode="work")
    events = [FakeEvent("info", "routine ran"), FakeEvent("WARN", "disk low"), FakeEvent("error", "crash"),
              FakeEvent("Critical", "dead"), FakeEvent("warning", "slow")]
    store = FakeStore(events)
    ctx.state["core_store"] = store
    text = ServiceDiagnose().run(ctx, service="core").text
    assert "Status: RUNNING (pid=77)" in text and "Mode: work" in text
    assert "### Recent errors/warnings" in text
    for line in ("WARN: disk low", "error: crash", "Critical: dead", "warning: slow"):
        assert line in text
    assert "routine ran" not in text
    assert store.limits == [100]
    assert not store.closed  # the agent's own store stays open


def test_service_core_keeps_at_most_twenty_errors(ctx, state):
    ctx.state["core_store"] = FakeStore([FakeEvent("error", f"e{i}") for i in range(30)])
    text = ServiceDiagnose().run(ctx, service="core").text
    assert "error: e19" in text and "error: e20" not in text


def test_service_core_stopped_without_errors(ctx, state):
    ctx.state["core_store"] = FakeStore([FakeEvent("info", "fine")])
    text = ServiceDiagnose().run(ctx, service="core").text
    assert "Status: STOPPED or not running." in text
    assert "No critical errors recorded." in text
    assert "Background process" not in text


def test_service_core_store_error_is_reported(ctx, state):
    ctx.state["core_store"] = FakeStore(fail=RuntimeError("database is locked"))
    text = ServiceDiagnose().run(ctx, service="core").text
    assert "Error while reading the store: database is locked" in text


def test_service_core_own_store_is_closed_even_when_close_fails(ctx, state, monkeypatch):
    import alice.core.store as store_mod

    made: list[FakeStore] = []

    def factory():
        made.append(FakeStore([FakeEvent("error", "boom")], close_fails=True))
        return made[-1]

    monkeypatch.setattr(store_mod, "Store", factory)
    text = ServiceDiagnose().run(ctx, service="core").text
    assert "error: boom" in text
    assert made and made[0].closed


def test_service_bg_procs_shows_log_tails(ctx, state, tmp_path):
    ctx.state["bg_procs"] = {
        21: bg(tmp_path, 21, "server", "\n".join(f"line {i}" for i in range(10)), code=None),
        22: bg(tmp_path, 22, "build", "", code=0),
        23: bg(tmp_path, 23, "lost", None, code=1),
    }
    text = ServiceDiagnose().run(ctx, service="bg_procs", tail_lines=3).text
    assert "Core service" not in text
    assert "--- PID 21 (running) :: server ---\nline 7\nline 8\nline 9" in text and "line 6" not in text
    assert "--- PID 22 (finished (code 0)) :: build ---\n(log empty)" in text
    assert "--- PID 23 (finished (code 1)) :: lost ---\n(log file not found)" in text


def test_service_pid_shows_only_that_process(ctx, state, tmp_path):
    ctx.state["bg_procs"] = {31: bg(tmp_path, 31, "one", "first"), 32: bg(tmp_path, 32, "two", "second")}
    text = ServiceDiagnose().run(ctx, service="32").text
    assert "PID 32" in text and "second" in text
    assert "PID 31" not in text and "first" not in text


def test_service_bg_procs_without_processes(ctx, state):
    assert "No active background processes." in ServiceDiagnose().run(ctx, service="bg_procs").text
    assert "No active background processes." in ServiceDiagnose().run(ctx, service="555").text


def test_service_all_covers_core_and_processes(ctx, state, tmp_path):
    ctx.state["core_store"] = FakeStore()
    ctx.state["bg_procs"] = {41: bg(tmp_path, 41, "watch", "ok")}
    text = ServiceDiagnose().run(ctx).text
    assert "### Core service diagnosis" in text and "--- PID 41 (running) :: watch ---\nok" in text


def test_service_unknown_name_is_empty(ctx, state):
    assert ServiceDiagnose().run(ctx, service="gpu").text == ""


# ---------------------------------------------------------------- test_run


class FakeTestProc:
    """Popen stand-in: records argv, answers communicate() with the given output or a timeout."""

    calls: list[dict[str, Any]] = []

    def __init__(self, argv, **kw):
        type(self).calls.append({"argv": argv, **kw})
        self.pid = 999
        self.returncode = self.code
        self._timed_out = False

    out = b""
    err = b""
    code = 0
    hang = False

    def communicate(self, timeout=None):
        if self.hang and not self._timed_out:
            self._timed_out = True
            raise subprocess.TimeoutExpired("cmd", timeout)
        return self.out, self.err


@pytest.fixture
def fake_proc(monkeypatch):
    killed: list[int] = []

    class Proc(FakeTestProc):
        pass

    Proc.calls = []
    monkeypatch.setattr(diagnostics.subprocess, "Popen", Proc)
    monkeypatch.setattr(diagnostics, "kill_tree", killed.append)
    Proc.killed = killed  # type: ignore[attr-defined]
    return Proc


def test_test_run_pytest_uses_this_python_with_the_path(ctx, fake_proc, monkeypatch):
    monkeypatch.setattr(diagnostics, "IS_WIN", False)
    fake_proc.out = b"========================= 3 passed in 0.50s =========================\n"
    res = TestRun().run(ctx, path="tests/test_a.py")
    (call,) = fake_proc.calls
    assert call["argv"] == [str(diagnostics.runtime.console_python()), "-m", "pytest", "tests/test_a.py"]
    assert call["cwd"] == ctx.cwd and call["creationflags"] == 0
    assert call["env"]["PYTHONIOENCODING"] == "utf-8"
    assert not res.is_error
    assert "### Test summary: pytest tests/test_a.py" in res.text
    assert "3 passed" in res.text and "All tests passed." in res.text


def test_test_run_custom_command_goes_through_bash(ctx, fake_proc, monkeypatch):
    from alice.tools import shell

    monkeypatch.setattr(diagnostics, "IS_WIN", False)
    TestRun().run(ctx, command="npm test --", path="src")
    assert fake_proc.calls[0]["argv"] == shell.shell_argv("npm test -- src")  # the same shell as run_command


def test_test_run_custom_command_goes_through_powershell_on_windows(ctx, fake_proc, monkeypatch):
    monkeypatch.setattr(diagnostics, "IS_WIN", True)
    monkeypatch.setattr(diagnostics, "NO_WINDOW", 0x08000000)
    TestRun().run(ctx, command="dotnet test")
    call = fake_proc.calls[0]
    from alice.tools import shell

    assert call["argv"] == shell.shell_argv("dotnet test")
    assert call["creationflags"] == 0x08000000


def test_test_run_timeout_kills_the_tree(ctx, fake_proc):
    fake_proc.hang = True
    res = TestRun().run(ctx, command="sleepy", timeout=5)
    assert res.is_error
    assert res.text == "TEST TIMEOUT (5 s): sleepy"
    assert fake_proc.killed == [999]


def test_test_run_start_failure_is_a_tool_error(ctx, monkeypatch):
    def refuse(*a, **k):
        raise FileNotFoundError(2, "No such file", "/bin/bash")

    monkeypatch.setattr(diagnostics.subprocess, "Popen", refuse)
    with pytest.raises(ToolError, match="Could not start the tests"):
        TestRun().run(ctx, command="anything")


def test_test_run_failure_blocks_are_shown_with_their_traces(ctx, fake_proc):
    fake_proc.code = 1
    fake_proc.out = (
        "============================= test session starts ==============================\n"
        "tests/test_a.py .F\n"
        "=================================== FAILURES ===================================\n"
        "____________________________ FAILED test_two ____________________________\n"
        "    def test_two():\n"
        ">       assert 1 == 2\n"
        "E       assert 1 == 2\n"
        "=========================== 1 failed, 1 passed in 0.12s ===========================\n"
    ).encode()
    fake_proc.err = b"warning from stderr\n"
    res = TestRun().run(ctx)
    assert res.is_error
    assert "Duration:" in res.text and "Code: 1" in res.text
    assert "1 failed, 1 passed" in res.text
    assert "--- FAILED: test_two ---" in res.text and "E       assert 1 == 2" in res.text
    assert "tests/test_a.py .F" not in res.text  # noise is filtered out


def test_test_run_short_failure_list_without_message(ctx, fake_proc):
    fake_proc.code = 1
    fake_proc.out = (b"ERROR tests/test_b.py\n"
                     b"FAILED tests/test_a.py::test_x - ValueError: bad\n"
                     b"======== 1 failed, 1 error in 1.00s ========\n")
    res = TestRun().run(ctx)
    assert "### Failed tests" in res.text
    assert "- tests/test_b.py\n" in res.text
    assert "- tests/test_a.py::test_x" in res.text and "ValueError: bad" in res.text


def test_test_run_unparsed_error_shows_the_raw_output(ctx, fake_proc):
    fake_proc.code = 2
    fake_proc.out = b"ImportError while loading conftest\n"
    fake_proc.err = b"Traceback: boom\n"
    res = TestRun().run(ctx, command="pytest")
    assert res.is_error
    assert "### Output (there are errors but they couldn't be parsed)" in res.text
    assert "ImportError while loading conftest" in res.text and "[stderr]\nTraceback: boom" in res.text


def test_test_run_summary_without_counts_still_shows(ctx, fake_proc):
    fake_proc.out = b"=================== no tests ran in 0.01s ===================\n"
    fake_proc.code = 5
    res = TestRun().run(ctx)
    assert "no tests ran" in res.text


def test_test_run_without_filter_returns_the_whole_output(ctx, fake_proc):
    fake_proc.out = b"tests/test_a.py ....\nall good\n"
    res = TestRun().run(ctx, filter_noise=False)
    assert not res.is_error
    assert res.text.endswith("tests/test_a.py ....\nall good\n")
    assert res.text.startswith("Test result (code 0):\n")


def test_tools_are_registered():
    assert [t.name for t in diagnostics.TOOLS] == ["app_state", "service_diagnose", "test_run"]


def test_app_state_config_shows_the_brain_chain_as_names(tmp_path, state):
    # The real Config keeps roles.brain as a fallback chain (a list); it used to print as "['model-a', 'model-b']".
    cfg = SimpleNamespace(roles={"brain": ["model-a", "model-b"]})
    text = AppState().run(ToolContext(cwd=tmp_path, config=cfg), section="config").text
    assert "Model: model-a, model-b\n" in text
    assert "[" not in text.split("Model: ", 1)[1].splitlines()[0]


def test_app_state_config_keeps_a_single_model_name(tmp_path, state):
    cfg = SimpleNamespace(roles={"brain": "ollama:qwen3:8b"})
    assert "Model: ollama:qwen3:8b" in AppState().run(ToolContext(cwd=tmp_path, config=cfg), section="config").text


def test_service_log_includes_stderr_of_a_moved_command(ctx, state, tmp_path):
    # A command moved to the background keeps its stderr in a separate file; the error lived only there.
    ctx.state["bg_procs"] = {51: bg(tmp_path, 51, "pip install x", "Collecting x\n", code=1,
                                    err="ERROR: No matching distribution found for x\n")}
    text = ServiceDiagnose().run(ctx, service="51").text
    assert "Collecting x\n[stderr]\nERROR: No matching distribution found for x" in text


def test_service_log_with_only_stderr_is_not_reported_missing(ctx, state, tmp_path):
    ctx.state["bg_procs"] = {52: bg(tmp_path, 52, "tool", None, code=1, err="Traceback: boom\n")}
    text = ServiceDiagnose().run(ctx, service="52").text
    assert "Traceback: boom" in text and "(log file not found)" not in text


def test_service_unknown_pid_says_so(ctx, state, tmp_path):
    ctx.state["bg_procs"] = {53: bg(tmp_path, 53, "server", "up")}
    text = ServiceDiagnose().run(ctx, service="99").text
    assert "No background process with PID 99." in text
    assert "### Background process logs" not in text and "PID 53" not in text


@pytest.mark.parametrize("tail", [0, -5])
def test_service_tail_lines_below_one_shows_the_last_line(ctx, state, tmp_path, tail):
    ctx.state["bg_procs"] = {54: bg(tmp_path, 54, "loop", "a\nb\nc\nd\ne\nf\n")}
    text = ServiceDiagnose().run(ctx, service="54", tail_lines=tail).text
    assert text.endswith("---\nf")


def test_model_facing_text_is_english(ctx, state, fake_proc):
    # Tool results are read by the model, so they stay in English (AGENTS.md).
    assert "Mode: unknown" in AppState().run(ctx, section="mode").text
    fake_proc.code = 1
    fake_proc.out = (b"__________ FAILED test_two __________\nE assert 1 == 2\n"
                     b"========== 1 failed in 0.10s ==========\n")
    text = TestRun().run(ctx).text
    assert "Status: 1 failed" in text and "### Failures" in text
    for turkish in ("Mod:", "bilinmiyor", "Durum", "Hatalar", "Sonucu"):
        assert turkish not in text + AppState().run(ctx, section="mode").text
