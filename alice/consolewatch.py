"""Which program opened that console window? A Windows diagnostic for #1073: `python -m alice.consolewatch`.

Every process ALICE starts goes through `alice.winconsole`, so a console program ALICE starts never opens a window
of its own. A window can still appear when a program further down the tree starts one itself (PowerShell's
Start-Process, a detached node child, an installer) or when it isn't ALICE's at all (vendor tools such as
Armoury Crate start PowerShell on a timer). This watches every console window that appears (classic console and
Windows Terminal) and prints the program behind it and its chain of parents, marking those started by ALICE, so the
next fix targets the real source instead of a guess.

    python -m alice.consolewatch                 # watch for 10 minutes
    python -m alice.consolewatch --seconds 3600 --out windows.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

# Window classes of a console window: conhost's own, and Windows Terminal's when it is the default terminal (Windows
# 11), where the window belongs to WindowsTerminal.exe and not to the program that asked for a console.
CONSOLE_CLASSES = {"ConsoleWindowClass": "console", "CASCADIA_HOSTING_WINDOW_CLASS": "Windows Terminal"}
# Processes that host a console window for another program: the window tells nothing about who asked for it.
HOSTS = {"conhost.exe", "openconsole.exe", "windowsterminal.exe", "wt.exe"}
RECENT = 3.0  # seconds: a host's window is blamed on the console programs started this long before it showed
KEEP = 60.0  # seconds a process that has exited stays in the table (a flashing window's program lives ~100 ms)
_ALICE_CMD = re.compile(r"(?:^|[\s\"'])-m\s+alice(?:\.|\s|$)|[\\/]alice[\\/]__main__\.py|(?:^|[\\/\s\"'])alice\.exe\b",
                        re.IGNORECASE)


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    name: str
    cmdline: str
    created: float


def is_alice(p: Proc) -> bool:
    """An ALICE process: `python(w) -m alice ...` (core, app, tray, workers) or the `alice` launcher."""
    return bool(_ALICE_CMD.search(p.cmdline))


def chain(pid: int, procs: dict[int, Proc], limit: int = 16) -> list[Proc]:
    """The process and its parents, nearest first. Stops at an unknown pid, a loop, or a parent that started after its
    child (Windows reuses pids: such a "parent" is a stranger that got the old parent's number)."""
    out: list[Proc] = []
    seen: set[int] = set()
    p = procs.get(pid)
    while p is not None and p.pid not in seen and len(out) < limit:
        out.append(p)
        seen.add(p.pid)
        parent = procs.get(p.ppid)
        if parent is None or parent.pid == p.pid or parent.created > p.created + 0.5:
            break
        p = parent
    return out


def suspects(window_pid: int, shown_at: float, procs: dict[int, Proc], recent: float = RECENT) -> list[Proc]:
    """The programs a console window was opened for. The window's own process when that is the program; for a host
    (conhost, Windows Terminal) or an unknown pid, the console programs started shortly before it showed."""
    own = procs.get(window_pid)
    if own is not None and own.name.lower() not in HOSTS:
        return [own]
    near = [p for p in procs.values()
            if p.name.lower() not in HOSTS and shown_at - recent <= p.created <= shown_at + 0.5]
    return sorted(near, key=lambda p: p.created, reverse=True)[:5]


def report(cls: str, title: str, window_pid: int, shown_at: float, procs: dict[int, Proc]) -> dict[str, Any]:
    """One appeared window: what it is and who is behind it, as JSON-ready data."""
    rows = []
    for p in suspects(window_pid, shown_at, procs):
        ch = chain(p.pid, procs)
        rows.append({"pid": p.pid, "name": p.name, "cmd": p.cmdline[:300], "alice": any(is_alice(c) for c in ch),
                     "chain": [f"{c.name}({c.pid})" for c in ch]})
    return {"time": time.strftime("%H:%M:%S", time.localtime(shown_at)), "kind": CONSOLE_CLASSES.get(cls, cls),
            "title": title[:120], "window_pid": window_pid, "alice": any(r["alice"] for r in rows), "suspects": rows}


def format_report(rep: dict[str, Any]) -> str:
    who = "ALICE" if rep["alice"] else "not ALICE" if rep["suspects"] else "unknown"
    lines = [f"{rep['time']}  {rep['kind']} window  [{who}]  {rep['title']!r}"]
    for r in rep["suspects"]:
        lines.append(f"    {r['name']} pid={r['pid']}  {' <- '.join(r['chain'][1:]) or '(no parent seen)'}")
        if r["cmd"]:
            lines.append(f"      {r['cmd']}")
    if not rep["suspects"]:
        lines.append("    (the program exited before it could be seen)")
    return "\n".join(lines)


def summary(reports: Iterable[dict[str, Any]]) -> str:
    reps = list(reports)
    if not reps:
        return "No console window appeared."
    mine = [r for r in reps if r["alice"]]
    names: dict[str, int] = {}
    for r in mine:
        name = r["suspects"][0]["name"] if r["suspects"] else "?"
        names[name] = names.get(name, 0) + 1
    top = ", ".join(f"{n} x{c}" for n, c in sorted(names.items(), key=lambda kv: -kv[1]))
    return (f"{len(reps)} console window(s) appeared, {len(mine)} from ALICE's process tree"
            + (f": {top}." if top else "."))


def merge(table: dict[tuple[int, float], tuple[Proc, float]], fresh: Iterable[Proc], now: float,
          keep: float = KEEP) -> dict[int, Proc]:
    """Fold a process listing into `table` (keyed by pid and start time, valued with when it was last seen) and drop
    what has been gone longer than `keep`. Returns the table by pid, the running process winning a reused pid."""
    for p in fresh:
        table[(p.pid, p.created)] = (p, now)
    for key in [k for k, (_, seen) in table.items() if now - seen > keep]:
        del table[key]
    by_pid: dict[int, Proc] = {}
    for p, _seen in sorted(table.values(), key=lambda v: (v[1], v[0].created)):
        by_pid[p.pid] = p
    return by_pid


def _listing(known: dict[tuple[int, float], Proc]) -> list[Proc]:  # pragma: no cover - needs real processes
    """The running processes. A command line is read once per process (it costs a system call)."""
    import psutil

    out = []
    for ps in psutil.process_iter(["pid", "ppid", "name", "create_time"]):
        info = ps.info
        key = (info["pid"], info["create_time"] or 0.0)
        p = known.get(key)
        if p is None:
            try:
                cmd = " ".join(ps.cmdline())
            except (psutil.Error, OSError):
                cmd = ""
            p = known[key] = Proc(info["pid"], info["ppid"] or 0, info["name"] or "?", cmd, key[1])
        out.append(p)
    return out


def watch(seconds: float, out: Path | None = None, poll: float = 0.1) -> list[dict[str, Any]]:  # pragma: no cover
    """Report each console window that appears during `seconds` (Windows only)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    table: dict[tuple[int, float], tuple[Proc, float]] = {}
    known: dict[tuple[int, float], Proc] = {}
    procs: dict[int, Proc] = {}
    lock = threading.Lock()
    stop = threading.Event()
    reports: list[dict[str, Any]] = []

    def poller() -> None:
        nonlocal procs
        while not stop.is_set():
            fresh = _listing(known)
            with lock:
                procs = merge(table, fresh, time.time())
                for key in [k for k in known if k not in table]:
                    del known[key]
            stop.wait(poll)

    threading.Thread(target=poller, daemon=True).start()
    EVENT_OBJECT_SHOW, WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS = 0x8002, 0x0000, 0x0002
    proc_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                   wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    pending: list[tuple[str, str, int, float]] = []

    def on_event(_hook, _event, hwnd, id_object, id_child, _thread, _ms) -> None:
        if not hwnd or id_object != 0 or id_child != 0:
            return
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        if buf.value not in CONSOLE_CLASSES:
            return
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pending.append((buf.value, title.value, pid.value, time.time()))

    callback = proc_type(on_event)
    hook = user32.SetWinEventHook(EVENT_OBJECT_SHOW, EVENT_OBJECT_SHOW, None, callback, 0, 0,
                                  WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
    if not hook:
        raise OSError("SetWinEventHook failed")
    print(f"Watching for console windows for {int(seconds)} s. Use ALICE as usual; Ctrl+C stops.", flush=True)
    msg = wintypes.MSG()
    end = time.time() + seconds
    try:
        while time.time() < end:
            user32.MsgWaitForMultipleObjects(0, None, False, 200, 0x04FF)  # QS_ALLINPUT
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            # Give the poller a moment to see a process that started just before its window showed.
            while pending and time.time() - pending[0][3] > poll * 3:
                cls, title, pid, at = pending.pop(0)
                with lock:
                    rep = report(cls, title, pid, at, procs)
                reports.append(rep)
                print(format_report(rep), flush=True)
                if out is not None:
                    with out.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(rep, ensure_ascii=False) + "\n")
    except KeyboardInterrupt:
        pass  # Ctrl+C ends the watch; the report follows
    finally:
        user32.UnhookWinEvent(hook)
        stop.set()
    print(summary(reports), flush=True)
    return reports


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m alice.consolewatch", description=__doc__.splitlines()[0])
    ap.add_argument("--seconds", type=float, default=600.0, help="how long to watch (default 600)")
    ap.add_argument("--out", type=Path, help="also append each window as a JSON line to this file")
    args = ap.parse_args(argv)
    if sys.platform != "win32":
        print("consolewatch only runs on Windows.", file=sys.stderr)
        return 2
    watch(args.seconds, args.out)  # pragma: no cover
    return 0  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
