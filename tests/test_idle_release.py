"""Parts that sit idle give their memory back and come back on the next use (#1175): MCP servers, the built-in
browser, the wake model and the window's graphics card use. MCP servers are small Python scripts run with the test's
own interpreter; the browser, Whisper and pywebview are fakes."""

from __future__ import annotations

import json
import sys
import threading
import time
import types

import pytest

from alice import mcp
from alice.app import builtin_browser as bbm
from alice.app import window
from alice.tools import browser as br
from alice.tools.base import ToolContext
from alice.voice import stt
from alice.voice.audio import Audio
from alice.voice.stt import STTRouter, WakeGate
from tests.conftest import make_config
from tests.test_mcp_client import SERVER
from tests.test_stt_logic import fake_fw  # noqa: F401


def wait_until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------------------------------------ MCP servers
@pytest.fixture
def server(tmp_path):
    made: list[mcp.MCPServer] = []
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tools": [{"name": "t", "inputSchema": {"type": "object"}}],
                                "calls": {"t": {"content": [{"type": "text", "text": "ok"}]}}}), encoding="utf-8")

    def make(idle_close=0.0, start=True):
        srv = mcp.MCPServer("idle", sys.executable, [str(script), str(plan)], timeout=10)
        srv.idle_close = idle_close
        made.append(srv)
        if start:
            srv.start()
        return srv

    yield make
    for s in made:
        s.close()
        if s.proc and s.proc.poll() is None:
            s.proc.kill()


def test_idle_mcp_server_stops_and_the_next_call_starts_it_again(server):
    srv = server(idle_close=600)
    first = srv.proc
    assert srv.close_if_idle(srv.last_used + 10) is False  # not idle long enough
    assert srv.close_if_idle(srv.last_used + 600) is True
    assert srv.asleep and first.poll() is not None
    assert srv.close_if_idle(srv.last_used + 6000) is False  # already stopped
    out = srv.call_tool("t", {})
    assert out["content"][0]["text"] == "ok"
    assert not srv.asleep and srv.proc is not first and srv.proc.poll() is None
    assert [t["name"] for t in srv.list_tools()] == ["t"]


def test_reads_wake_the_server_too(server):
    srv = server(idle_close=600)
    assert srv.close_if_idle(srv.last_used + 601)
    assert srv.list_resources() == [{"uri": "mem://0/0"}]
    assert srv.close_if_idle(srv.last_used + 601)
    assert srv.read_resource("mem://x")["contents"][0]["text"] == "hi"


def test_server_is_kept_when_idle_close_is_off_busy_or_dead(server):
    srv = server(idle_close=0)
    assert srv.close_if_idle(srv.last_used + 10**6) is False
    srv.idle_close = 60
    srv._pending[99] = (threading.Event(), {})
    assert srv.close_if_idle(srv.last_used + 10**6) is False  # a call is waiting for its answer
    srv._pending.clear()
    srv.proc.kill()
    srv.proc.wait(5)
    assert srv.close_if_idle(srv.last_used + 10**6) is False  # it exited by itself: nothing to stop
    assert server(idle_close=60, start=False).close_if_idle(10**9) is False  # never started


def test_a_closed_server_is_not_started_again(server):
    srv = server(idle_close=600)
    assert srv.close_if_idle(srv.last_used + 601)
    srv.close()
    srv.wake()
    assert srv.asleep and srv.proc.poll() is not None


def test_the_idle_check_runs_in_the_background(server):
    srv = server(idle_close=0.01)
    assert srv._idle_thread is not None and srv._idle_thread.is_alive()
    assert wait_until(lambda: srv.asleep)
    srv.close()
    srv._idle_thread.join(5)
    assert not srv._idle_thread.is_alive()


def test_the_idle_check_survives_an_error(server, monkeypatch):
    calls = []

    def boom(now=None):
        calls.append(1)
        raise RuntimeError("broken pipe")

    monkeypatch.setattr(mcp.MCPServer, "close_if_idle", lambda self, now=None: boom(now))
    srv = server(idle_close=0.01)
    assert wait_until(lambda: len(calls) >= 2)  # it kept checking after the first error
    srv.close()


def test_idle_close_setting_per_server(monkeypatch):
    assert mcp._idle_close({}, 30) == 30
    assert mcp._idle_close({"idle_close": 0}, 30) == 0
    assert mcp._idle_close({"idle_close": "90"}, 30) == 90
    assert mcp._idle_close({"idle_close": "soon"}, 30) == 30
    assert mcp._idle_close({"idle_close": -4}, 30) == 0
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["resources"] = {"mcp_idle_close": 45}
    monkeypatch.setattr("alice.config.load_config", lambda *a, **k: cfg)
    assert mcp._idle_close({}, None) == 45

    def broken(*a, **k):
        raise ValueError("bad toml")

    monkeypatch.setattr("alice.config.load_config", broken)
    assert mcp._idle_close({}, None) == 600


def test_load_mcp_and_connect_pass_the_setting(monkeypatch, tmp_path):
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tools": [{"name": "t", "inputSchema": {"type": "object"}}]}), encoding="utf-8")
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["resources"] = {"mcp_idle_close": 120}
    cfg.data["mcp"] = {"servers": {"a": {"command": sys.executable, "args": [str(script), str(plan)]},
                                   "b": {"command": sys.executable, "args": [str(script), str(plan)],
                                         "idle_close": 0}}}
    servers, tools = mcp.load_mcp(cfg)
    try:
        assert {s.name: s.idle_close for s in servers} == {"a": 120, "b": 0}
        assert len(tools) == 2
    finally:
        for s in servers:
            s.close()


# ------------------------------------------------------------------------------------------------ built-in browser
class LiveProc:
    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 0


def test_builtin_browser_closes_after_idle_and_touch_resets_the_clock(tmp_path, monkeypatch):
    bb = bbm.BuiltinBrowser(tmp_path / "profile")
    stopped = []
    monkeypatch.setattr(bb, "stop", lambda: stopped.append(1))
    bb.proc = LiveProc()
    assert bb.close_if_idle(bb.last_used + 10**6) is False  # idle_close 0: kept
    bb.idle_close = 600
    assert bb.close_if_idle(bb.last_used + 10) is False
    bb.touch()
    assert bb.close_if_idle(bb.last_used + 599) is False
    assert bb.close_if_idle(bb.last_used + 600) is True and stopped == [1]
    bb.proc = None
    assert bb.close_if_idle(bb.last_used + 10**6) is False  # not running


def test_builtin_browser_idle_close_is_exact_at_the_boundary(tmp_path, monkeypatch):
    # (541.312 + 600) - 541.312 is a hair under 600 in floating point, which made the test above fail on Windows,
    # whose monotonic clock lands on values like this one (#1184).
    bb = bbm.BuiltinBrowser(tmp_path / "profile")
    stopped = []
    monkeypatch.setattr(bb, "stop", lambda: stopped.append(1))
    bb.proc = LiveProc()
    bb.idle_close = 600
    bb.last_used = 541.312
    assert bb.close_if_idle(541.312 + 600) is True and stopped == [1]


def test_builtin_browser_start_starts_the_idle_check_once(tmp_path, monkeypatch):
    bb = bbm.BuiltinBrowser(tmp_path / "profile")
    monkeypatch.setattr(bb, "running", lambda: True)  # already open: start() only marks the use
    bb.last_used = 0
    bb.start()
    assert bb.last_used > 0 and bb._idle_thread is None  # idle_close 0: no check
    seen = []
    monkeypatch.setattr(bbm.BuiltinBrowser, "close_if_idle", lambda self, now=None: seen.append(1))
    bb.idle_close = 0.01
    bb.start()
    thread = bb._idle_thread
    bb.start()
    assert bb._idle_thread is thread and wait_until(lambda: seen)
    bb._idle_stop.set()
    thread.join(5)


def test_builtin_browser_idle_check_survives_an_error(tmp_path, monkeypatch):
    bb = bbm.BuiltinBrowser(tmp_path / "profile")
    calls = []

    def boom(self, now=None):
        calls.append(1)
        raise OSError("taskkill failed")

    monkeypatch.setattr(bbm.BuiltinBrowser, "close_if_idle", boom)
    bb.idle_close = 0.01
    t = threading.Thread(target=bb._idle_loop, daemon=True)
    t.start()
    assert wait_until(lambda: len(calls) >= 2)
    bb._idle_stop.set()
    t.join(5)


def test_agent_reconnects_when_the_builtin_browser_was_closed_for_idle(monkeypatch, workdir):
    made = []

    class FakeSession:
        builtin = False

        def __init__(self, **kw):
            made.append(kw)

        def ensure_page(self):
            pass

        def alive(self):
            return True

        def close(self):
            pass

    class BB:
        endpoint = "http://127.0.0.1:9"
        up = True
        touched = 0

        def touch(self):
            BB.touched += 1

        def running(self):
            return BB.up

    monkeypatch.setattr(br, "BrowserSession", FakeSession)
    bb = BB()
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["builtin_browser"] = lambda: bb
    s = br.get_browser(ctx)
    assert br.get_browser(ctx) is s and len(made) == 1 and BB.touched == 2
    BB.up = False  # closed after the idle time: the old connection points at a dead browser
    s2 = br.get_browser(ctx)
    assert s2 is not s and len(made) == 2


# ------------------------------------------------------------------------------------------------ wake model
def _join(name: str) -> None:
    for t in [t for t in threading.enumerate() if t.name == name]:
        t.join(5)


def test_wake_model_unloads_after_a_quiet_spell_and_comes_back(fake_fw, monkeypatch):  # noqa: F811
    freed = []
    monkeypatch.setattr(stt, "_free_cuda", lambda: freed.append(1))
    g = WakeGate("base", "tr", idle_unload=900)
    assert g.unload_if_idle() is False  # nothing loaded yet
    assert g.heard(Audio.silence(0.5, 16000)) == "merhaba dünya"
    assert g.unload_if_idle(g.last_used + 100) is False  # spoke a moment ago
    g._moving = True
    assert g.unload_if_idle(g.last_used + 901) is False  # being moved to the other device
    g._moving = False
    with g._lock:  # transcribing right now
        assert g.unload_if_idle(g.last_used + 901) is False
    assert g.unload_if_idle(g.last_used + 901) is True and g._model is None and freed == [1]
    g.warm_up()  # speech started: load it again while the sentence is said
    _join("alice-wake-warm")
    assert g._model is not None and len(fake_fw.created) == 2


def test_wake_model_unload_rechecks_under_the_lock(fake_fw):  # noqa: F811
    g = WakeGate("base", "tr", idle_unload=1)
    g.heard(Audio.silence(0.5, 16000))
    real = g._lock

    class Racing:
        def acquire(self, blocking=True):
            g._model = None  # a failed transcription dropped it while we waited
            return real.acquire(blocking)

        def release(self):
            real.release()

    g._lock = Racing()
    assert g.unload_if_idle(g.last_used + 5) is False
    assert not real.locked()


def test_wake_model_kept_when_unload_is_off(fake_fw):  # noqa: F811
    g = WakeGate("base", "tr")
    g.heard(Audio.silence(0.5, 16000))
    assert g.unload_if_idle(g.last_used + 10**6) is False and g._model is not None


def test_transcribe_counts_as_use(fake_fw):  # noqa: F811
    g = WakeGate("base", "tr", idle_unload=60)
    g.last_used = 0
    g.transcribe(Audio.silence(0.5, 16000))
    assert g.last_used > 0


def test_warm_up_does_nothing_when_loaded_loading_or_failed(fake_fw):  # noqa: F811
    g = WakeGate("base", "tr")
    g._failed = True
    g.warm_up()
    g._failed = False
    g._warming = True
    g.warm_up()
    assert fake_fw.created == []
    g._warming = False
    logged = []
    g.warm_up(logged.append)
    _join("alice-wake-warm")
    assert len(fake_fw.created) == 1 and logged and not g._warming
    g.warm_up()
    _join("alice-wake-warm")
    assert len(fake_fw.created) == 1


def test_warm_up_clears_the_loading_flag_when_the_load_fails(fake_fw):  # noqa: F811
    fake_fw.fail_devices = {"cpu"}
    g = WakeGate("base", "tr")
    g.warm_up()
    _join("alice-wake-warm")
    assert g._failed and not g._warming


def test_router_trim_drops_an_idle_wake_model():
    calls = []
    gate = types.SimpleNamespace(sync=lambda ok: calls.append(("sync", ok)),
                                 unload_if_idle=lambda: calls.append(("unload",)))
    router = STTRouter([])
    router.wake_gate = gate
    router.trim(True)
    assert calls == [("sync", True), ("unload",)]


def test_make_stt_passes_the_unload_setting(monkeypatch):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["voice"].update(stt=[], wake_local="base")
    cfg.data["resources"] = {"wake_idle_unload": 120}
    assert stt.make_stt(cfg).wake_gate.idle_unload == 120


def test_speech_start_loads_the_wake_model_again():
    from alice.voice.assistant import VoiceAssistant
    from tests.test_voice import FakeAgent, FakeSpeaker

    warmed = []
    router = STTRouter([])
    router.wake_gate = types.SimpleNamespace(warm_up=lambda: warmed.append(1))
    va = VoiceAssistant(FakeAgent(), FakeSpeaker(), stt=router)
    va._on_speech_start()
    assert warmed == [1]


# ------------------------------------------------------------------------------------------------ window
def test_webview2_arguments():
    assert window.webview2_arguments(False) == ("--disable-features=ElasticOverscroll --disable-gpu "
                                                "--disable-gpu-compositing")
    assert window.webview2_arguments(True) == "--disable-features=ElasticOverscroll"
    kept = window.webview2_arguments(False, "--lang=tr --disable-gpu")
    assert kept.split() == ["--lang=tr", "--disable-gpu", "--disable-features=ElasticOverscroll",
                            "--disable-gpu-compositing"]


def test_window_gpu_setting(monkeypatch):
    cfg = make_config({"brain": ["a:m"]})
    monkeypatch.setattr("alice.config.load_config", lambda *a, **k: cfg)
    assert window.window_gpu() is False  # the default
    cfg.data["resources"]["window_gpu"] = True
    assert window.window_gpu() is True
    cfg.data["resources"]["window_gpu"] = "yes"  # only a real true turns it on
    assert window.window_gpu() is False

    def broken(*a, **k):
        raise ValueError("bad toml")

    monkeypatch.setattr("alice.config.load_config", broken)
    assert window.window_gpu() is False


def test_windows_webview_window_draws_without_the_graphics_card(monkeypatch):
    from tests.test_app_window_paths import fake_webview

    fake_webview(monkeypatch)
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--lang=tr")
    monkeypatch.setattr(window, "window_gpu", lambda: False)
    assert window.open_window("http://127.0.0.1:9000/", quiet=False) == "webview"
    import os

    flags = os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"].split()
    assert flags[0] == "--lang=tr" and "--disable-gpu" in flags


@pytest.mark.parametrize("gpu", [False, True])
def test_app_mode_window_drops_the_graphics_card_unless_asked(monkeypatch, tmp_path, gpu):
    monkeypatch.setitem(sys.modules, "webview", None)
    monkeypatch.setattr(window, "_browser_candidates", lambda: ["/usr/bin/chromium"])
    monkeypatch.setattr(window, "alice_home", lambda: tmp_path)
    monkeypatch.setattr(window, "window_gpu", lambda: gpu)
    launched = []

    class Proc:
        def __init__(self, cmd, **kw):
            launched.append(cmd)

        def wait(self):
            pass

    monkeypatch.setattr(window.subprocess, "Popen", Proc)
    assert window.open_window("http://127.0.0.1:9000/", prefer="app", quiet=False) == "app"
    assert ("--disable-gpu" in launched[0]) is (not gpu)
