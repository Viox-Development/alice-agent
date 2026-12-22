"""Take the ability to start programs away from this process and everything it will ever start (Linux).

For an account whose server owner hasn't allowed commands (hosts.is_limited): the lists of tools leave them out, and this
makes sure of it. The kernel refuses execve() with EPERM from here on, and no process can undo that. Whatever the person
or their model writes to their disk (a hook, a git setting, a plugin) never runs.
"""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import threading

_PR_SET_NO_NEW_PRIVS, _PR_SET_SECCOMP, _FILTER = 38, 22, 2
_ALLOW, _REFUSE = 0x7FFF0000, 0x00050000 | 1  # SECCOMP_RET_ALLOW; SECCOMP_RET_ERRNO with EPERM
# machine: (its name for the kernel, execve, execveat)
_MACHINES = {"x86_64": (0xC000003E, 59, 322), "aarch64": (0xC00000B7, 221, 281)}
_OTHER_ABI = 0x40000000  # x86-64's second set of numbers (x32) begins here; every real call is far below
_LOAD, _EQUAL, _FROM, _RETURN = 0x20, 0x15, 0x35, 0x06  # BPF: LD|W|ABS, JMP|JEQ|K, JMP|JGE|K, RET|K


class _Step(ctypes.Structure):
    _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]


class _Program(ctypes.Structure):
    _fields_ = [("len", ctypes.c_uint16), ("filter", ctypes.POINTER(_Step))]


def steps(machine: str) -> list[tuple[int, int, int, int]]:
    """The filter: another machine's calls, x32's and the two that start a program are refused; the rest is allowed."""
    arch, execve, execveat = _MACHINES[machine]
    return [(_LOAD, 0, 0, 4), (_EQUAL, 0, 5, arch), (_LOAD, 0, 0, 0), (_FROM, 3, 0, _OTHER_ABI), (_EQUAL, 2, 0, execve),
            (_EQUAL, 1, 0, execveat), (_RETURN, 0, 0, _ALLOW), (_RETURN, 0, 0, _REFUSE)]


def works() -> bool:
    """Can this process start a program?"""
    try:
        return subprocess.run(["/bin/true"], timeout=20, check=False).returncode == 0
    except PermissionError:
        return False


def forbid() -> None:
    """RuntimeError when it can't be done: then nothing of the person's may be started. Only at the start of the process:
    it covers this thread and what it starts from here on."""
    machine = platform.machine()
    if machine not in _MACHINES or not hasattr(os, "fork"):
        raise RuntimeError(f"programs can't be forbidden on {machine}")
    if threading.active_count() != 1 or len(os.listdir("/proc/self/task")) != 1:
        raise RuntimeError("other threads run already")
    code = steps(machine)
    program = _Program(len(code), (_Step * len(code))(*(_Step(*s) for s in code)))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, *[ctypes.c_ulong] * 4]
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0 \
            or libc.prctl(_PR_SET_SECCOMP, _FILTER, ctypes.addressof(program), 0, 0) != 0:
        raise RuntimeError(f"programs can't be forbidden: {os.strerror(ctypes.get_errno())}")
    if works():
        raise RuntimeError("programs can still be started")
