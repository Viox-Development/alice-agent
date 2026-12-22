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
