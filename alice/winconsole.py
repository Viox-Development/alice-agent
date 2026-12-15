"""No console window pops up when ALICE starts a program on Windows.

The core runs without a console (pythonw.exe, DETACHED_PROCESS). When a process with no console starts a console
program (cmd, PowerShell, git, python.exe), Windows gives that program a new, visible console window, and it takes the
foreground: over a fullscreen game it knocks the player out (#992). Passing CREATE_NO_WINDOW at every call site never
held: ~70 places start processes, third-party libraries start their own, and each new one forgot it.

So the rule lives in one place: `_winapi.CreateProcess`, which subprocess, asyncio and multiprocessing all call. Only
console programs are affected (Windows ignores these flags for GUI programs), so apps ALICE opens on purpose still show.
"""

from __future__ import annotations

import sys
from typing import Any, Callable

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
DETACHED_PROCESS = 0x00000008

FLAGS_ARG = 5  # _winapi.CreateProcess(app, cmdline, proc_attrs, thread_attrs, inherit, flags, env, cwd, startupinfo)


def hidden_flags(flags: int, has_console: bool) -> int:
    """The creation flags that keep a console child from opening a window of its own.

    * CREATE_NEW_CONSOLE is an explicit request for a visible console: left as is.
    * DETACHED_PROCESS becomes CREATE_NO_WINDOW: a detached child has no console, so each console program it starts
      would get a new visible window; with a hidden console of its own its children share that instead.
    * With no console here, CREATE_NO_WINDOW is added. With one (ALICE started from a terminal) nothing changes: the
      child shares that console and prints there, as it always did.
    """
    flags = int(flags or 0)
    if flags & CREATE_NEW_CONSOLE:
        return flags
    if flags & DETACHED_PROCESS:
        return (flags & ~DETACHED_PROCESS) | CREATE_NO_WINDOW
    if not has_console:
        return flags | CREATE_NO_WINDOW
    return flags


def wrap(create: Callable[..., Any], has_console: Callable[[], bool]) -> Callable[..., Any]:
    """`create` (a CreateProcess) with `hidden_flags` applied to its flags argument."""
    if getattr(create, "_alice_no_window", False):
        return create

    def create_process(*args: Any) -> Any:
        if len(args) > FLAGS_ARG:
            args = (*args[:FLAGS_ARG], hidden_flags(args[FLAGS_ARG], has_console()), *args[FLAGS_ARG + 1:])
        return create(*args)

    create_process._alice_no_window = True  # type: ignore[attr-defined]
    create_process.__wrapped__ = create  # type: ignore[attr-defined]
    return create_process


def has_console() -> bool:
    """Is a console attached to this process (python.exe in a terminal, or a hidden one from CREATE_NO_WINDOW)?
    pythonw.exe and DETACHED_PROCESS have none. Asked on every start: a process can attach or free one later."""
    import ctypes

    try:
        buf = (ctypes.c_uint32 * 1)()
        return bool(ctypes.windll.kernel32.GetConsoleProcessList(buf, 1))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False


def install() -> bool:
    """Wrap `_winapi.CreateProcess` (Windows only, once per process). True if it is wrapped now."""
    if sys.platform != "win32":
        return False
    import _winapi  # type: ignore[import-not-found]

    # Looked up on each start rather than bound here, so a test can stand in for the console check.
    _winapi.CreateProcess = wrap(_winapi.CreateProcess, lambda: has_console())
    return True
