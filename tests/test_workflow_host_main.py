"""The workflow host's entry point (alice/workflow/host.py main) run in this process with fake pipes, a result awaited
twice, and the f-string operator count that Python before 3.12 needs (alice/workflow/script.py)."""

from __future__ import annotations

import io
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest

from alice.workflow import host
from alice.workflow.script import _in_braces
from tests.test_workflow_host import done, reply

META = 'META = {"name": "t", "description": "d"}\n'


class _Exit(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _Stdin:
    """Gives its lines, then the end of the pipe (the engine is gone)."""

    def __init__(self, *messages):
        self.lines = [json.dumps(m).encode() + b"\n" for m in messages]
        self.buffer = self

    def readline(self, limit=-1):
        return self.lines.pop(0) if self.lines else b""


def _main(monkeypatch, *messages, out=None, stderr=None):
    out = out if out is not None else io.BytesIO()
    monkeypatch.setattr(host, "_limit", lambda: None)  # never on the test process
    monkeypatch.setattr(sys, "stdin", _Stdin(*messages))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=out))
    if stderr is not None:
        monkeypatch.setattr(sys, "stderr", stderr)

    exits = []

    def leave(code):
        exits.append(code)
        if threading.current_thread() is not threading.main_thread():
            threading.Event().wait()  # the reader thread: parked for good, a daemon
        raise _Exit(code)

    monkeypatch.setattr(host, "os", SimpleNamespace(getpid=os.getpid, _exit=leave))
    with pytest.raises(_Exit) as e:
        host.main()
    assert _until(lambda: len(exits) == 2)  # main's own exit, and the reader's at the end of the pipe
    return e.value.code, out


def _until(cond, secs=10.0):
    import time

    end = time.monotonic() + secs
    while time.monotonic() < end and not cond():
        time.sleep(0.01)
    return cond()


def _start(source, **kw):
    return {"t": "start", "source": source, "name": "t", "args": None, "budget": None, "spent": 0, "ack": False, **kw}


def test_main_says_hello_runs_the_script_and_exits_cleanly(monkeypatch):
    code, out = _main(monkeypatch, _start(META + "return 1 + 1"))
    sent = [json.loads(line) for line in out.getvalue().splitlines()]
    assert code == 0 and sent == [{"t": "hello", "pid": os.getpid()}, {"t": "done", "value": 2}]


def test_main_when_alice_is_gone(monkeypatch):
    class Gone(io.BytesIO):
        def write(self, b):
            if self.tell():  # after the hello: the engine went away while the script ran
                raise BrokenPipeError("the engine closed the pipe")
            return super().write(b)

    code, _out = _main(monkeypatch, _start(META + "return 1"), out=Gone())
    assert code == 0


def test_main_reports_what_broke_on_stderr(monkeypatch):
    errors = io.StringIO()
    monkeypatch.setattr(host.Host, "run", lambda self: (_ for _ in ()).throw(RuntimeError("scheduler broke")))
    code, _out = _main(monkeypatch, _start(META + "return 1"), stderr=errors)
    assert code == 1 and errors.getvalue() == "RuntimeError: scheduler broke\n"


def test_main_survives_a_stderr_that_is_gone(monkeypatch):
    class Closed:
        def write(self, text):
            raise ValueError("I/O operation on closed file")

        def flush(self):
            pass

    monkeypatch.setattr(host.Host, "run", lambda self: (_ for _ in ()).throw(KeyboardInterrupt()))
    code, _out = _main(monkeypatch, _start(META + "return 1"), stderr=Closed())
    assert code == 1


def test_a_result_awaited_twice():
    src = META + 't = agent("a")\nx = await t\ny = await t\nreturn [x, y]'
    assert done(src, replies=[reply(1, "A")]) == ["A", "A"]


# ------------------------------------------------------------------------------------------------ script.py
@pytest.mark.parametrize("text, operators", [
    ('f"{a + b}"', 1),
    ('f"{{literal}} {x}"', 0),  # escaped braces hold no code
    ('f"{x.y(z)}"', 2),
    ('f"{d[k]:>{w}}"', 3),  # "[", ":" and ">"; the nested {w} holds none
    ('f"}}{a*b}"', 1),
    ('f"{a}}}"', 0),
    ("plain text + more", 0),  # outside braces nothing counts
])
def test_operators_inside_fstring_braces(text, operators):
    assert _in_braces(text) == operators


def test_an_annotation_without_a_value_sets_nothing_in_a_loop():
    src = META + ("fs = []\nfor i in range(3):\n    y: int\n    y = i * 10\n    fs.append(lambda: (i, y))\n"
                  "return [f() for f in fs]")
    assert done(src) == [[0, 0], [1, 10], [2, 20]]  # each function keeps its own loop values
