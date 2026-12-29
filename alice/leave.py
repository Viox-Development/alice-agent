"""Ending this process at once, without waiting for ALICE's own threads."""

from __future__ import annotations

import os
import sys


def at_once(code: int = 0) -> None:
    """Like os._exit, and does not return. On Windows os._exit lets every loaded DLL say goodbye while the threads that used
    it have just been cut off, and once one of them crashed there, with all the work done (#1760). TerminateProcess ends the
    process without that; what has to be kept or said is written before this is called, as for os._exit."""
    updater = sys.modules.get("alice.updater")
    if code == 0 and updater is not None:
        try:
            updater.ended_well()
        except Exception:  # noqa: BLE001 - it ends either way
            pass
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel.TerminateProcess(kernel.GetCurrentProcess(), code)
    os._exit(code)
