import sys

import pytest
from pathlib import Path
from unittest.mock import MagicMock

from alice.tools.base import ToolContext
from alice.tools.shell import RunCommand


@pytest.fixture
def ctx(tmp_path):
    config = MagicMock()
    config.agent = {"tool_output_chars": 200}
    return ToolContext(cwd=tmp_path, config=config)


def _script(tmp_path: Path, code: str) -> str:
    """Write the code to a temporary .py file and return the command that runs it.

    'py -3' is not available on Ubuntu; inline -c breaks the quotes in PowerShell. A script file works on both sides.
    """
    p = tmp_path / "script.py"
    p.write_text(code, encoding="utf-8")
    # PowerShell does not treat a quoted path alone as a command (UnexpectedToken): on Windows the '&' call
    # operator is needed, while bash needs a plain path.
    call = f'& "{sys.executable}" "{p}"' if sys.platform == "win32" else f'"{sys.executable}" "{p}"'
    return call


def test_output_truncated_and_dumped_to_file(ctx, tmp_path):
    res = RunCommand().run(ctx, command=_script(tmp_path, "print('x' * 3000)"), timeout=60)
    assert "characters cut" in res.text
    assert "full output in file:" in res.text
    dump = res.text.split("full output in file:")[1].split(" - ")[0].strip()
    assert Path(dump).exists() and Path(dump).stat().st_size > 2000


def test_no_dump_when_output_fits(ctx, tmp_path):
    res = RunCommand().run(ctx, command=_script(tmp_path, "print('kisa')"), timeout=60)
    assert "kisa" in res.text and "tam çıktı dosyada:" not in res.text


def test_windows_argv_puts_command_on_own_line_not_encoded(monkeypatch):
    # Setup on its own line, -Command as plain text: PowerShell's error position points at the user's command and
    # stderr is not wrapped in CLIXML (see shell_argv comment, 2026-11-13 session).
    import alice.tools.shell as sh
    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(sh.shutil, "which", lambda n: None)  # no pwsh -> powershell
    argv = sh.shell_argv("gh api x --jq .content")
    assert argv[0] == "powershell"
    assert "-EncodedCommand" not in argv and "-Command" in argv
    script = argv[-1]
    assert script.startswith("[Console]::OutputEncoding")
    # the user's command comes after the setup line, on its own line
    assert script.split("\n", 1)[1] == "gh api x --jq .content"


@pytest.mark.parametrize(("has_console", "hidden"), [(False, True), (True, False)])
def test_windows_argv_hides_powershell_only_without_a_console(monkeypatch, has_console, hidden):
    # #1073: from the console-less core, PowerShell hides any window it is given (-WindowStyle Hidden). From a
    # terminal it shares the user's window, which it must not hide.
    import alice.tools.shell as sh
    from alice import winconsole
    monkeypatch.setattr(sh, "IS_WIN", True)
    monkeypatch.setattr(sh.shutil, "which", lambda n: None)
    monkeypatch.setattr(winconsole, "has_console", lambda: has_console)
    argv = sh.shell_argv("echo hi")
    assert (argv[argv.index("-NonInteractive") + 1:argv.index("-NonInteractive") + 3] == ["-WindowStyle", "Hidden"]) \
        is hidden
    assert ("-WindowStyle" in argv) is hidden and argv[-2] == "-Command"


# The timeout has to cover starting the shell, then Python, then the child before it fires. On a busy Windows runner
# PowerShell plus two interpreter starts took longer than 4 s: the command timed out before the child existed and
# the test failed reading a pid file that was never written (seen on PR #921, passed on rerun).
SLEEPER_TIMEOUT = 15 if sys.platform == "win32" else 4


def _spawn_sleeper_script(tmp_path: Path, pidfile: Path) -> str:
    # The pid goes to a temp file first and is renamed into place, so the test never reads a half-written number.
    code = (
        "import os, subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open(r'{pidfile}.tmp', 'w').write(str(c.pid))\n"
        f"os.replace(r'{pidfile}.tmp', r'{pidfile}')\n"
        "time.sleep(60)\n"
    )
    return _script(tmp_path, code)


def _child_pid(pidfile: Path) -> int:
    assert pidfile.exists(), f"the command timed out before it started its child; raise SLEEPER_TIMEOUT ({SLEEPER_TIMEOUT} s)"
    return int(pidfile.read_text())


def _wait_gone(pid: int, secs: float = 10) -> bool:
    import time

    import psutil
    end = time.monotonic() + secs
    while time.monotonic() < end:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.2)
    return False


def test_timeout_kills_console_children(ctx, tmp_path):
    # On timeout, not only the shell but also the hung console child processes must die.
    pidfile = tmp_path / "child.pid"
    res = RunCommand().run(ctx, command=_spawn_sleeper_script(tmp_path, pidfile), timeout=SLEEPER_TIMEOUT)
    assert res.is_error and "TIMEOUT" in res.text
    child = _child_pid(pidfile)
    assert _wait_gone(child)


def test_timeout_keeps_gui_children(ctx, tmp_path, monkeypatch):
    # A windowed program (here the sleeping child process, which counts as GUI) stays open on timeout.
    import psutil

    import alice.tools.shell as sh
    pidfile = tmp_path / "child.pid"
    monkeypatch.setattr(sh, "_is_gui_process", lambda proc, wp: pidfile.exists() and proc.pid == int(pidfile.read_text()))
    RunCommand().run(ctx, command=_spawn_sleeper_script(tmp_path, pidfile), timeout=SLEEPER_TIMEOUT)
    child = _child_pid(pidfile)
    try:
        assert psutil.Process(child).is_running()
    finally:
        sh.kill_tree(child)


@pytest.mark.skipif(sys.platform != "win32", reason="PE alt sistemi yalnız Windows'ta")
def test_is_gui_exe_reads_pe_subsystem():
    import alice.tools.shell as sh
    exe = Path(sys.executable)
    assert sh._is_gui_exe(str(exe)) is False  # python.exe is a console app
    pyw = exe.with_name("pythonw.exe")
    if pyw.exists():
        assert sh._is_gui_exe(str(pyw)) is True


def test_process_output_tail_chars_zero_or_negative_returns_no_output(ctx, tmp_path):
    # data[-0:] used to return the entire log.
    import time

    from alice.tools.shell import BgProc, ProcessOutput
    log = tmp_path / "bg.log"
    log.write_text("satir1\nsatir2\nSON", encoding="utf-8")
    pop = MagicMock()
    pop.poll.return_value = 0
    pop.returncode = 0
    ctx.state["bg_procs"] = {42: BgProc(42, "x", pop, log, time.time())}
    po = ProcessOutput()
    assert po.run(ctx, pid=42, tail_chars=3).text.endswith("SON")
    for n in (0, -5):
        assert po.run(ctx, pid=42, tail_chars=n).text == "pid=42 finished (code 0)"


def test_python_snippet_runs_under_console_python_not_pythonw(ctx, tmp_path, monkeypatch):
    # #1073, caught live: the core (pythonw) ran a background task's snippet as `pythonw -X utf8 -`. pythonw has no
    # console, so the `python scripts/ui_shots_server.py` and `node` it started each opened a visible Windows Terminal
    # window. Under python.exe (started with CREATE_NO_WINDOW) the snippet gets a hidden console its children share.
    import subprocess

    from alice import runtime
    pyw = tmp_path / "py" / "pythonw.exe"
    pyw.parent.mkdir()
    pyw.write_text("")
    (pyw.parent / "python.exe").write_text("")
    monkeypatch.setattr(runtime, "python", lambda: pyw)
    started = []

    class Stop(Exception):
        pass

    def popen(argv, **kw):
        started.append(argv)
        raise Stop

    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(Stop):
        RunCommand().run(ctx, python="print(1)")
    assert started[0][0] == str(pyw.parent / "python.exe")
    assert started[0][1:] == ["-X", "utf8", "-"]
