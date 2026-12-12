"""The workflow engine (alice/workflow/engine.py) at its edges: the Windows job object (with a fake kernel32), a process
that closes its output and lingers, kill and stderr errors, a journal or result file that can't be written, answers too
large to hand over, progress that comes after an agent ended, and run numbers taken by another process."""

from __future__ import annotations

import ctypes
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.workflow import engine, host
from alice.workflow.engine import AgentResult, ScriptError, launch
from tests.test_workflow_engine import META, echo, go


# ------------------------------------------------------------------------------------------------ the Windows job
class _Fn:
    """A kernel32 function: what it returns, and the calls it got."""

    def __init__(self, result):
        self.result, self.calls = result, []
        self.restype = self.argtypes = None

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


def _kernel32(monkeypatch, create=77, open_=55, info=1, assign=1):
    pytest.importorskip("ctypes.wintypes")
    k = SimpleNamespace(CreateJobObjectW=_Fn(create), OpenProcess=_Fn(open_), SetInformationJobObject=_Fn(info),
                        AssignProcessToJobObject=_Fn(assign), CloseHandle=_Fn(1))
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: k, raising=False)
    monkeypatch.setattr(engine.sys, "platform", "win32")
    return k


def test_job_bounds_the_scripts_process(monkeypatch):
    k = _kernel32(monkeypatch)
    assert engine._job(4321) == 77
    monkeypatch.undo()
    assert k.OpenProcess.calls == [(0x0101, False, 4321)]
    job, _kind, info, size = k.SetInformationJobObject.calls[0]
    limits = info._obj  # what ctypes.byref points at
    assert job == 77 and size == ctypes.sizeof(limits)
    assert limits.basic.flags == 0x2000 | 0x400 | 0x100 | 0x8 and limits.basic.processes == 1
    assert limits.process_memory == host.MEMORY
    assert k.AssignProcessToJobObject.calls == [(77, 55)] and k.CloseHandle.calls == [(55,)]  # the job stays open


@pytest.mark.parametrize("fail, closed", [
    (dict(create=0), []),  # no job at all
    (dict(open_=0), [(77,)]),  # the process is gone already: the job is closed again
    (dict(info=0), [(55,), (77,)]),
    (dict(assign=0), [(55,), (77,)]),
])
def test_job_that_cannot_be_set_up_is_closed(monkeypatch, fail, closed):
    k = _kernel32(monkeypatch, **fail)
    assert engine._job(1) is None
    monkeypatch.undo()
    assert k.CloseHandle.calls == closed


def test_close_job(monkeypatch):
    k = _kernel32(monkeypatch)
    engine._close_job(None)
    engine._close_job(77)
    monkeypatch.undo()
    assert k.CloseHandle.calls == [(77,)]


# ------------------------------------------------------------------------------------------------ the script's process
def test_a_process_that_closes_its_output_and_lingers(monkeypatch, tmp_path):
    fake = tmp_path / "fake_host.py"
    fake.write_text("import os, time\nos.close(1)\ntime.sleep(30)", encoding="utf-8")
    monkeypatch.setattr(host, "__file__", str(fake))
    monkeypatch.setattr(engine, "GRACE", 0.3)
    run = go("return 1", timeout=20)
    assert run.status == "failed" and run.error.startswith("the script's process ended (exit code ?)")


def _open_with(monkeypatch, change):
    real = engine.Run._open

    def opened(self):
        proc = real(self)
        change(proc)
        return proc

    monkeypatch.setattr(engine.Run, "_open", opened)


def test_kill_errors_at_the_end_are_ignored(monkeypatch):
    class Stubborn(subprocess.Popen):
        def kill(self):
            super().kill()
            raise OSError("access denied")

    procs = []
    _open_with(monkeypatch, lambda p: (setattr(p, "__class__", Stubborn), procs.append(p)))
    assert go("return 5").value == 5
    procs[0].wait(10)  # the engine skipped its wait after the error


def test_an_unreadable_stderr_is_ignored(monkeypatch):
    class Closed:
        def __init__(self, real):
            self.real = real

        def fileno(self):
            raise ValueError("I/O operation on closed file")

        def close(self):
            self.real.close()

    _open_with(monkeypatch, lambda p: setattr(p, "stderr", Closed(p.stderr)))
    assert go("return 6").value == 6


def test_a_stop_when_the_process_cannot_be_killed():
    gate, started = threading.Event(), threading.Event()

    def slow(call, cancel, progress):
        started.set()
        gate.wait(20)
        return AgentResult(True, text="late")

    run = launch(META + 'await agent("a")\nreturn 1', slow)
    try:
        assert started.wait(20)
        real = run._proc
        run._proc = SimpleNamespace(poll=lambda: None, kill=lambda: (_ for _ in ()).throw(OSError("gone")))
        run.stop()
        assert run.status == "stopped"
        run._proc = real
        real.kill()  # what the stop could not do
    finally:
        gate.set()
        assert run.wait(30)


# ------------------------------------------------------------------------------------------------ agents
def test_progress_after_the_agent_ended_is_ignored():
    late = []

    def spawn(call, cancel, progress):
        late.append(progress)
        return AgentResult(True, text="x")

    run = go('await agent("a")\nreturn 1', spawn)
    late[0]({"last": "too late", "steps": 9, "tokens": 50, "model": "m"})
    a = run.snapshot()["phases"][0]["agents"][0]
    assert (a["last"], a["steps"], a["model"]) == ("", 0, "")


def test_an_answer_too_large_for_the_script(monkeypatch):
    monkeypatch.setattr(host, "MAX_LINE", 200_000)

    def spawn(call, cancel, progress):
        return AgentResult(True, value={"text": "x" * 150_000})

    run = go('r = await agent("a", schema={"type": "object"})\nreturn r is None', spawn)
    assert run.value is True and "the answer is too large" in run.snapshot()["log"][0]


def test_a_journal_that_cannot_be_written(tmp_path):
    def spawn(call, cancel, progress):
        (tmp_path / "j1" / "journal.jsonl").mkdir(exist_ok=True)  # something else took the name
        return AgentResult(True, text="x")

    run = go('return await agent("a")', spawn, home=tmp_path, run_id="j1")
    assert run.value == "x" and any(line.startswith("journal: ") for line in run.snapshot()["log"])
    assert run.snapshot()["resumable"] is True  # counted, though this run cannot be resumed from the file


def test_a_result_file_that_cannot_be_written(tmp_path):
    def spawn(call, cancel, progress):
        (tmp_path / "r1" / "result.json").mkdir(exist_ok=True)
        return AgentResult(True, text="x")

    run = go('return await agent("a")', spawn, home=tmp_path, run_id="r1")
    assert run.status == "done" and any(line.startswith("result.json: ") for line in run.snapshot()["log"])


def test_result_text_of_a_value_that_is_not_json():
    assert engine.Run._result_text(None, {"k": object()}) == "(TypeError)"
    assert engine.Run._result_text(None, None) == ""


# ------------------------------------------------------------------------------------------------ disk and launch
def test_journal_that_cannot_be_read(tmp_path):
    assert engine._read_journal(tmp_path) == []  # a folder
    bad = tmp_path / "journal.jsonl"
    bad.write_bytes(b"\xff\xfe not utf-8")
    assert engine._read_journal(bad) == []


def test_a_run_number_taken_by_another_process(tmp_path, monkeypatch):
    real = Path.mkdir
    raced = []

    def mkdir(self, *a, **k):
        if self.name == "wf1" and not raced:
            raced.append(1)
            real(self, *a, **k)  # the other process was first
            raise FileExistsError(str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    assert engine._new_folder(tmp_path, "") == tmp_path / "wf2"


def test_args_too_large(monkeypatch):
    monkeypatch.setattr(host, "MAX_LINE", 1000)
    with pytest.raises(ScriptError, match="args are too large"):
        launch(META, echo, args="x" * 600)
