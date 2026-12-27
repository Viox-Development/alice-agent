from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import time
from typing import Any

import psutil

from alice.tools.shell import NO_WINDOW
from alice.tools.base import DANGER, EXEC, Tool, ToolContext, ToolError, ToolResult, obj

PROTECTED = {"system", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
             "explorer.exe", "init", "systemd", "launchd", "kernel_task", "dwm.exe"}


_cpu_before: dict[int, tuple[float, float]] = {}  # pid -> (CPU seconds, when): %CPU is what was used since


def _win_snapshot() -> dict[int, tuple[int, float]]:
    """pid -> (working set in bytes, CPU seconds) of every process, from one system snapshot.

    psutil takes a snapshot of its own for each process it may not open (most of Windows' own, when ALICE is not
    elevated): process_list took 40 to 60 s on a PC with 450 processes."""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):  # SYSTEM_PROCESS_INFORMATION, as far as it is read
        _fields_ = [("next", wintypes.ULONG), ("threads", wintypes.ULONG), ("reserved", ctypes.c_longlong * 2),
                    ("cycles", ctypes.c_ulonglong), ("created", ctypes.c_longlong), ("user", ctypes.c_longlong),
                    ("kernel", ctypes.c_longlong), ("name_len", wintypes.USHORT), ("name_max", wintypes.USHORT),
                    ("name", ctypes.c_void_p), ("priority", wintypes.LONG), ("pid", ctypes.c_void_p),
                    ("parent", ctypes.c_void_p), ("handles", wintypes.ULONG), ("session", wintypes.ULONG),
                    ("key", ctypes.c_void_p), ("peak_virtual", ctypes.c_size_t), ("virtual", ctypes.c_size_t),
                    ("faults", wintypes.ULONG), ("peak_ws", ctypes.c_size_t), ("ws", ctypes.c_size_t)]

    query = ctypes.WinDLL("ntdll").NtQuerySystemInformation
    query.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    size = wintypes.ULONG(1 << 20)
    for _attempt in range(5):  # the list may grow between asking its size and reading it
        buf = ctypes.create_string_buffer(size.value + (1 << 16))
        if query(5, buf, len(buf), ctypes.byref(size)) == 0:  # SystemProcessInformation
            break
    else:
        raise OSError("the process list could not be read")
    out: dict[int, tuple[int, float]] = {}
    offset = 0
    while True:
        info = Info.from_buffer(buf, offset)
        out[info.pid or 0] = (info.ws, (info.user + info.kernel) / 1e7)
        if not info.next:
            return out
        offset += info.next


def _processes() -> list[dict[str, Any]]:
    """Every process: pid, name, rss (bytes) and cpu (percent of one core since the last listing)."""
    if sys.platform != "win32":
        return [{"pid": p.info["pid"], "name": p.info["name"],
                 "rss": p.info["memory_info"].rss if p.info["memory_info"] else 0, "cpu": p.info["cpu_percent"] or 0}
                for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"])]
    stats, now = _win_snapshot(), time.monotonic()
    before = dict(_cpu_before)
    _cpu_before.clear()
    out = []
    for p in psutil.process_iter(["pid", "name"]):  # names come fast
        pid = p.info["pid"]
        rss, busy = stats.get(pid, (0, 0.0))
        _cpu_before[pid] = (busy, now)
        used, at = before.get(pid, (busy, now))
        cpu = max(0.0, 100 * (busy - used) / (now - at)) if now > at else 0.0
        out.append({"pid": pid, "name": p.info["name"], "rss": rss, "cpu": cpu})
    return out


def _gpu() -> str:
    # Time limit: when WMI is busy or a driver hangs, system_info (and the parallel tool group) must not wait forever.
    try:
        if shutil.which("nvidia-smi"):
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                                "--format=csv,noheader"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=5, creationflags=NO_WINDOW)
            if r.returncode == 0:
                return r.stdout.strip()
        if sys.platform == "win32":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(Get-CimInstance Win32_VideoController).Name -join ', '"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=NO_WINDOW)
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass  # no GPU name: the rest of the report still works
    return "unknown"


class SystemInfo(Tool):
    name = "system_info"
    parallel_safe = True
    description = ("Returns the computer's current state in one go: operating system, CPU and RAM use, disks (how "
                   "full), GPU (temperature, use), network and battery.\n"
                   "- For questions about right now like 'why is the computer slow', 'how full is the disk', 'how hot "
                   "is the GPU'.\n"
                   "- For past values ('how hot was the GPU yesterday') use metrics; for which program is the load, "
                   "process_list.\n"
                   "- Don't try to collect the same information with run_command (wmic, Get-CimInstance).\n"
                   "- free_memory=true instead gives back the memory you (ALICE) hold and don't use: for 'free up "
                   "memory, I'm going to play'.")
    parameters = obj({
        "free_memory": {"type": "boolean", "description": "Close what ALICE isn't using now and say how much came back."},
    })

    def parallel_for(self, ctx: ToolContext, args: dict[str, Any]) -> bool:
        return not args.get("free_memory")  # it measures before and after

    def run(self, ctx: ToolContext, free_memory: bool = False) -> ToolResult:
        from alice.tools.computer import as_bool

        if as_bool(free_memory, "free_memory"):
            from alice import give_back

            return ToolResult(give_back.free_unused()["text"])
        vm = psutil.virtual_memory()
        rows = [
            f"OS: {platform.platform()} ({platform.machine()})",
            f"CPU: {platform.processor() or 'unknown'} | {psutil.cpu_count(logical=False)}C/{psutil.cpu_count()}T | "
            f"usage {psutil.cpu_percent(interval=0.5)}%",
            f"RAM: {vm.used / 2**30:.1f}/{vm.total / 2**30:.1f} GB (%{vm.percent})",
            f"GPU: {_gpu()}",
        ]
        for part in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            rows.append(f"Disk {part.mountpoint}: {u.used / 2**30:.0f}/{u.total / 2**30:.0f} GB ({u.percent}%) {part.fstype}")
        bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if bat:
            rows.append(f"Battery: {bat.percent:.0f}% {'charging' if bat.power_plugged else 'on battery'}")
        net = psutil.net_io_counters()
        rows.append(f"Network: sent {net.bytes_sent / 2**20:.0f} MB, received {net.bytes_recv / 2**20:.0f} MB")
        return ToolResult("\n".join(rows))


class ProcessList(Tool):
    name = "process_list"
    parallel_safe = True
    description = ("Lists running processes as a table with PID, RAM and CPU use.\n"
                   "- For questions like 'what is eating so much RAM', 'is X open', and to find the right name/PID "
                   "before process_kill.\n"
                   "- For open windows use windows action=list; for background commands ALICE started, "
                   "process_output.\n"
                   "- Don't write a tasklist or Get-Process command; use this.")
    parameters = obj({
        "name": {"type": "string", "description": "Processes whose name contains this, e.g. 'chrome'. Empty: all."},
        "sort": {"type": "string", "enum": ["cpu", "memory"], "description": "Sort order. Default memory."},
        "limit": {"type": "integer", "description": "Maximum rows. Default 40."},
    })

    def run(self, ctx: ToolContext, name: str | None = None, sort: str = "memory", limit: int = 40) -> ToolResult:
        procs = [i for i in _processes() if not name or name.lower() in (i["name"] or "").lower()]
        procs.sort(key=lambda i: i["cpu" if sort == "cpu" else "rss"], reverse=True)
        rows = [f"{i['pid']:>7}  {i['rss'] / 2**20:>8.0f} MB  %{i['cpu']:>5.1f}  {i['name']}" for i in procs[:limit]]
        return ToolResult("    PID       RAM     CPU  NAME\n" + "\n".join(rows) if rows else "no process found")


def _same_name(proc_name: str, wanted: str) -> bool:
    """Exact name, also without '.exe' on Windows: the model often writes 'notepad' (it used to return no match)."""
    a, b = proc_name.lower(), wanted.strip().lower()
    return a == b or (sys.platform == "win32" and not b.endswith(".exe") and a == f"{b}.exe")


def _is_own_name(name: str, *pids: int) -> bool:
    """Does closing every process called name also close one of these (ALICE and the process that started it)?"""
    for pid in pids:
        try:
            if _same_name(psutil.Process(pid).name(), name):
                return True
        except Exception:  # noqa: BLE001 - gone or not readable: decide by the other rules
            continue
    return False


class ProcessKill(Tool):
    name = "process_kill"
    description = ("Force-ends a process by PID or exact name; by name, ALL processes with that name are closed. Only what the user asked to "
                   "have closed.\n"
                   "- Unsaved work can be lost: to close an app gently, try windows action=close first.\n"
                   "- If you don't know the name or PID, use process_list first. Don't close system processes "
                   "(explorer, svchost, csrss).\n"
                   "- For background commands ALICE started itself use process_stop.")
    parameters = obj({
        "pid": {"type": "integer", "description": "PID of the process to end (from process_list)."},
        "name": {"type": "string", "description": "Exact process name, case-insensitive, e.g. 'notepad.exe'. Used "
                                                  "when pid is not given."},
    })

    risk = EXEC

    def risk_for(self, args: dict[str, Any]) -> str:
        import os

        # run() strips the name (_same_name), so " explorer.exe" must count as explorer.exe here too.
        n = str(args.get("name") or "").strip().lower()
        if n and not n.endswith(".exe") and f"{n}.exe" in PROTECTED:
            n += ".exe"  # "explorer" also closes explorer.exe (see _same_name)
        if n and _is_own_name(n, os.getpid(), os.getppid()):
            return DANGER  # by name ALL matching processes close: "python.exe" would end ALICE itself
        pid = args.get("pid")
        if pid:  # when given by PID too, ask before touching protected processes (explorer, winlogon) and ALICE itself
            try:
                pid = int(pid)
                if pid in (os.getpid(), os.getppid()) or psutil.Process(pid).name().lower() in PROTECTED:
                    return DANGER
            except (ValueError, TypeError, psutil.Error):
                pass  # can't inspect the process: decide by name below
        return DANGER if n in PROTECTED or not (pid or n) else EXEC

    def run(self, ctx: ToolContext, pid: int | None = None, name: str | None = None) -> ToolResult:
        # Also handle ALICE's own background processes smoothly: if the model passed a bg_proc PID,
        # terminate it through process_stop logic rather than failing.
        bg_procs = ctx.state.get("bg_procs") or {}
        if pid and int(pid) in bg_procs:
            from alice.tools.shell import ProcessStop
            return ProcessStop().run(ctx, pid=int(pid))
        targets = []
        if pid:
            try:
                targets = [psutil.Process(pid)]
            except psutil.NoSuchProcess:
                raise ToolError(f"no process running with pid {pid} (it may have closed already)") from None
        elif name:
            targets = [p for p in psutil.process_iter(["name"]) if _same_name(p.info["name"] or "", name)]
        if not targets:
            raise ToolError(f"no matching process: {name or pid} (look up the name with process_list)")
        failed: dict[int, str] = {}
        for p in targets:
            try:
                p.terminate()
            except psutil.NoSuchProcess:
                pass  # it exited on its own in the meantime
            except psutil.Error as e:
                failed[p.pid] = str(e) or type(e).__name__
        _, alive = psutil.wait_procs([p for p in targets if p.pid not in failed], timeout=3)
        for p in alive:  # process that ignores SIGTERM: force it
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass  # already exited
            except psutil.Error as e:
                failed[p.pid] = str(e) or type(e).__name__
        if alive:
            _, alive = psutil.wait_procs(alive, timeout=2)
        for p in alive:
            failed.setdefault(p.pid, "still running")
        # Processes that never exited used to be reported as "sonlandırıldı" too (access denied, exit ignored).
        ok = [str(p.pid) for p in targets if p.pid not in failed]
        parts = [f"terminated: {', '.join(ok)}"] if ok else []
        parts += [f"{pid_}: could not close it ({why})" for pid_, why in failed.items()]
        return ToolResult("\n".join(parts), is_error=bool(failed) and not ok)


TOOLS = [SystemInfo(), ProcessList(), ProcessKill()]
