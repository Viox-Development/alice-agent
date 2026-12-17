"""`python -m alice app` opens the window on the core's app without loading the command line (#1175).

The window process stays open all day. Going through alice.cli imported the agent, the providers and every tool,
~22 MB of resident memory (43 MB against 21 MB measured on Windows) the window never uses. When the core can't serve
the app, the full command line still sets it up the old way.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from alice.app import attach as attach_mod
from alice.app.attach import handed_to_core as real_handed_to_core  # before conftest replaces it

ROOT = Path(__file__).resolve().parents[1]

_RUN = r"""
import runpy, sys, types
from alice.app import attach, host, window
attach.handed_to_core = lambda: False  # never start a real core from a test (#1198 hands the window to the core)
tries = []
host.attach = lambda: tries.append(1) or URL
host.follow = lambda url: "watcher"
opened = []
window.open_window = lambda url, watch: opened.append(url)
fake = types.ModuleType("alice.cli")
fake.main = lambda: print("FULL CLI") or 7
if FAKE:
    sys.modules["alice.cli"] = fake
sys.argv = ["alice"] + ARGS
try:
    runpy.run_module("alice", run_name="__main__")
except SystemExit as e:
    print("exit", e.code)
print("opened", opened)
print("cli loaded", sys.modules.get("alice.cli") not in (None, fake))
print("agent loaded", "alice.agent" in sys.modules)
print("tries", len(tries))
"""


def _run(tmp_path, url: str, args: list[str], fake_cli: bool) -> str:
    code = _RUN.replace("URL", repr(url)).replace("ARGS", repr(args)).replace("FAKE", repr(fake_cli))
    env = {**os.environ, "ALICE_HOME": str(tmp_path), "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    return p.stdout


def test_the_window_opens_without_the_command_line(tmp_path):
    out = _run(tmp_path, "http://127.0.0.1:5/?t=secret", ["app"], fake_cli=False)
    assert "exit 0" in out
    assert "opened ['http://127.0.0.1:5/?t=secret']" in out
    assert "cli loaded False" in out and "agent loaded False" in out
    assert "http://127.0.0.1:5/" in out and "secret" not in out.split("opened")[0]  # the address, never the token


def test_without_the_core_the_full_command_line_sets_the_app_up(tmp_path):
    out = _run(tmp_path, "", ["app"], fake_cli=True)
    assert "FULL CLI" in out and "exit 7" in out
    assert "opened []" in out


def test_the_command_line_does_not_try_the_core_a_second_time(tmp_path):
    # the real alice.cli this time: attach fails once in __main__, app_cmd must not start and wait for the core again
    code = _RUN.replace("URL", "''").replace("ARGS", "['app']").replace("FAKE", "False").replace(
        "runpy.run_module", "import alice.cli; alice.cli.app_cmd = lambda argv: print('OLD WAY', alice.cli._attach_to_core()) or 0; runpy.run_module")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "ALICE_HOME": str(tmp_path), "PYTHONUTF8": "1"}, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    assert "OLD WAY None" in p.stdout and "tries 1" in p.stdout


def test_app_with_options_goes_through_the_command_line(tmp_path):
    out = _run(tmp_path, "http://127.0.0.1:5/?t=x", ["app", "--standalone"], fake_cli=True)
    assert "FULL CLI" in out and "exit 7" in out and "opened []" in out


def test_open_attached_follows_the_config_and_falls_back(monkeypatch):
    from alice.app import attach, host, window

    opened = []
    monkeypatch.setattr(window, "open_window", lambda url, watch: opened.append(url))
    monkeypatch.setattr(host, "follow", lambda url: "watcher")
    monkeypatch.setattr(host, "attach", lambda: "http://z/?t=1")
    off = lambda: SimpleNamespace(data={"app": {"in_core": False}})  # noqa: E731
    assert attach.open_attached(load=off) is None and opened == []

    def boom():
        raise ConnectionError("core down")

    monkeypatch.setattr(host, "attach", boom)
    assert attach.open_attached(load=lambda: SimpleNamespace(data={})) is None
    monkeypatch.setattr(host, "attach", lambda: "http://z/?t=1")
    seen = []
    assert attach.open_attached(load=lambda: SimpleNamespace(data={}), echo=seen.append) == 0
    assert opened == ["http://z/?t=1"] and seen == ["http://z/"]


def test_under_pythonw_the_fallback_gets_the_real_streams_back(monkeypatch, tmp_path):
    from alice.app import attach

    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(attach, "open_attached", lambda **k: None)
    monkeypatch.setattr(attach, "TRIED", False)
    assert attach.main() is None
    assert sys.stdout is None and sys.stderr is None  # alice.cli.main sees pythonw and sets its own streams up


# ------------------------------------------------------------------ the window as the core's child (#1198)
def test_the_shortcut_hands_the_window_to_the_core_on_windows(monkeypatch):
    from alice.app import attach, host, window

    opened = []
    monkeypatch.setattr(attach.sys, "platform", "win32")
    monkeypatch.setattr(window, "open_window", lambda url, watch: opened.append(url))
    monkeypatch.setattr(host, "attach", lambda: "http://z/?t=1")
    monkeypatch.setattr(attach, "handed_to_core", lambda: True)
    assert attach.open_attached(load=lambda: SimpleNamespace(data={})) == 0
    assert opened == []  # this process opens nothing: the core's own child shows the window


def test_the_cores_child_opens_the_window_without_asking_again(monkeypatch):
    from alice.app import attach, host, window

    opened = []
    monkeypatch.setattr(attach.sys, "platform", "win32")
    monkeypatch.setattr(window, "open_window", lambda url, watch: opened.append(url))
    monkeypatch.setattr(host, "read_url", lambda: "http://z/?t=1")
    monkeypatch.setattr(host, "follow", lambda url: "watcher")
    monkeypatch.setattr(host, "attach", lambda: 1 / 0)  # a child never starts a core
    monkeypatch.setattr(attach, "handed_to_core", lambda: 1 / 0)
    assert attach.open_attached(load=lambda: SimpleNamespace(data={}), child=True) == 0
    assert opened == ["http://z/?t=1"]


def test_handed_to_core_asks_a_running_core(monkeypatch):
    from alice.app import host
    from alice.core import service

    monkeypatch.setattr(host, "request_window", lambda: True)
    monkeypatch.setattr(service, "start_detached", lambda **k: 1 / 0)
    assert real_handed_to_core() is True


def test_handed_to_core_starts_a_stopped_core_with_the_window(monkeypatch):
    from alice.app import host
    from alice.core import service

    started = []
    monkeypatch.setattr(host, "request_window", lambda: False)
    monkeypatch.setattr(service, "read_state", lambda: {})
    monkeypatch.setattr(service, "start_detached", lambda **k: started.append(k) or True)
    urls = iter(["", "", "http://z/"])  # not up when asked, then published by the new core
    monkeypatch.setattr(host, "read_url", lambda: next(urls, "http://z/"))
    monkeypatch.setattr(attach_mod.time, "sleep", lambda s: None)
    assert real_handed_to_core() is True and started == [{"open_window": True}]


def test_a_core_that_never_comes_up_falls_back(monkeypatch):
    from alice.app import host
    from alice.core import service

    monkeypatch.setattr(host, "request_window", lambda: False)
    monkeypatch.setattr(host, "read_url", lambda: "")
    monkeypatch.setattr(host, "ATTACH_WAIT", 0.0)
    monkeypatch.setattr(service, "read_state", lambda: {})
    monkeypatch.setattr(service, "start_detached", lambda **k: True)
    assert real_handed_to_core() is False  # the old way opens the window instead of nothing at all


def test_handed_to_core_falls_back_for_an_old_core(monkeypatch):
    # a running core that doesn't take the request (from before #1198): the window opens here, the old way, after one
    # request wait only
    from alice.app import host
    from alice.core import service

    asked = []
    monkeypatch.setattr(host, "request_window", lambda: asked.append(1) and False)
    monkeypatch.setattr(host, "read_url", lambda: "http://z/")
    monkeypatch.setattr(host, "_alive", lambda pid: True)
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": 5})
    monkeypatch.setattr(service, "start_detached", lambda **k: 1 / 0)
    assert real_handed_to_core() is False and asked == [1]


def test_the_cores_window_ends_when_there_is_no_app(monkeypatch):
    from alice.app import attach, host

    monkeypatch.setattr(host, "read_url", lambda: "")
    monkeypatch.setattr(attach, "CHILD_WAIT", 0.0)
    assert attach.open_attached(load=lambda: SimpleNamespace(data={}), child=True) == 1  # never None: no CLI fallback
