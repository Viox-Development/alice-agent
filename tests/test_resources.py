"""`python -m alice.resources` sorts ALICE's processes into parts and adds up their memory (#1175). No real process
table is read: psutil, the GPU counters and the clock are fakes."""

from __future__ import annotations

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from alice import resources as rs
from alice.resources import Proc
from tests.conftest import make_config

MB = rs.MB


def table(*procs: Proc) -> dict[int, Proc]:
    return {p.pid: p for p in procs}


CORE = Proc(10, 1, "pythonw.exe", r"C:\a\.venv\Scripts\pythonw.exe -m alice core run --tray")
WEBVIEW = Proc(11, 10, "msedgewebview2.exe", "msedgewebview2.exe --embedded-browser-webview=1")
WEBVIEW_GPU = Proc(12, 11, "msedgewebview2.exe", "msedgewebview2.exe --type=gpu-process")
BROWSER = Proc(13, 10, "msedge.exe", r"msedge.exe --headless --user-data-dir=C:\Users\h\.alice\builtin-browser")
RENDERER = Proc(14, 13, "msedge.exe", r"msedge.exe --type=renderer --user-data-dir=C:\Users\h\.alice\builtin-browser")
PWSH = Proc(15, 10, "pwsh.exe", "pwsh.exe -NoProfile -Command npm run dev")
NODE = Proc(16, 15, "node.exe", "node vite")
GITHUB = Proc(17, 10, "github-mcp-server.exe", "github-mcp-server.exe stdio")
CONHOST = Proc(18, 17, "conhost.exe", r"\??\C:\Windows\system32\conhost.exe 0xffffffff -ForceV1")
TTS = Proc(19, 10, "python.exe", "python -m alice.voice.tts_server --port 5005")
ORPHAN = Proc(30, 1, "msedge.exe", r"msedge.exe --headless --user-data-dir=C:\Users\h\.alice\builtin-browser")
OTHER = Proc(40, 1, "explorer.exe", r"C:\Windows\explorer.exe")


# ------------------------------------------------------------------------------------------------ settings
def test_idle_seconds_defaults_and_bad_values():
    assert rs.idle_seconds(None, "browser_idle_close") == 600
    assert rs.idle_seconds(make_config({"brain": ["a:m"]}), "wake_idle_unload") == 300
    cfg = make_config({"brain": ["a:m"]})
    for value, want in [(30, 30), ("45", 45), (-5, 0), ("ten", 600), (True, 600), (None, 600), (0, 0)]:
        cfg.data["resources"] = {"mcp_idle_close": value}
        assert rs.idle_seconds(cfg, "mcp_idle_close") == want, value
    cfg.data["resources"] = "not a table"
    assert rs.idle_seconds(cfg, "mcp_idle_close") == 600


def test_resources_defaults_are_in_the_default_config():
    from alice.config import DEFAULT_CONFIG_TOML

    for key in (*rs.IDLE_DEFAULTS, "window_gpu"):
        assert f"\n{key} = " in DEFAULT_CONFIG_TOML


# ------------------------------------------------------------------------------------------------ sorting
@pytest.mark.parametrize("cmd,part", [
    ("python -m alice core run", "core"), ("pythonw -m alice app --port 1", "app"), ("alice.exe app", "app"),
    ("python -m alice.voice.tts_server", "voice"), ("python -m alice chat", "other"),
    ("python -m alice.resources --detail", None), ("python -m pytest", None),
])
def test_alice_part(cmd, part):
    assert rs.alice_part(cmd) == part


def test_mcp_signatures_from_the_servers():
    sigs = rs.mcp_signatures({
        "gh": {"command": r"C:\Tools\GitHub-MCP-Server.exe", "args": ["stdio"]},
        "fs": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem"]},
        "bare": {"command": "uvx"}, "off": {"args": ["x"]}, "junk": "not a table",
    })
    assert sigs == ["github-mcp-server stdio", "npx -y", "uvx"]


def test_mcp_signatures_read_the_config(monkeypatch):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["mcp"] = {"servers": {"py": {"command": "python", "args": ["/srv/server.py"]}}}
    monkeypatch.setattr("alice.config.load_config", lambda *a, **k: cfg)
    assert rs.mcp_signatures() == ["python /srv/server.py"]

    def broken(*a, **k):
        raise ValueError("bad toml")

    monkeypatch.setattr("alice.config.load_config", broken)
    assert rs.mcp_signatures() == []


@pytest.mark.parametrize("name,cmd,part", [
    ("python.exe", "python /srv/server.py --x", "mcp"),  # matches the configured server
    ("msedge.exe", r"msedge --user-data-dir=C:\h\.alice\builtin-browser", "browser"),
    ("msedgewebview2.exe", "msedgewebview2.exe", "window"),
    ("chrome", "chrome --user-data-dir=/h/.alice/app-window --app=http://x", "window"),
    ("python", "python -m alice.voice.tts_server", "voice"),
    ("conhost.exe", "conhost.exe", "shell"), ("bash", "bash -c ls", "shell"),
    ("node.exe", "node server.js", "mcp"), ("github-mcp-server.exe", "github-mcp-server stdio", "mcp"),
    ("weird", "some-mcp-thing --stdio", "mcp"), ("chrome", "chrome --type=gpu-process", "window"),
    ("vite", "vite --port 5173", "other"),
])
def test_child_part(name, cmd, part):
    assert rs.child_part(name, cmd, ["python /srv/server.py"]) == part


def test_node_under_a_shell_is_a_dev_server_unless_it_is_a_configured_mcp_server():
    assert rs.child_part("node.exe", "node vite", guess_mcp=False) == "other"
    assert rs.child_part("node.exe", "node /srv/x.js", ["node /srv/x.js"], guess_mcp=False) == "mcp"


def test_classify_walks_alices_tree_and_finds_an_orphan_browser():
    procs = table(CORE, WEBVIEW, WEBVIEW_GPU, BROWSER, RENDERER, PWSH, NODE, GITHUB, CONHOST, TTS, ORPHAN, OTHER,
                  Proc(50, 50, "loop", "self parent"))
    got = {p.pid: p.part for p in rs.classify(procs)}
    assert got == {10: "core", 11: "window", 12: "window", 13: "browser", 14: "browser", 15: "shell", 16: "other",
                   17: "mcp", 18: "mcp", 19: "voice", 30: "browser"}
    order = [p.part for p in rs.classify(procs)]
    assert order == sorted(order, key=rs.PARTS.index)  # parts come in the table's order


def test_group_and_part_sums():
    a = Proc(1, 0, "a", "", rss=10 * MB, private=5 * MB, vram=None, cpu=1.5, part="core")
    b = Proc(2, 0, "b", "", rss=20 * MB, private=None, vram=3 * MB, cpu=0.5, part="core")
    c = Proc(3, 0, "c", "", rss=1 * MB, part="shell")
    parts = rs.group([a, b, c])
    assert [p.name for p in parts] == ["core", "shell"]
    core = parts[0]
    assert (core.rss, core.private, core.vram, core.cpu) == (30 * MB, 5 * MB, 3 * MB, 2.0)
    assert parts[1].private is None and parts[1].vram is None


# ------------------------------------------------------------------------------------------------ the OS
def test_windows_vram_adds_up_the_counter_lines():
    out = "\n".join(["pid_10_luid_0x1_phys_0;1048576", "pid_10_luid_0x2_phys_0;1048576", "pid_11_luid;oops",
                     "garbage", "pid_12_luid_0x1;2097152"])
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, kw=kw)
        return SimpleNamespace(stdout=out)

    assert rs.windows_vram(run) == {10: 2 * MB, 12: 2 * MB}
    assert seen["cmd"][0] == "powershell" and "GPU Process Memory" in seen["cmd"][-1]

    def fails(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 30)

    assert rs.windows_vram(fails) == {}


def test_nvidia_vram():
    run = lambda cmd, **kw: SimpleNamespace(stdout="100, 512\n100, 256\nbad line\n200, 1\n")  # noqa: E731
    assert rs.nvidia_vram(run, lambda n: "/usr/bin/nvidia-smi") == {100: 768 * MB, 200: MB}
    assert rs.nvidia_vram(run, lambda n: None) == {}

    def fails(cmd, **kw):
        raise OSError("gone")

    assert rs.nvidia_vram(fails, lambda n: "/usr/bin/nvidia-smi") == {}


def test_gpu_memory_by_platform(monkeypatch):
    monkeypatch.setattr(rs, "windows_vram", lambda: {1: MB})
    assert rs.gpu_memory("win32") == ({1: MB}, "Windows GPU Process Memory (dedicated)")
    monkeypatch.setattr(rs, "nvidia_vram", lambda: {})
    monkeypatch.setattr(rs.shutil, "which", lambda n: None)
    assert rs.gpu_memory("linux") == ({}, "")
    monkeypatch.setattr(rs.shutil, "which", lambda n: "/usr/bin/nvidia-smi")
    assert rs.gpu_memory("linux") == ({}, "nvidia-smi (compute processes)")


class FakeHandle:
    def __init__(self, pid, kind):
        self.pid, self.kind = pid, kind

    def cpu_percent(self, interval):
        if self.kind == "exits" or (self.kind == "exits-later" and getattr(self, "sampled", False)):
            raise ProcessLookupError(self.pid)
        self.sampled = True
        return 40.0

    def memory_full_info(self):
        if self.kind == "no-uss":
            raise PermissionError("USS needs more rights")
        return SimpleNamespace(rss=100 * MB, uss=60 * MB)

    def memory_info(self):
        return SimpleNamespace(rss=80 * MB)


class FakePsutil:
    def __init__(self, procs, kinds=None):
        self.procs, self.kinds = procs, kinds or {}

    def process_iter(self, attrs):
        for pid, ppid, name, cmd in self.procs:
            yield SimpleNamespace(info={"pid": pid, "ppid": ppid, "name": name, "cmdline": cmd})

    def Process(self, pid):  # noqa: N802 - psutil's name
        kind = self.kinds.get(pid, "ok")
        if kind == "denied":
            raise PermissionError(pid)
        return FakeHandle(pid, kind)

    def cpu_count(self):
        return 4


def test_read_processes_and_fill_memory():
    ps = FakePsutil([(1, 0, "a", ["python", "-m", "alice", "core", "run"]), (2, 1, None, None), (3, 1, "s", "str cmd")],
                    {2: "no-uss", 3: "exits", 4: "denied"})
    procs = rs.read_processes(ps)
    assert procs[1].cmdline == "python -m alice core run" and procs[2].name == "" and procs[3].cmdline == "str cmd"
    items = [*procs.values(), Proc(4, 1, "gone", ""), Proc(5, 1, "late", "")]
    ps.kinds[5] = "exits-later"
    slept = []
    rs.fill_memory(items, ps, {1: 7 * MB}, cpu_seconds=2, sleep=slept.append)
    one, two, three, four, five = items
    assert five.rss == 0  # exited between the two CPU readings
    assert slept == [2]
    assert (one.rss, one.private, one.cpu, one.vram) == (100 * MB, 60 * MB, 10.0, 7 * MB)
    assert (two.rss, two.private, two.vram) == (80 * MB, None, 0)
    assert three.rss == 0 and four.rss == 0  # exited during the sample / not allowed to look
    rs.fill_memory([one], ps, {}, cpu_seconds=0, sleep=slept.append)
    assert one.cpu == 0.0 and slept == [2]


def test_measure_and_table(monkeypatch):
    ps = FakePsutil([(10, 1, "python", ["python", "-m", "alice", "core", "run"]),
                     (11, 10, "bash", ["bash", "-c", "x"]), (40, 1, "explorer", ["explorer"])])
    monkeypatch.setattr(rs, "mcp_signatures", lambda: [])
    monkeypatch.setattr(rs.time, "sleep", lambda s: None)
    m = rs.measure(cpu_seconds=1, psutil=ps, gpu=lambda: ({10: 3 * MB}, "fake counters"))
    assert [r["part"] for r in m["parts"]] == ["core", "shell"]
    assert m["total"] == {"part": "total", "processes": 2, "ram_mb": 200.0, "private_mb": 120.0, "vram_mb": 3.0,
                          "cpu_percent": 20.0}
    assert json.loads(json.dumps(m))["vram_source"] == "fake counters"
    text = rs.format_table(m, detail=True)
    assert "core" in text and "fake counters" in text and "private=60.0 vram=3.0" in text and "-c x" in text
    monkeypatch.setitem(sys.modules, "psutil", FakePsutil([]))  # the default psutil is imported when none is given
    assert rs.read_processes() == {}
    empty = rs.measure(cpu_seconds=0, gpu=lambda: pytest.fail("no GPU read without ALICE"))
    assert rs.format_table(empty) == "No ALICE process is running."


def test_table_without_private_or_vram():
    m = {"time": "t", "platform": "linux", "vram_source": "",
         "parts": [{"part": "core", "processes": 1, "ram_mb": 61.5, "private_mb": None, "vram_mb": None,
                    "cpu_percent": 0.0}],
         "total": {"part": "total", "processes": 1, "ram_mb": 61.5, "private_mb": None, "vram_mb": None,
                   "cpu_percent": 0.0},
         "processes": [{"part": "core", "pid": 1, "name": "python", "rss": MB, "private": None, "vram": None,
                        "cpu": 0.0, "cmdline": "python -m alice core run"}]}
    text = rs.format_table(m, detail=True)
    assert "not available on this system" in text and "private=" not in text and "vram=" not in text
    assert "61.5" in text and " - " in text


def test_main_prints_json_table_and_repeats(monkeypatch):
    lines, sleeps, calls = [], [], []
    m = {"time": "t", "platform": "x", "vram_source": "", "parts": [], "total": {}, "processes": []}

    def measure_fn(cpu_seconds):
        calls.append(cpu_seconds)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return m

    assert rs.main(["--json", "--cpu-seconds", "0"], lines.append, measure_fn) == 0
    assert json.loads(lines[-1]) == m and calls == [0]
    assert rs.main(["--every", "5"], lines.append, measure_fn, sleeps.append) == 0
    assert lines[-1] == "No ALICE process is running." and sleeps == [5] and calls == [0, 2, 2]


def test_the_parents_are_read_once_for_all_processes():
    """One "ppid" on Windows reads the table of all processes: asked for each, a measurement took over a minute."""
    asked = []
    ps = SimpleNamespace(_ppid_map=lambda: asked.append("table") or {7: 3},
                         process_iter=lambda attrs: asked.append(attrs) or [
                             SimpleNamespace(info={"pid": 7, "name": "a.exe", "cmdline": ["a"]}),
                             SimpleNamespace(info={"pid": 8, "name": "b.exe", "cmdline": None})])
    procs = rs.read_processes(ps)
    assert asked == ["table", ["pid", "name", "cmdline"]]
    assert procs[7].ppid == 3 and procs[8].ppid == 0  # 8 started after the table was read
