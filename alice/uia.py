"""Before the first `pywinauto` import (Windows).

pywinauto loads `win32ui`, pywin32's window library, for a few things ALICE never uses. While that one is being set up it lets
other threads run, and a garbage collection in one of them then walks into its half made objects: the whole process ends with an
access violation (#1743). On GitHub's Windows that was 24 of 29 starts with a thread that collects all the time.

So it is loaded here first, with the collector off for as long as that takes. After that pywinauto finds it loaded.
"""

from __future__ import annotations

import gc
import sys
import threading

_lock = threading.Lock()
_loaded = False
_made = False
MOST = 20_000  # ms to wait for another process that is writing the module


def made() -> None:
    """comtypes writes the Python module for UI Automation the first time it is asked for, into a folder every process
    shares. When ALICE's processes started together after an install, one could read what another was still writing and went
    without UI Automation (4 of 1000 such starts, #1760). So one of them writes and the others wait for it."""
    global _made
    if _made or sys.platform != "win32":
        return
    import ctypes

    if not hasattr(ctypes, "WinDLL"):  # a test that only says it is Windows
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    for f in (kernel.WaitForSingleObject, kernel.ReleaseMutex, kernel.CloseHandle):
        f.argtypes = [ctypes.c_void_p] + ([ctypes.c_uint] if f is kernel.WaitForSingleObject else [])
    turn = kernel.CreateMutexW(None, False, "Local\\ALICE-comtypes")
    mine = bool(turn) and kernel.WaitForSingleObject(turn, MOST) in (0, 0x80)  # 0x80: whoever had it is gone
    try:
        import comtypes.client

        comtypes.client.GetModule("UIAutomationCore.dll")
    except Exception:  # noqa: BLE001 - not there: whoever needs it says so itself
        pass
    finally:
        _made = True
        if mine:
            kernel.ReleaseMutex(turn)
        if turn:
            kernel.CloseHandle(turn)


def ready() -> None:
    """Call it before `from pywinauto import ...`; tests/test_uia_load.py looks that every place does."""
    global _loaded
    if _loaded or sys.platform != "win32":
        return
    with _lock:
        if _loaded:
            return
        on = gc.isenabled()
        gc.disable()
        try:
            import win32ui  # type: ignore[import-not-found,import-untyped]  # noqa: F401
        except Exception:  # noqa: BLE001 - not there: then pywinauto says so itself
            pass
        finally:
            _loaded = True
            if on:
                gc.enable()
        made()
