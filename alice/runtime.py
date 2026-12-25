"""ALICE's single Python.

ALICE used to start from two environments on the same machine: the shortcut venv on Windows startup, or system Python when
started manually or from an app. Because packages varied between environments, a feature was sometimes present and sometimes
missing (like OCR). Here, the Python that the core runs on is recorded once (~/.alice/python.json); a core started from another
Python restarts itself with the recorded one, and the startup shortcut and background launches always use it too.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REEXEC_ENV = "ALICE_REEXEC"  # restarted process should not redirect again (prevent loop)
# alice.winlauncher.ROLES, lower case, and the app launcher's name until 0.9.0
LAUNCHERS = ("alice-app.exe", "alice-core.exe", "alice-helper.exe", "alice.exe")


def _path() -> Path:
    from alice.config import alice_home

    return alice_home() / "python.json"


def gui_python(exe: str | Path) -> Path:
    """The counterpart that doesn't open a console window (pythonw.exe on Windows). A named launcher (alice-core.exe)
    maps back to pythonw.exe too: that is what gets recorded, the launchers are derived from it."""
    exe = Path(exe)
    if sys.platform == "win32":
        w = exe.with_name("pythonw.exe")
        if w.exists():
            return w
    return exe


def console_python(exe: str | Path | None = None) -> Path:
    """The console counterpart (python.exe next to pythonw.exe) for code that isn't ALICE's own (#1073).

    pythonw.exe is a GUI program: Windows gives it no console, not even the hidden one CREATE_NO_WINDOW makes. ALICE's
    own processes import `alice.winconsole`, which hides every console program they start, but a snippet, pip, ruff or
    pytest run under pythonw does not, so each console program it starts (python, node, git, a compiler) opens a new,
    visible window; with Windows Terminal as the default terminal that window is a whole Terminal. Under python.exe,
    started with CREATE_NO_WINDOW, the child gets a hidden console of its own and its children share it.
    Default: the running interpreter."""
    exe = Path(exe or sys.executable)
    if exe.name.lower() in LAUNCHERS:  # ALICE's named copies of pythonw.exe (alice.winlauncher) are GUI programs too
        exe = exe.with_name("pythonw.exe")
    if exe.name.lower() == "pythonw.exe":
        con = exe.with_name("python.exe")
        if con.is_file():
            return con
    return exe


def canonical() -> Path | None:
    """The recorded Python (if still present)."""
    try:
        p = Path(json.loads(_path().read_text(encoding="utf-8"))["python"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return p if p.exists() else None


def remember(exe: str | Path | None = None) -> Path:
    p = gui_python(exe or sys.executable)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"python": str(p)}, ensure_ascii=False), encoding="utf-8")
    return p


def python() -> Path:
    """Core and helper processes are started with this: the recorded one, or current if none."""
    return canonical() or gui_python(sys.executable)


def same(a: str | Path, b: str | Path) -> bool:
    """Are they the same environment (python.exe and pythonw.exe in the same folder: same)."""
    try:
        return Path(a).resolve().parent == Path(b).resolve().parent
    except OSError:
        return False


def redirect_core(argv: list[str], popen=subprocess.Popen) -> bool:
    """If core started with a Python other than the recorded one, restart with the recorded one; returns True if restarted
    (this process should exit). If no record on first run, saves current Python."""
    if os.environ.get(REEXEC_ENV):
        return False
    want = canonical()
    if want is None:
        remember()
        return False
    if same(want, sys.executable):
        return False
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "cwd": str(Path.home()), "env": {**os.environ, REEXEC_ENV: "1"}}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    popen([str(want), "-m", "alice", "core", *argv], **kwargs)
    return True
