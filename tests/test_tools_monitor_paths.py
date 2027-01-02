"""monitor: the paths the end-to-end tests don't reach (validation, sources, _tail and _loop edge cases)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import psutil
import pytest

from alice.tools import monitor as mon
from alice.tools.base import EXEC, READ, ToolContext, ToolError
from alice.tools.monitor import Monitor, Watcher, _deliver, _loop, _tail
from tests.conftest import make_config


def make_ctx(workdir, deliver=None):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    if deliver is not None:
        ctx.state["deliver"] = deliver
    return ctx


def watcher(**kw):
    base = {"id": 1, "kind": "file", "target": "app.log", "pattern": "err", "note": "", "deadline": time.time() + 60}
    base.update(kw)
    return Watcher(**base)


def feed(chunks, ended_after=None):
    """A read() that hands out one chunk per call and reports the end once the chunks run out."""
    items = list(chunks)
    calls = [0]

    def read():
        calls[0] += 1
        text = items.pop(0) if items else ""
        ended = ended_after is not None and calls[0] >= ended_after
        return text, ended

    return read


@pytest.fixture
def fast_wait(monkeypatch):
    """Make the loop's one-second pause instant (the stop event is still honoured)."""
    real = threading.Event.wait

    def wait(self, timeout=None):
        return real(self, 0 if timeout else timeout)

    monkeypatch.setattr(threading.Event, "wait", wait)


# --- Watcher / helpers --------------------------------------------------------------------------------------------


def test_describe_shows_state_hits_and_minutes_left():
    w = watcher(target="x" * 100, deadline=time.time() + 5 * 60 + 30, hits=3)
    text = w.describe()
    assert text.startswith("#1 file " + "x" * 60 + " /err/")
    assert "3 matches" in text and "5 min left" in text and "watching" in text


def test_describe_never_shows_negative_minutes():
    assert "0 min left" in watcher(deadline=time.time() - 600).describe()


def test_deliver_falls_back_to_emit(workdir):
    ctx = make_ctx(workdir)
    assert _deliver(ctx) is ctx.emit
    ctx.state["deliver"] = "not callable"
    assert _deliver(ctx) is ctx.emit
    fn = lambda text: None  # noqa: E731
    ctx.state["deliver"] = fn
    assert _deliver(ctx) is fn


def test_risk_and_summary():
    m = Monitor()
    assert m.risk_for({"action": "start", "kind": "command"}) == EXEC
    assert m.risk_for({"action": "start", "kind": "file"}) == READ
    assert m.risk_for({"action": "list"}) == READ
    assert m.summary({"action": "start", "kind": "file", "target": "y" * 100}) == "start file " + "y" * 60
    assert m.summary({"action": "list"}) == "list"


# --- run(): validation and actions ---------------------------------------------------------------------------------


def test_list_shows_only_live_watches(workdir):
    ctx = make_ctx(workdir)
    live, done = watcher(id=101), watcher(id=102)
    done.stop.set()
    ctx.state["monitors"] = {101: live, 102: done}
    out = Monitor().run(ctx, "list").text
    assert "#101" in out and "#102" not in out


def test_stop_unknown_id(workdir):
    with pytest.raises(ToolError, match="no watch #42"):
        Monitor().run(make_ctx(workdir), "stop", id=42)


def test_stop_marks_the_watch_stopped(workdir):
    ctx = make_ctx(workdir)
    w = watcher(id=103)
    ctx.state["monitors"] = {103: w}
    assert Monitor().run(ctx, "stop", id=103).text == "#103 stopped"
    assert w.stop.is_set() and w.state == "stopped"


def test_unknown_action(workdir):
    with pytest.raises(ToolError, match="unknown action: pause"):
        Monitor().run(make_ctx(workdir), "pause")


def test_bad_kind(workdir):
    with pytest.raises(ToolError, match="kind: process"):
        Monitor().run(make_ctx(workdir), "start", kind="socket", pattern="x")


def test_invalid_pattern(workdir):
    with pytest.raises(ToolError, match="invalid pattern"):
        Monitor().run(make_ctx(workdir), "start", kind="file", target="a.log", pattern="(")


def test_command_needs_pattern(workdir):
    with pytest.raises(ToolError, match="need pattern"):
        Monitor().run(make_ctx(workdir), "start", kind="command", target="echo hi")


def test_file_in_missing_folder(workdir):
    with pytest.raises(ToolError, match="folder not found"):
        Monitor().run(make_ctx(workdir), "start", kind="file", target=str(workdir / "nope" / "a.log"), pattern="x")


def test_process_target_that_is_not_a_number(workdir):
    ctx = make_ctx(workdir)
    ctx.state["bg_procs"] = {}
    with pytest.raises(ToolError, match="no background process abc"):
        Monitor().run(ctx, "start", kind="process", target="abc")


def test_start_clamps_minutes_and_every(workdir, monkeypatch):
    started = []
    monkeypatch.setattr(mon.threading, "Thread", lambda **kw: type("T", (), {"start": lambda s: started.append(kw)})())
    ctx = make_ctx(workdir)
    out = Monitor().run(ctx, "start", kind="file", target=str(workdir / "a.log"), pattern="x", minutes=9999, every=1,
                        once=False)
    w = next(iter(ctx.state["monitors"].values()))
    assert "at most 360 min" in out.text and "when /x/ shows up" in out.text
    assert w.every == 5.0 and w.once is False
    assert 359 * 60 < w.deadline - time.time() <= 360 * 60
    assert started and started[0]["daemon"] is True


# --- sources --------------------------------------------------------------------------------------------------------


def test_process_source_reads_the_log_from_its_start_once_and_sees_the_end(workdir):
    log = workdir / "p.log"
    log.write_text("old line\n", encoding="utf-8", newline="\n")

    class Popen:
        code = None

        def poll(self):
            return self.code

    class Proc:
        notify = True
        err = None

        def __init__(self):
            self.log, self.popen = log, Popen()

    proc = Proc()
    ctx = make_ctx(workdir)
    ctx.state["bg_procs"] = {5: proc}
    read = Monitor._source(ctx, watcher(kind="process", target="5"))
    assert proc.notify is False
    assert read() == ("old line\n", False)  # written before the watch began (#1874)
    assert read() == ("", False)
    with open(log, "a", encoding="utf-8", newline="\n") as f:
        f.write("new line\n")
    proc.popen.code = 0
    assert read() == ("new line\n", True)


def test_process_source_when_log_not_written_yet(workdir):
    class Proc:
        notify = True
        log = workdir / "later.log"
        err = None
        popen = type("P", (), {"poll": lambda self: None})()

    ctx = make_ctx(workdir)
    ctx.state["bg_procs"] = {6: Proc()}
    read = Monitor._source(ctx, watcher(kind="process", target="6"))
    Proc.log.write_text("hello\n", encoding="utf-8", newline="\n")
    assert read() == ("hello\n", False)


def test_file_source_starts_at_the_current_end(workdir):
    log = workdir / "a.log"
    log.write_text("before\n", encoding="utf-8", newline="\n")
    read = Monitor._source(make_ctx(workdir), watcher(target=str(log)))
    with open(log, "a", encoding="utf-8", newline="\n") as f:
        f.write("after\n")
    assert read() == ("after\n", False)


def test_file_source_for_a_file_that_does_not_exist_yet(workdir):
    log = workdir / "b.log"
    read = Monitor._source(make_ctx(workdir), watcher(target=str(log)))
    assert read() == ("", False)
    log.write_text("first\n", encoding="utf-8", newline="\n")
    assert read() == ("first\n", False)


def test_command_source_runs_throttled(workdir, monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(kw)
        return subprocess.CompletedProcess(argv, 0, b"out ", "err ç".encode())

    clock = [1000.0]
    monkeypatch.setattr(mon, "_run", fake_run)
    monkeypatch.setattr(mon.time, "monotonic", lambda: clock[0])
    read = Monitor._source(make_ctx(workdir), watcher(kind="command", target="echo hi", every=10.0))
    assert read() == ("out err ç", False)
    assert calls[0]["cwd"] == str(workdir) and calls[0]["timeout"] == 40
    clock[0] += 5
    assert read() == ("", False) and len(calls) == 1  # too soon
    clock[0] += 6
    read()
    assert len(calls) == 2


def test_command_source_timeout_capped_at_two_minutes(workdir, monkeypatch):
    seen = []
    monkeypatch.setattr(mon, "_run",
                        lambda argv, **kw: seen.append(kw["timeout"]) or subprocess.CompletedProcess(argv, 0, b"", b""))
    # A fresh CI machine can have a monotonic clock below `every`, which would skip the first run.
    monkeypatch.setattr(mon.time, "monotonic", lambda: 1_000_000.0)
    Monitor._source(make_ctx(workdir), watcher(kind="command", target="x", every=300.0))()
    assert seen == [120]


@pytest.mark.parametrize("exc", [OSError("no shell"), subprocess.TimeoutExpired("x", 1)])
def test_command_source_swallows_failures(workdir, monkeypatch, exc):
    def boom(argv, **kw):
        raise exc

    monkeypatch.setattr(mon, "_run", boom)
    assert Monitor._source(make_ctx(workdir), watcher(kind="command", target="x"))() == ("", False)


def test_a_command_gives_its_output_and_exit_code(workdir):
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    r = mon._run([sys.executable, "-c", code], cwd=str(workdir), env=dict(os.environ), timeout=60)
    assert (r.returncode, r.stdout.strip(), r.stderr.strip()) == (3, b"out", b"err")


def test_a_command_past_its_timeout_is_stopped_with_what_it_started(workdir, monkeypatch):
    """The program a shell starts keeps the output open: subprocess.run waited for it, past any timeout (#1974)."""
    note = workdir / "child.txt"
    child = "import time; time.sleep(600)"
    code = (f"import subprocess, sys, pathlib; p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
            f"t = pathlib.Path({str(note)!r} + '.new'); t.write_text(str(p.pid)); t.replace({str(note)!r}); p.wait()")
    real = subprocess.Popen.wait

    def wait(self, timeout=None):
        if timeout != 77:
            return real(self, timeout)
        end = time.time() + 60
        while not note.exists() and time.time() < end:
            time.sleep(0.02)
        raise subprocess.TimeoutExpired("x", timeout)  # the time is over as soon as the child is there

    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    with pytest.raises(subprocess.TimeoutExpired):
        mon._run([sys.executable, "-c", code], cwd=str(workdir), env=dict(os.environ), timeout=77)

    def runs() -> bool:
        try:
            return psutil.Process(int(note.read_text())).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:  # it may go at any moment, also between two lines here
            return False

    end = time.time() + 10
    while runs() and time.time() < end:
        time.sleep(0.02)
    assert not runs()


# --- _tail ----------------------------------------------------------------------------------------------------------


def test_tail_missing_file(workdir):
    pos = [0]
    assert _tail(workdir / "missing.log", pos) == "" and pos == [0]


def test_tail_rewritten_file_starts_over(workdir):
    f = workdir / "r.log"
    f.write_text("a long first version\n", encoding="utf-8", newline="\n")
    pos = [f.stat().st_size]
    f.write_text("short\n", encoding="utf-8", newline="\n")
    assert _tail(f, pos) == "short\n" and pos == [6]
    assert _tail(f, pos) == ""


def test_tail_reads_at_most_a_megabyte_per_call(workdir):
    f = workdir / "big.log"
    f.write_bytes(b"x" * 1_500_000)
    pos = [0]
    assert len(_tail(f, pos)) == 1_000_000
    assert len(_tail(f, pos)) == 500_000


def test_tail_replaces_bad_bytes(workdir):
    f = workdir / "bin.log"
    f.write_bytes(b"ok \xff\n")
    assert _tail(f, [0]) == "ok �\n"


# --- _loop ----------------------------------------------------------------------------------------------------------


def test_loop_once_delivers_the_first_match_and_stops(fast_wait):
    got = []
    w = watcher(note="fix it")
    _loop(w, feed(["info\nERR one\n"]), mon.re.compile("err", mon.re.I), got.append)
    assert w.state == "matched" and w.stop.is_set() and w.hits == 1
    assert got == ["[Watch #1] file app.log: /err/ seen.\nERR one\nNote: fix it"]


def test_loop_match_split_across_chunks(fast_wait):
    got = []
    w = watcher()
    _loop(w, feed(["ER", "R here\n"]), mon.re.compile("err", mon.re.I), got.append)
    assert "ERR here" in got[0]


def test_loop_without_pattern_reports_the_process_end_with_its_last_lines(fast_wait):
    got = []
    w = watcher(kind="process", target="7", pattern="")
    lines = "".join(f"line {i}\n" for i in range(30))
    _loop(w, feed([lines], ended_after=1), None, got.append)
    assert w.state == "process ended" and w.stop.is_set()
    assert got[0].startswith("[Watch #1] process 7: process ended.\n")
    assert "line 29" in got[0] and "line 15" in got[0] and "line 14" not in got[0]
    assert "pattern not seen" not in got[0]


def test_loop_process_end_without_the_pattern(fast_wait):
    got = []
    w = watcher(kind="process", target="7")
    _loop(w, feed(["building\n"], ended_after=1), mon.re.compile("err", mon.re.I), got.append)
    assert "process ended (pattern not seen)" in got[0] and "building" in got[0]


def test_loop_time_runs_out(fast_wait):
    got = []
    w = watcher(deadline=time.time() - 1, note="n")
    _loop(w, feed([]), mon.re.compile("err"), got.append)
    assert w.state == "time ran out" and w.stop.is_set()
    assert got == ["[Watch #1] file app.log: time ran out, /err/ not seen.\nNote: n"]


def test_loop_stops_when_asked(fast_wait):
    got = []
    w = watcher()
    w.stop.set()
    _loop(w, feed(["ERR\n"]), mon.re.compile("err", mon.re.I), got.append)
    assert got == [] and w.hits == 0


def test_loop_many_matches_keep_the_last_ten(fast_wait):
    got = []
    w = watcher()
    text = "".join(f"err {i}\n" for i in range(25))
    _loop(w, feed([text]), mon.re.compile("err", mon.re.I), got.append)
    assert w.hits == 25
    body = got[0].splitlines()[1:]
    assert body == [f"err {i}" for i in range(15, 25)]


def test_loop_repeat_mode_batches_matches(fast_wait, monkeypatch):
    got = []
    clock = [1000.0]
    monkeypatch.setattr(mon.time, "monotonic", lambda: clock[0])
    w = watcher(once=False)
    chunks = ["err a\n", "err b\n", "err c\n"]

    def read():
        if not chunks:
            w.stop.set()
            return "", False
        text = chunks.pop(0)
        if text == "err c\n":
            clock[0] += 31  # the batch window has passed
        return text, False

    _loop(w, read, mon.re.compile("err", mon.re.I), got.append)
    assert w.hits == 3 and w.state == "watching"
    assert len(got) == 2
    assert got[0].endswith("err a")
    assert got[1].endswith("err b\nerr c")
