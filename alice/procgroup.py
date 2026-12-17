"""ALICE's helper processes live and die with ALICE (#1198).

The long-lived helpers ALICE starts (the model proxy, MCP servers, the headless browsers, the HUD, the local voice
server, the browser bridge) are started through `popen()`: a normal child of this process (no DETACHED_PROCESS, so
Task Manager lists it under ALICE) and a member of one Windows Job Object with KILL_ON_JOB_CLOSE. The job's only
handle is held by this process, so when ALICE quits, crashes or is ended from Task Manager, Windows ends every helper
and everything they started; nothing is left behind.

Only processes ALICE starts itself go in. A helper that was already running before ALICE (a llama-server or
CLIProxyAPI started by hand) is used as it is and never adopted or ended. Programs the user asks ALICE to open
(apps, games, shell commands) don't go through here either, so quitting ALICE never closes them.

The child is created suspended and joins the job before its first instruction runs, so even the processes it starts
at once (Chromium's renderers) are in the job. Off Windows `popen()` is plain `subprocess.Popen`.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from typing import Any

CREATE_SUSPENDED = 0x00000004
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
KILL_ON_JOB_CLOSE = 0x2000
BREAKAWAY_OK = 0x800

log = logging.getLogger(__name__)
_lock = threading.Lock()
# The job handle once made; "failed" once Windows refused, so it isn't asked again for every helper.
_state: dict[str, Any] = {"job": None, "failed": False}


def _kernel32():
    import ctypes
    import ctypes.wintypes

    w = ctypes.wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.CloseHandle.argtypes = [w.HANDLE]
    return k


def job() -> int | None:
    """This process's ALICE job (made on first use); None off Windows or if Windows refused."""
    if sys.platform != "win32" or _state["failed"]:
        return None
    with _lock:
        if _state["job"] is not None:
            return _state["job"]
        import ctypes
        import ctypes.wintypes

        w = ctypes.wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("process_time", w.LARGE_INTEGER), ("job_time", w.LARGE_INTEGER), ("flags", w.DWORD),
                        ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("processes", w.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_ulonglong * 6), ("process_memory", ctypes.c_size_t),
                        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                        ("peak_job", ctypes.c_size_t)]

        try:
            k = _kernel32()
            handle = k.CreateJobObjectW(None, None)  # unnamed: no other process can open it and change its rules
            if not handle:
                _state["failed"] = True
                return None
            info = Extended()
            # A helper may still start a program meant to outlive ALICE by asking for breakaway.
            info.basic.flags = KILL_ON_JOB_CLOSE | BREAKAWAY_OK
            if not k.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                k.CloseHandle(handle)
                _state["failed"] = True
                return None
        except (AttributeError, OSError):
            _state["failed"] = True
            return None
        _state["job"] = handle  # never closed: it goes when this process ends, and the helpers with it
        return handle


def _resume(handle: int) -> None:
    import ctypes

    resume = ctypes.WinDLL("ntdll").NtResumeProcess
    resume.restype = ctypes.c_long  # NTSTATUS: ctypes raises nothing on failure, so it is checked here
    status = resume(ctypes.c_void_p(handle))
    if status < 0:
        raise OSError(f"NtResumeProcess failed: 0x{status & 0xFFFFFFFF:08X}")


def adopt(proc: subprocess.Popen) -> bool:
    """Put a process this process started into the ALICE job. False if it couldn't (it runs on, just not grouped)."""
    j = job()
    handle = getattr(proc, "_handle", None)
    if not j or handle is None:
        return False
    try:
        import ctypes

        return bool(_kernel32().AssignProcessToJobObject(j, ctypes.c_void_p(int(handle))))
    except Exception:  # noqa: BLE001 - ctypes.ArgumentError, TypeError...: never lose the child over its grouping
        return False


def popen(args: Any, **kw: Any) -> subprocess.Popen:
    """`subprocess.Popen` for a helper that belongs to ALICE: an ordinary child of this process, in the ALICE job."""
    if sys.platform != "win32" or job() is None:
        return subprocess.Popen(args, **kw)
    flags = int(kw.pop("creationflags", 0) or 0) & ~(DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB)
    proc = subprocess.Popen(args, creationflags=flags | CREATE_SUSPENDED, **kw)
    if getattr(proc, "_handle", None) is None:
        return proc  # not a real Windows process (a test's stand-in): nothing to join or resume
    try:
        if not adopt(proc):
            # Runs anyway (a helper matters more than its grouping), but it won't end with ALICE: say so.
            log.warning("could not add %s (pid %s) to ALICE's job; it may outlive ALICE", args, proc.pid)
    finally:
        try:
            _resume(int(proc._handle))  # type: ignore[attr-defined]
        except (AttributeError, OSError, ValueError):
            _discard(proc)  # a child that can't be resumed would hang forever, suspended
            raise
    return proc


def _discard(proc: subprocess.Popen) -> None:
    """End a child that never ran and release its handle and pipes now, not whenever the GC gets to them."""
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass  # already gone; the pipes below are closed either way
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass  # already closed or broken: nothing left to release
