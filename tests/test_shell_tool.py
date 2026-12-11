"""run_command, process_* and the process-tree helpers in alice/tools/shell.py: the paths the other shell tests
leave out (sandbox setup errors, Windows-only branches, timeouts that won't die, the process tree on timeout)."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import psutil
import pytest

from alice.tools import shell as sh
from alice.tools.base import DANGER, EXEC, ToolContext, ToolError
from alice.tools.shell import BgProc, FgJob, ProcessOutput, ProcessStop, ProcessWait, RunCommand

PY = f'& "{sys.executable}"' if sys.platform == "win32" else f'"{sys.executable}"'  # PowerShell: & is needed for a quoted exe


@pytest.fixture
def ctx(tmp_path):
    config = MagicMock()
    config.agent = {"tool_output_chars": 4000}
    return ToolContext(cwd=tmp_path, config=config)


def _script(tmp_path: Path, code: str, name: str = "s.py") -> str:
    p = tmp_path / name
    p.write_text(code, encoding="utf-8")
    return f'{PY} "{p}"'


def _no_sandbox(monkeypatch):
    from alice import sandbox

    monkeypatch.setattr(sandbox, "applies", lambda ctx, args: False)


# --- small helpers ------------------------------------------------------------------------------------------------


def test_hidden_startupinfo_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(sh, "IS_WIN", False)
    assert sh.hidden_startupinfo() is None


def test_hidden_startupinfo_hides_the_window_on_windows(monkeypatch):
    class Info:
        dwFlags = 0
        wShowWindow = 5

    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(subprocess, "STARTUPINFO", Info, raising=False)
    monkeypatch.setattr(subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    si = sh.hidden_startupinfo()
    assert si.dwFlags & 1 and si.wShowWindow == 0


@pytest.mark.parametrize(("win", "found", "name"), [
    (True, {"pwsh"}, "pwsh"), (True, set(), "powershell"), (False, {"bash"}, "bash"), (False, set(), "sh"),
])
def test_shell_name(monkeypatch, win, found, name):
    monkeypatch.setattr(sh, "IS_WIN", win)
    monkeypatch.setattr(sh.shutil, "which", lambda n: f"/x/{n}" if n in found else None)
    assert sh.shell_name() == name


def test_shell_argv_posix_falls_back_to_sh(monkeypatch):
    monkeypatch.setattr(sh, "IS_WIN", False)
    monkeypatch.setattr(sh.shutil, "which", lambda n: None)
    assert sh.shell_argv("echo hi") == ["/bin/sh", "-lc", "echo hi"]


def test_env_drops_github_tokens_alice_loaded(monkeypatch):
    from alice import config

    monkeypatch.setenv("GITHUB_TOKEN", "from-dotenv")
    monkeypatch.setenv("GH_TOKEN", "from-user")
    monkeypatch.setattr(config, "LOADED_ENV_KEYS", {"GITHUB_TOKEN"})
    env = sh._env()
    assert "GITHUB_TOKEN" not in env and env["GH_TOKEN"] == "from-user"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_clean_ps_noise_keeps_the_message():
    noisy = ("git : Switched to a new branch 'x'\nAt line:2 char:81\n+ ... git checkout -b x 2>&1 ...\n"
             "+     ~~~~~~~~~~~~~~~~\n    + CategoryInfo          : NotSpecified: (...) [], RemoteException\n"
             "    + FullyQualifiedErrorId : NativeCommandError\nnext line\n")
    assert sh.clean_ps_noise(noisy) == "Switched to a new branch 'x'\nnext line\n"
    assert sh.clean_ps_noise("plain") == "plain"


def test_bgproc_text_joins_stderr_and_cleans_on_windows(monkeypatch, tmp_path):
    log, err = tmp_path / "o.log", tmp_path / "e.log"
    log.write_text("out", encoding="utf-8")
    err.write_text("git : boom\nAt line:1 char:1\n+ git x\n+ ~~~\n    + CategoryInfo : x\n"
                   "    + FullyQualifiedErrorId : NativeCommandError\n", encoding="utf-8")
    monkeypatch.setattr(sh, "IS_WIN", True)
    p = BgProc(1, "c", MagicMock(), log, 0.0, err=err)
    assert p.text() == "out\n[stderr]\nboom\n"


def test_bgproc_text_without_files(tmp_path):
    assert BgProc(1, "c", MagicMock(), tmp_path / "gone.log", 0.0).text() == ""


# --- RunCommand: risk, summary, scheduling ------------------------------------------------------------------------


def test_risk_for():
    rc = RunCommand()
    assert rc.risk_for({"command": "ls"}) == EXEC
    assert rc.risk_for({"command": "ls", "unsandboxed": True}) == DANGER
    assert rc.risk_for({"command": "rm -rf build"}) == DANGER
    assert rc.risk_for({"python": "import os\nos.system('git reset --hard')"}) == DANGER


def test_summary_shows_first_python_line_or_command():
    rc = RunCommand()
    assert rc.summary({"python": "\n\nprint(1)\nprint(2)"}) == "python: print(1)"
    assert rc.summary({"command": "x" * 400}) == "x" * 300


def test_parallel_for_and_exclusive_key(ctx):
    rc = RunCommand()
    assert rc.parallel_for(ctx, {"command": "ls"})
    assert not rc.parallel_for(ctx, {"command": "rm -rf x"})
    assert not rc.parallel_for(ctx, {"command": "ls", "unsandboxed": True})
    ctx.config.agent["parallel_commands"] = False
    assert not rc.parallel_for(ctx, {"command": "ls"})
    assert rc.exclusive_key({"command": "pip install x"}) == "kurulum"
    assert rc.exclusive_key({"command": "cd a; git status"}) == "git"
    assert rc.exclusive_key({"command": "ls"}) == ""


# --- RunCommand.run: argument checks -----------------------------------------------------------------------------


def test_run_rejects_a_missing_folder(ctx):
    with pytest.raises(ToolError, match="folder not found"):
        RunCommand().run(ctx, command="ls", cwd="nope")


@pytest.mark.parametrize(("kw", "msg"), [
    ({"command": ["ls"]}, "must be text"),
    ({"command": "ls", "python": "print(1)"}, "only one of"),
    ({"command": "   "}, "missing required parameter"),
    ({"python": "print(1)", "stdin": "x"}, "python and stdin"),
])
def test_run_argument_errors(ctx, monkeypatch, kw, msg):
    _no_sandbox(monkeypatch)
    with pytest.raises(ToolError, match=msg):
        RunCommand().run(ctx, **kw)


def test_background_refuses_stdin(ctx, monkeypatch):
    _no_sandbox(monkeypatch)
    with pytest.raises(ToolError, match="background process can't take stdin"):
        RunCommand().run(ctx, command="cat", stdin="x", background=True)


def test_python_code_runs_through_stdin(ctx, monkeypatch):
    _no_sandbox(monkeypatch)
    res = RunCommand().run(ctx, python="import sys\nprint('a\"b', sys.argv[-1])")
    assert not res.is_error and 'a"b -' in res.text


# --- RunCommand.run: sandbox -------------------------------------------------------------------------------------


def test_sandbox_setup_error_is_a_tool_error(ctx, monkeypatch):
    from alice import sandbox

    monkeypatch.setattr(sandbox, "applies", lambda ctx, args: True)

    def wrap(argv, wd, ctx):
        raise RuntimeError("no backend")

    monkeypatch.setattr(sandbox, "wrap", wrap)
    with pytest.raises(ToolError, match="sandbox could not be set up.*no backend"):
        RunCommand().run(ctx, command="echo hi")


def _fake_box(monkeypatch, changes=None):
    from alice import gitsafe, sandbox

    monkeypatch.setattr(sandbox, "applies", lambda ctx, args: True)
    monkeypatch.setattr(sandbox, "wrap", lambda argv, wd, ctx: (argv, {"BOXED": "1"}))
    monkeypatch.setattr(sandbox, "scrub_env", lambda env, ctx: {k: v for k, v in env.items() if k != "SECRET_X"})
    monkeypatch.setattr(gitsafe, "snapshot", lambda wd: {"hooks": 1})
    monkeypatch.setattr(gitsafe, "changes", lambda a, b: changes or [])
    monkeypatch.setattr(gitsafe, "warning", lambda ch: "\n[git warning]" if ch else "")


def test_sandboxed_failure_mentions_the_sandbox_and_git_changes(ctx, monkeypatch, tmp_path):
    _fake_box(monkeypatch, changes=["hook added"])
    monkeypatch.setenv("SECRET_X", "s")
    code = "import os, sys; print(os.environ.get('BOXED'), os.environ.get('SECRET_X')); sys.exit(3)"
    res = RunCommand().run(ctx, command=_script(tmp_path, code))
    # PowerShell -Command reports any failing native command as exit code 1
    want = "exit code 1" if sys.platform == "win32" else "exit code 3"
    assert res.is_error and want in res.text and "1 None" in res.text
    assert "[sandbox: the command could write only to" in res.text and res.text.endswith("[git warning]")


def test_sandboxed_read_only_failure_has_no_sandbox_note(ctx, monkeypatch, tmp_path):
    _fake_box(monkeypatch)
    res = RunCommand().run(ctx, command="ls ./not-here")
    assert res.is_error and "[sandbox:" not in res.text


def test_sandboxed_timeout_still_reports_git_changes(ctx, monkeypatch, tmp_path):
    _fake_box(monkeypatch, changes=["config changed"])
    res = RunCommand().run(ctx, command=_script(tmp_path, "import time; time.sleep(30)"), timeout=1)
    assert res.is_error and res.text.startswith("TIMEOUT (1 s)") and res.text.endswith("[git warning]")


# --- RunCommand.run: foreground details --------------------------------------------------------------------------


def test_timeout_kills_with_kill_when_the_tree_does_not_die(ctx, monkeypatch, tmp_path):
    _no_sandbox(monkeypatch)
    real = subprocess.Popen
    killed = []

    class Stubborn(real):
        def wait(self, timeout=None):
            if timeout == 10:
                raise subprocess.TimeoutExpired(self.args, timeout)
            return super().wait(timeout)

        def kill(self):
            killed.append(self.pid)
            super().kill()

    monkeypatch.setattr(sh.subprocess, "Popen", Stubborn)
    monkeypatch.setattr(sh, "kill_console_tree", lambda pid: None)
    res = RunCommand().run(ctx, command=_script(tmp_path, "import time; time.sleep(30)"), timeout=1)
    assert res.is_error and "TIMEOUT" in res.text and killed


def test_log_files_that_cannot_be_removed_are_left(ctx, monkeypatch, tmp_path):
    _no_sandbox(monkeypatch)
    real_unlink = Path.unlink

    def unlink(self, *a, **k):
        if self.name.startswith("alice-cmd-"):
            raise PermissionError("held open")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    res = RunCommand().run(ctx, command=_script(tmp_path, "print('ok')"))
    assert "ok" in res.text and not res.is_error


def test_full_output_file_is_skipped_when_it_cannot_be_written(ctx, monkeypatch, tmp_path):
    _no_sandbox(monkeypatch)
    ctx.config.agent["tool_output_chars"] = 100
    real_mkstemp = sh.tempfile.mkstemp

    def mkstemp(*a, prefix="", **k):
        if prefix == "alice-out-":
            raise OSError("disk full")
        return real_mkstemp(*a, prefix=prefix, **k)

    monkeypatch.setattr(sh.tempfile, "mkstemp", mkstemp)
    res = RunCommand().run(ctx, command=_script(tmp_path, "print('y' * 500)"))
    assert "full output in file" not in res.text


def test_windows_branches_of_a_foreground_run(ctx, monkeypatch, tmp_path):
    _no_sandbox(monkeypatch)
    real = subprocess.Popen
    seen = {}

    def popen(argv, **kw):
        seen.update(kw)
        kw.pop("startupinfo", None)
        return real([sys.executable, "-c", "import sys; sys.stderr.write('x is not a valid statement separator')"], **kw)

    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(sh, "shell_argv", lambda c: ["shell", c])
    monkeypatch.setattr(sh, "hidden_startupinfo", lambda: "hidden")
    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    res = RunCommand().run(ctx, command="a && b")
    assert seen["startupinfo"] == "hidden"
    assert "[hint] This is Windows PowerShell 5.1" in res.text


def test_windows_background_start_flags(ctx, monkeypatch, tmp_path):
    _no_sandbox(monkeypatch)
    real = subprocess.Popen
    seen = {}

    def popen(argv, **kw):
        seen.update(kw)
        kw.pop("startupinfo", None)
        kw.pop("creationflags", None)
        return real([sys.executable, "-c", "print('bg')"], **kw)

    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(sh, "shell_argv", lambda c: ["shell", c])
    monkeypatch.setattr(sh, "hidden_startupinfo", lambda: "hidden")
    monkeypatch.setattr(sh.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    monkeypatch.setattr(sh.time, "sleep", lambda s: None)
    res = RunCommand().run(ctx, command="echo bg", background=True)
    assert seen["startupinfo"] == "hidden" and seen["creationflags"] & 0x200
    assert "start_new_session" not in seen and "started in the background" in res.text
    for p in ctx.state["bg_procs"].values():
        p.popen.wait(10)


@pytest.mark.parametrize(("command", "err", "hint"), [
    ("echo $name: x", "was not followed by a valid variable name character", "${name}"),
    ("@@{a=1}", "Unrecognized token", "hashtable"),
    ('python -c "print(1)"', "SyntaxError: bad", "temporary file"),
    ("ls", "nothing", ""),
])
def test_ps_hint(command, err, hint):
    out = sh._ps_hint(command, err)
    assert (hint in out) if hint else out == ""


# --- process_output / process_stop / process_wait -----------------------------------------------------------------


def _bg(ctx, tmp_path, code, name="bg.py"):
    pop = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL)
    log = tmp_path / f"{name}.log"
    log.write_bytes(b"line one\nline two\n")  # bytes: write_text would turn \n into \r\n on Windows
    p = BgProc(pop.pid, f"cmd {name}", pop, log, time.time())
    ctx.state.setdefault("bg_procs", {})[pop.pid] = p
    return p


def test_process_output_lists_and_tails(ctx, tmp_path):
    out = ProcessOutput()
    assert out.run(ctx).text == "no background processes"
    p = _bg(ctx, tmp_path, "pass")
    p.popen.wait(10)
    listing = out.run(ctx).text
    assert f"pid={p.pid} finished(0) :: cmd bg.py" in listing
    assert out.run(ctx, pid=p.pid, tail_chars=0).text == f"pid={p.pid} finished (code 0)"
    assert out.run(ctx, pid=p.pid, tail_chars=4).text.endswith("two\n")
    assert p.notify is False
    with pytest.raises(ToolError, match="not started by ALICE"):
        out.run(ctx, pid=1)


def test_process_stop_unknown_pid(ctx):
    with pytest.raises(ToolError, match="use process_kill"):
        ProcessStop().run(ctx, pid=12345)


def test_process_stop_kills_a_running_command(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "import time; time.sleep(30)")
    res = ProcessStop().run(ctx, pid=p.pid)
    assert str(p.pid) in res.text and p.popen.poll() is not None and p.notify is False


def test_process_wait_summary_and_errors(ctx):
    w = ProcessWait()
    assert w.summary({"pid": 3, "pattern": "ready"}) == "pid 3 ready"
    assert w.summary({"pid": 3}).startswith("pid 3 ")
    with pytest.raises(ToolError, match="process_output to list them"):
        w.run(ctx, pid=9)


def test_process_wait_bad_pattern(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "pass")
    p.popen.wait(10)
    with pytest.raises(ToolError, match="invalid pattern"):
        ProcessWait().run(ctx, pid=p.pid, pattern="(")
    assert p.waiting == 0


def test_process_wait_stops_when_the_turn_is_cancelled(ctx, tmp_path, monkeypatch):
    p = _bg(ctx, tmp_path, "import time; time.sleep(30)")
    ctx.state["agent"] = SimpleNamespace(cancel=threading.Event())
    ctx.state["agent"].cancel.set()
    try:
        res = ProcessWait().run(ctx, pid=p.pid)
        assert "waiting stopped (the process keeps running)" in res.text
    finally:
        p.popen.kill()
        p.popen.wait()


def test_process_wait_times_out(ctx, tmp_path, monkeypatch):
    p = _bg(ctx, tmp_path, "import time; time.sleep(30)")
    clock = iter([0.0, 0.0, 5.0, 5.0])
    monkeypatch.setattr(sh.time, "monotonic", lambda: next(clock, 10.0))
    monkeypatch.setattr(sh.time, "sleep", lambda s: None)
    try:
        res = ProcessWait().run(ctx, pid=p.pid, pattern="never", timeout=1)
        assert "timeout: still running, pattern not seen" in res.text
    finally:
        p.popen.kill()
        p.popen.wait()


# --- foreground jobs and the background move ---------------------------------------------------------------------


def _bg_ctx(ctx):
    ctx.state["deliver"] = lambda text: None
    return ctx


def test_background_foreground_grace_and_repeat(ctx, tmp_path):
    _bg_ctx(ctx)
    pop = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        job = FgJob(pop, "sleep", tmp_path / "o", tmp_path / "e")
        ctx.state["fg_jobs"] = {pop.pid: job}
        assert sh.background_foreground(ctx, "message", grace=5.0) == [pop.pid]
        assert job.request == "message" and job.request_at > 0
        sh.background_foreground(ctx, "user", grace=2.0)  # a grace request does not replace the first one
        assert job.request == "message"
        sh.background_foreground(ctx, "user")
        assert (job.request, job.request_at) == ("user", 0.0)
    finally:
        pop.kill()
        pop.wait()


def test_background_foreground_needs_a_chat_to_tell(ctx):
    assert sh.background_foreground(ctx, "user") == []


def test_to_background_after_the_chat_closed_kills_the_command(ctx, tmp_path):
    _bg_ctx(ctx)
    ctx.state["procs_closed"] = True
    pop = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    job = FgJob(pop, "sleep", tmp_path / "o", tmp_path / "e", request="user")
    res = sh._to_background(ctx, job, 1000)
    pop.wait(10)
    assert res.is_error and "chat was closed" in res.text and "bg_procs" not in ctx.state


def test_procs_view_and_pending(ctx, tmp_path):
    _bg_ctx(ctx)
    pop = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        ctx.state["fg_jobs"] = {pop.pid: FgJob(pop, "fg", tmp_path / "o", tmp_path / "e")}
        p = _bg(ctx, tmp_path, "pass")
        p.popen.wait(10)
        rows = sh.procs_view(ctx)
        assert rows[0]["state"] == "foreground" and rows[0]["movable"]
        assert rows[1]["state"] == "done" and rows[1]["code"] == 0
        assert not sh.pending(ctx)
    finally:
        pop.kill()
        pop.wait()


def test_kill_foreground_skips_and_swallows_errors(ctx, monkeypatch):
    alive = SimpleNamespace(pid=1, poll=lambda: None)
    skipped = SimpleNamespace(pid=2, poll=lambda: None)
    ctx.state["fg_procs"] = [alive, skipped]
    tried = []

    def boom(pid):
        tried.append(pid)
        raise RuntimeError("gone")

    monkeypatch.setattr(sh, "kill_tree", boom)
    sh.kill_foreground(ctx, skip=[2])
    assert tried == [1]


# --- process trees -----------------------------------------------------------------------------------------------


class FakeProc:
    def __init__(self, pid, kids=(), exe="", fail_kill=False, fail_children=False):
        self.pid, self.kids, self._exe = pid, list(kids), exe
        self.fail_kill, self.fail_children = fail_kill, fail_children
        self.killed = False

    def children(self, recursive=False):
        if self.fail_children:
            raise psutil.NoSuchProcess(self.pid)
        out = []
        for k in self.kids:
            out.append(k)
            if recursive:
                out.extend(k.children(recursive=True))
        return out

    def kill(self):
        if self.fail_kill:
            raise psutil.NoSuchProcess(self.pid)
        self.killed = True

    def exe(self):
        if self._exe == "denied":
            raise psutil.AccessDenied(self.pid)
        return self._exe


def _procs(monkeypatch, *procs):
    table = {p.pid: p for p in procs}

    def process(pid):
        if pid not in table:
            raise psutil.NoSuchProcess(pid)
        return table[pid]

    monkeypatch.setattr(psutil, "Process", process)


def test_kill_tree_ignores_processes_that_are_already_gone(monkeypatch):
    child = FakeProc(2, fail_kill=True)
    parent = FakeProc(1, [child], fail_kill=True)
    _procs(monkeypatch, parent, child)
    sh.kill_tree(1)
    sh.kill_tree(99)


def _pe(tmp_path, subsystem: int, name="a.exe") -> str:
    data = bytearray(4096)
    data[:2] = b"MZ"
    data[0x3C:0x40] = (0x80).to_bytes(4, "little")
    data[0x80:0x84] = b"PE\0\0"
    data[0x80 + 0x5C:0x80 + 0x5E] = subsystem.to_bytes(2, "little")
    p = tmp_path / name
    p.write_bytes(bytes(data))
    return str(p)


def test_is_gui_exe(tmp_path):
    assert sh._is_gui_exe(_pe(tmp_path, 2, "gui.exe"))
    assert not sh._is_gui_exe(_pe(tmp_path, 3, "con.exe"))
    (tmp_path / "text.exe").write_bytes(b"hello")
    assert not sh._is_gui_exe(str(tmp_path / "text.exe"))
    bad_pe = bytearray(b"MZ" + bytes(200))
    (tmp_path / "nope.exe").write_bytes(bytes(bad_pe))
    assert not sh._is_gui_exe(str(tmp_path / "nope.exe"))
    assert not sh._is_gui_exe(str(tmp_path / "missing.exe"))


def test_is_gui_process(monkeypatch, tmp_path):
    monkeypatch.setattr(sh, "IS_WIN", False)
    assert not sh._is_gui_process(FakeProc(5), {5})
    monkeypatch.setattr(sh, "IS_WIN", True)
    assert sh._is_gui_process(FakeProc(5), {5})
    assert sh._is_gui_process(FakeProc(6, exe=_pe(tmp_path, 2)), set())
    assert not sh._is_gui_process(FakeProc(7, exe="denied"), set())


def test_visible_window_pids_off_windows(monkeypatch):
    monkeypatch.setattr(sh, "IS_WIN", False)
    assert sh._visible_window_pids() == set()


def test_visible_window_pids_on_windows(monkeypatch):
    import ctypes.wintypes  # noqa: F401 - imported by the function too

    class User32:
        def IsWindowVisible(self, hwnd):
            return hwnd != 3

        def GetWindowThreadProcessId(self, hwnd, ref):
            ref._obj.value = hwnd * 100

        def EnumWindows(self, cb, lparam):
            for h in (1, 2, 3):
                cb(h, lparam)

    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=User32()), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *a: (lambda fn: fn), raising=False)
    assert sh._visible_window_pids() == {100, 200}


def test_visible_window_pids_survives_a_failed_listing(monkeypatch):
    class User32:
        def EnumWindows(self, cb, lparam):
            raise OSError("no desktop")

    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=User32()), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *a: (lambda fn: fn), raising=False)
    assert sh._visible_window_pids() == set()


def test_kill_console_tree_keeps_windowed_programs(monkeypatch):
    gui_child = FakeProc(31)
    gui = FakeProc(30, [gui_child])
    console = FakeProc(20)
    gone = FakeProc(21, fail_kill=True)
    shell = FakeProc(10, [gui, console, gone])
    _procs(monkeypatch, shell, gui, gui_child, console, gone)
    monkeypatch.setattr(sh, "_visible_window_pids", lambda: {30})
    monkeypatch.setattr(sh, "IS_WIN", True)
    sh.kill_console_tree(10)
    assert shell.killed and console.killed
    assert not gui.killed and not gui_child.killed


def test_kill_console_tree_edge_cases(monkeypatch):
    _procs(monkeypatch)
    sh.kill_console_tree(99)  # already gone
    gui = FakeProc(30, fail_children=True)
    shell = FakeProc(10, [gui], fail_kill=True)

    def children(recursive=False):
        return [gui, gui]  # the same process listed twice

    shell.children = children
    _procs(monkeypatch, shell, gui)
    monkeypatch.setattr(sh, "_visible_window_pids", lambda: {30})
    monkeypatch.setattr(sh, "IS_WIN", True)
    sh.kill_console_tree(10)
    assert not gui.killed


def test_reap_tolerates_a_process_that_will_not_exit():
    pop = MagicMock()
    pop.wait.side_effect = subprocess.TimeoutExpired("x", 5)
    sh._reap(pop)


def test_cleanup_stops_everything(ctx, tmp_path):
    p = _bg(ctx, tmp_path, "import time; time.sleep(30)")
    sh.cleanup(ctx)
    assert ctx.state["procs_closed"] and p.popen.poll() is not None and not p.notify
