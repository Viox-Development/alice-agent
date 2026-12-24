"""alice/leave.py: ending a process at once (#1760)."""

import ctypes
import os
import subprocess
import sys
import types

import pytest

from alice import leave


def test_the_process_ends_at_once_with_its_code():
    code = ("import atexit, sys, threading, time\nfrom alice import leave\n"
            "atexit.register(lambda: print('goodbye', flush=True))\n"
            "threading.Thread(target=time.sleep, args=(60,)).start()\nprint('done', flush=True)\nleave.at_once(7)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout.split()) == (7, ["done"]), r.stderr


def test_on_windows_no_dll_is_asked_for_its_goodbye(monkeypatch):
    class Gone(Exception):
        pass

    def terminate(process, code):
        raise Gone(process, code)

    def own():
        return -1

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: types.SimpleNamespace(GetCurrentProcess=own, TerminateProcess=terminate), raising=False)
    monkeypatch.setattr(os, "_exit", lambda code: pytest.fail("os._exit runs every DLL's goodbye"))
    with pytest.raises(Gone) as e:
        leave.at_once(3)
    assert e.value.args == (-1, 3)
