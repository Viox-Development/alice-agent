"""How much memory ALICE's own processes take, part by part. A diagnostic for #1175: `python -m alice.resources`.

It finds every ALICE process (`python(w) -m alice ...`, the `alice` launcher) and everything they started, sorts
them into parts and prints the RAM, the private RAM, the graphics card memory and the CPU of each part:

* core: the background core (`alice core run`), with the app, voice and quick bar it hosts
* app: an `alice app` process (the window side when the app runs in the core)
* window: the desktop window's WebView2 / Chromium processes
* browser: the built-in headless browser (`~/.alice/builtin-browser`), found even when nobody's child, and the browser
  tool's driver
* voice: the local voice server (tts_server)
* mcp: MCP servers (node, npx, uvx, github-mcp-server, ...)
* shell: shells and console hosts (pwsh, powershell, cmd, bash, conhost)
* other: anything else ALICE started (a dev server, a game helper)

Graphics card memory comes from the OS where it tells it per process: Windows' "GPU Process Memory" counters
(dedicated memory, any GPU vendor), elsewhere nvidia-smi's compute processes (NVIDIA on Linux; macOS has no
separate graphics memory). Run it at idle, after a browser or shell call and with voice on, to see which part to
cut first:

    python -m alice.resources                  # one measurement, CPU sampled over 2 s
    python -m alice.resources --detail         # every process on its own line
    python -m alice.resources --json           # for scripts
    python -m alice.resources --every 60       # measure again every 60 s until Ctrl+C
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable

from alice.consolewatch import _ALICE_CMD

PARTS = ("core", "app", "window", "browser", "voice", "mcp", "shell", "other")
MB = 1024 * 1024
SHELLS = {"pwsh", "powershell", "cmd", "bash", "sh", "zsh", "dash", "fish", "conhost", "openconsole"}
MCP_NAMES = {"node", "npx", "npm", "uv", "uvx", "docker", "deno", "bun"}
BROWSERS = {"chrome", "msedge", "chromium", "chromium-browser", "google-chrome", "brave", "opera", "msedgewebview2",
            "google chrome", "microsoft edge", "chromium helper", "google chrome helper", "microsoft edge helper"}
_GPU_INSTANCE = re.compile(r"pid_(\d+)_", re.IGNORECASE)
# [resources] in config.toml: seconds of no use before a part is closed or unloaded (0 = keep it).
IDLE_DEFAULTS = {"browser_idle_close": 600.0, "mcp_idle_close": 600.0, "wake_idle_unload": 300.0,
                 "window_idle_close": 600.0}


def idle_seconds(config: Any, key: str) -> float:
    """A [resources] idle setting, in seconds; the default when it is missing or not a number, 0 when negative."""
    default = IDLE_DEFAULTS[key]
    section = (getattr(config, "data", None) or {}).get("resources") or {}
    value = section.get(key, default) if isinstance(section, dict) else default
    if isinstance(value, bool):
        return default
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


def release_memory() -> None:
    """Collect a dropped model right away and, on Linux, hand the freed heap back to the OS. glibc keeps freed
    blocks for reuse, so a model dropped after an idle spell still counted in the process's RAM (measured with the
    voiceprint model: 127 MB after dropping it, 67 MB after malloc_trim). Windows and macOS give large blocks back
    by themselves."""
    import gc

    gc.collect()
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass  # not glibc (musl): nothing to trim


@dataclass
class Proc:
    pid: int
    ppid: int
    name: str
    cmdline: str
    rss: int = 0  # resident memory (Windows: working set), bytes
    private: int | None = None  # memory only this process holds (USS), bytes; None if the OS didn't tell
    vram: int | None = None  # dedicated graphics card memory, bytes; None if unknown
    cpu: float = 0.0  # % of the whole machine (all cores) over the sample
    part: str = "other"


@dataclass
class Part:
    name: str
    procs: list[Proc] = field(default_factory=list)

    @property
    def rss(self) -> int:
        return sum(p.rss for p in self.procs)

    @property
    def private(self) -> int | None:
        vals = [p.private for p in self.procs if p.private is not None]
        return sum(vals) if vals else None

    @property
    def vram(self) -> int | None:
        vals = [p.vram for p in self.procs if p.vram is not None]
        return sum(vals) if vals else None

    @property
    def cpu(self) -> float:
        return sum(p.cpu for p in self.procs)


def _stem(name: str) -> str:
    n = name.lower()
    return n[:-4] if n.endswith(".exe") else n


def alice_part(cmdline: str) -> str | None:
    """The part an ALICE process is (core, app, voice, other), or None if it isn't one."""
    if not _ALICE_CMD.search(cmdline):
        return None
    low = cmdline.lower()
    if re.search(r"-m\s+alice\.resources\b", low):
        return None  # this measurement itself
    if re.search(r"\bcore\s+run\b", low):
        return "core"
    if "tts_server" in low:
        return "voice"
    if re.search(r"(?:-m\s+alice|alice(?:\.exe)?)\s+app\b", low):
        return "app"
    return "other"


def mcp_signatures(servers: dict[str, Any] | None = None) -> list[str]:
    """How the configured MCP servers show up in a command line: the program's name and its first argument, lower
    case ("python /path/server.py", "npx -y @scope/server"). A Python or Node server looks like any other child
    otherwise."""
    if servers is None:
        try:
            from alice.config import load_config

            servers = (load_config().data.get("mcp", {}) or {}).get("servers") or {}
        except Exception:  # noqa: BLE001 - a broken config: no MCP names to match
            servers = {}
    out: list[str] = []
    for spec in servers.values():
        if not isinstance(spec, dict) or not spec.get("command"):
            continue
        args = [str(a) for a in spec.get("args") or []]
        cmd = _stem(os.path.basename(str(spec["command"]).replace("\\", "/")))
        out.append(" ".join([cmd, *args[:1]]).lower().replace("\\", "/"))
    return out


def child_part(name: str, cmdline: str, mcp: Iterable[str] = (), guess_mcp: bool = True) -> str:
    """What a process ALICE started is, from its program name and command line. guess_mcp: count node, npx, uvx and
    the like as MCP servers even when no configured server matches (not under a shell: there it is a dev server)."""
    stem, low = _stem(name), cmdline.lower()
    flat = low.replace("\\", "/")
    if any(sig.split(" ", 1)[-1] in flat and sig.split(" ", 1)[0] in flat for sig in mcp):
        return "mcp"
    if "builtin-browser" in flat or "render-profile" in flat:  # and the one web pages are read with (tools/stealth.py)
        return "browser"
    if "playwright" in flat and "run-driver" in flat:
        return "browser"  # what the browser tool drives it with: a Node process, but no MCP server
    if stem.startswith("msedgewebview2") or "app-window" in low:
        return "window"
    if "tts_server" in low:
        return "voice"
    if stem in SHELLS:
        return "shell"
    if "mcp" in stem or "mcp" in low.split(" ", 1)[0] or (guess_mcp and stem in MCP_NAMES):
        return "mcp"
    if stem in BROWSERS:
        return "window"  # a Chromium child that isn't the built-in browser: the app-mode window or WebView2
    return "other"


def is_builtin_browser(cmdline: str) -> bool:
    """The built-in headless browser's main process (it may outlive the app that started it, #1175)."""
    low = cmdline.lower().replace("\\", "/")
    return "--user-data-dir=" in low and "builtin-browser" in low and "--type=" not in low


def classify(procs: dict[int, Proc], mcp: Iterable[str] = ()) -> list[Proc]:
    """Mark ALICE's processes and their descendants with their part; returns only those."""
    mcp = list(mcp)
    kids: dict[int, list[Proc]] = {}
    for p in procs.values():
        kids.setdefault(p.ppid, []).append(p)
    out: dict[int, Proc] = {}

    def walk(p: Proc, inherited: str | None) -> None:
        stack = [(p, inherited)]
        while stack:
            cur, parent_part = stack.pop()
            if cur.pid in out:
                continue
            own = alice_part(cur.cmdline)
            if own is not None:
                cur.part = own
            elif parent_part in ("browser", "window", "voice", "mcp"):
                cur.part = parent_part  # a renderer, a GPU process, an MCP server's own child: same part
            else:
                cur.part = child_part(cur.name, cur.cmdline, mcp, guess_mcp=parent_part != "shell")
            out[cur.pid] = cur
            for k in kids.get(cur.pid, []):
                if k.pid != cur.pid:
                    stack.append((k, cur.part))

    for p in procs.values():
        if alice_part(p.cmdline) is not None:
            walk(p, None)
        elif is_builtin_browser(p.cmdline):
            walk(p, "browser")
            out[p.pid].part = "browser"
    return sorted(out.values(), key=lambda p: (PARTS.index(p.part), p.pid))


def group(procs: Iterable[Proc]) -> list[Part]:
    parts = {name: Part(name) for name in PARTS}
    for p in procs:
        parts[p.part].procs.append(p)
    return [parts[n] for n in PARTS if parts[n].procs]


# ------------------------------------------------------------------------------------------------ reading the OS
def windows_vram(run: Callable[..., Any] = subprocess.run) -> dict[int, int]:
    """Dedicated graphics memory per pid from Windows' GPU Process Memory counters (bytes)."""
    ps = ("(Get-Counter '\\GPU Process Memory(*)\\Dedicated Usage' -ErrorAction SilentlyContinue).CounterSamples | "
          "ForEach-Object { $_.InstanceName + ';' + [int64]$_.CookedValue }")
    try:
        r = run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return {}
    out: dict[int, int] = {}
    for line in (r.stdout or "").splitlines():
        inst, _, val = line.strip().rpartition(";")
        m = _GPU_INSTANCE.search(inst)
        if m and val.strip().isdigit():
            pid = int(m.group(1))
            out[pid] = out.get(pid, 0) + int(val)  # one line per GPU adapter / segment
    return out


def nvidia_vram(run: Callable[..., Any] = subprocess.run, which: Callable[[str], str | None] = shutil.which) -> dict[int, int]:
    """Graphics memory per pid from nvidia-smi (compute processes such as CUDA Whisper), bytes."""
    exe = which("nvidia-smi")
    if not exe:
        return {}
    try:
        r = run([exe, "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return {}
    out: dict[int, int] = {}
    for line in (r.stdout or "").splitlines():
        pid, _, mib = line.partition(",")
        if pid.strip().isdigit() and mib.strip().isdigit():
            out[int(pid)] = out.get(int(pid), 0) + int(mib) * MB
    return out


def gpu_memory(platform: str = sys.platform) -> tuple[dict[int, int], str]:
    """(bytes per pid, where it came from); an empty source means this OS doesn't say."""
    if platform == "win32":
        return windows_vram(), "Windows GPU Process Memory (dedicated)"
    found = nvidia_vram()
    return (found, "nvidia-smi (compute processes)") if found or shutil.which("nvidia-smi") else ({}, "")


def read_processes(psutil: Any = None) -> dict[int, Proc]:
    if psutil is None:
        import psutil  # noqa: PLC0415 - a dependency of ALICE, only needed here
    procs: dict[int, Proc] = {}
    # On Windows every single "ppid" reads the table of all processes: 97 s for 537 of them while a game ran, against
    # 0.2 s with the table read once. psutil's own children() reads it this way.
    table = getattr(psutil, "_ppid_map", None)
    parents = table() if callable(table) else None
    for p in psutil.process_iter(["pid", "name", "cmdline"] + (["ppid"] if parents is None else [])):
        info = p.info
        cmd = info.get("cmdline") or []
        parent = info.get("ppid") if parents is None else parents.get(info["pid"])
        procs[info["pid"]] = Proc(info["pid"], parent or 0, info.get("name") or "",
                                  " ".join(cmd) if isinstance(cmd, list) else str(cmd))
    return procs


def fill_memory(procs: list[Proc], psutil: Any, vram: dict[int, int], cpu_seconds: float = 2.0,
                sleep: Callable[[float], None] = time.sleep) -> None:
    handles: dict[int, Any] = {}
    for p in procs:
        try:
            h = psutil.Process(p.pid)
            h.cpu_percent(None)  # starts the CPU sample
            handles[p.pid] = h
        except Exception:  # noqa: BLE001 - it exited or we may not look at it
            continue
    if cpu_seconds > 0 and handles:
        sleep(cpu_seconds)
    cores = psutil.cpu_count() or 1
    for p in procs:
        h = handles.get(p.pid)
        if h is None:
            continue
        try:
            p.cpu = h.cpu_percent(None) / cores if cpu_seconds > 0 else 0.0
            try:
                full = h.memory_full_info()
                p.rss, p.private = full.rss, getattr(full, "uss", None)
            except Exception:  # noqa: BLE001 - USS needs more rights; the resident size is enough then
                p.rss = h.memory_info().rss
        except Exception:  # noqa: BLE001 - exited during the sample
            continue
        if vram:
            p.vram = vram.get(p.pid, 0)


def measure(cpu_seconds: float = 2.0, psutil: Any = None,
            gpu: Callable[[], tuple[dict[int, int], str]] = gpu_memory) -> dict[str, Any]:
    """One measurement: {"parts": [...], "total": {...}, "processes": [...], "vram_source": "..."}."""
    if psutil is None:
        import psutil  # noqa: PLC0415
    procs = classify(read_processes(psutil), mcp_signatures())
    vram, source = gpu() if procs else ({}, "")
    fill_memory(procs, psutil, vram, cpu_seconds)
    parts = group(procs)

    def row(name: str, rss: int, private: int | None, vram_b: int | None, cpu: float, n: int) -> dict[str, Any]:
        return {"part": name, "processes": n, "ram_mb": round(rss / MB, 1),
                "private_mb": None if private is None else round(private / MB, 1),
                "vram_mb": None if vram_b is None else round(vram_b / MB, 1), "cpu_percent": round(cpu, 1)}

    rows = [row(x.name, x.rss, x.private, x.vram, x.cpu, len(x.procs)) for x in parts]
    privs = [x.private for x in parts if x.private is not None]
    vrams = [x.vram for x in parts if x.vram is not None]
    total = row("total", sum(x.rss for x in parts), sum(privs) if privs else None, sum(vrams) if vrams else None,
                sum(x.cpu for x in parts), sum(len(x.procs) for x in parts))
    return {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "platform": sys.platform, "parts": rows, "total": total,
            "processes": [asdict(p) for p in procs], "vram_source": source}


def _cell(v: Any) -> str:
    return "-" if v is None else f"{v:g}" if isinstance(v, float) else str(v)


def format_table(m: dict[str, Any], detail: bool = False) -> str:
    if not m["parts"]:
        return "No ALICE process is running."
    head = ("part", "procs", "RAM MB", "private MB", "VRAM MB", "CPU %")
    rows = [(r["part"], r["processes"], r["ram_mb"], r["private_mb"], r["vram_mb"], r["cpu_percent"])
            for r in [*m["parts"], m["total"]]]
    widths = [max(len(head[i]), *(len(_cell(r[i])) for r in rows)) for i in range(len(head))]

    def line(cells: Iterable[Any]) -> str:
        return "  ".join(_cell(c).ljust(w) if i == 0 else _cell(c).rjust(w) for i, (c, w) in enumerate(zip(cells, widths)))

    out = [f"ALICE resource use, {m['time']} ({m['platform']})", line(head)]
    out += [line(r) for r in rows[:-1]]
    out += ["-" * len(line(head)), line(rows[-1])]
    out.append(f"VRAM: {m['vram_source'] or 'not available on this system'}. RAM is the resident size (Windows: "
               "working set); private is what only that process holds.")
    if detail:
        out.append("")
        for p in m["processes"]:
            vr = "" if p["vram"] is None else f" vram={p['vram'] / MB:.1f}"
            pr = "" if p["private"] is None else f" private={p['private'] / MB:.1f}"
            out.append(f"{p['part']:8s} {p['pid']:>7} {p['name'][:24]:24s} ram={p['rss'] / MB:.1f}{pr}{vr} "
                       f"cpu={p['cpu']:.1f}  {p['cmdline'][:110]}")
    return "\n".join(out)


def main(argv: list[str] | None = None, out: Callable[[str], None] = print,
         measure_fn: Callable[..., dict[str, Any]] = measure, sleep: Callable[[float], None] = time.sleep) -> int:
    ap = argparse.ArgumentParser(prog="python -m alice.resources",
                                 description="How much RAM, VRAM and CPU each part of ALICE uses (#1175).")
    ap.add_argument("--json", action="store_true", help="print JSON (one object per measurement)")
    ap.add_argument("--detail", action="store_true", help="also list every process")
    ap.add_argument("--cpu-seconds", type=float, default=2.0, help="CPU sample length in seconds (0 = skip)")
    ap.add_argument("--every", type=float, default=0.0, help="measure again every N seconds until Ctrl+C")
    a = ap.parse_args(argv)
    try:
        while True:
            m = measure_fn(cpu_seconds=a.cpu_seconds)
            out(json.dumps(m, ensure_ascii=False) if a.json else format_table(m, a.detail))
            if a.every <= 0:
                return 0
            sleep(a.every)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
