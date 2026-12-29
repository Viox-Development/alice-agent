"""`/free`: what ALICE isn't using is given back at once, what is in use stays, and all of it comes back by itself (#1175,
alice/give_back.py). The browser, Whisper and the process table are fakes; the MCP server is a small Python script."""

from __future__ import annotations

import json
import os
import threading
import time
import weakref
from types import SimpleNamespace

import pytest

from alice import give_back
from alice.app import builtin_browser as bbm
from alice.app import host
from alice.hud import ondemand
from alice.tools import browser as br
from alice.tools import stealth, system
from alice.voice.audio import Audio
from alice.voice.speaker_id import SpeakerGate
from alice.voice.stt import LocalWhisper, WakeGate
from tests.conftest import FakeProvider, make_config
from tests.test_idle_release import LiveProc, server  # noqa: F401
from tests.test_stt_logic import fake_fw  # noqa: F401

FREED, BUSY, KEPT = give_back.FREED, give_back.BUSY, give_back.KEPT
SPEECH = Audio(b"\1\0" * 16000, 16000)


@pytest.fixture(autouse=True)
def only_ours(monkeypatch):
    """Nothing another test left behind is asked."""
    monkeypatch.setattr(give_back, "_holders", weakref.WeakSet())
    monkeypatch.setattr(give_back, "_agents", weakref.WeakSet())


class Turn:
    """An agent in the middle of a turn that began `ago` seconds ago."""

    def __init__(self, ago):
        self.busy, self.busy_from = True, time.monotonic() - ago
        give_back.watch(self)


def long_ago(holder, seconds=100.0):
    holder.last_used = time.monotonic() - seconds
    return holder


@pytest.fixture
def browser(tmp_path, monkeypatch):
    bb = bbm.BuiltinBrowser(tmp_path / "profile")
    bb.idle_close = 600
    bb.proc = LiveProc()
    monkeypatch.setattr(bb, "stop", lambda: setattr(bb, "proc", None))
    return long_ago(bb)


# ------------------------------------------------------------------------------------------------ the parts
def test_an_idle_browser_closes_long_before_its_idle_time(browser):
    assert give_back.release_here() == {FREED: ["browser"], BUSY: [], KEPT: []}
    assert not browser.running()
    assert give_back.release_here() == {FREED: [], BUSY: [], KEPT: []}


def test_a_browser_somebody_looks_at_or_works_in_stays(browser):
    browser.touch()  # the panel asks for its picture
    assert browser.give_back() == BUSY
    long_ago(browser)
    turn = Turn(ago=200)  # used 100 s ago, in a turn that still runs
    assert browser.give_back() == BUSY and browser.running()
    turn.busy_from = time.monotonic() - 50  # the turn began after that
    assert browser.give_back() == FREED


def test_a_part_the_settings_keep_is_kept(browser):
    browser.idle_close = 0
    assert give_back.release_here()[KEPT] == ["browser"] and browser.running()


def test_a_browser_used_at_that_very_moment_stays(browser, monkeypatch):
    close = browser.close_if_idle
    monkeypatch.setattr(browser, "close_if_idle", lambda now: (browser.touch(), close(now))[1])
    assert browser.give_back() == BUSY and browser.running()


def test_a_real_turn_keeps_what_it_uses(browser, tmp_path):
    from alice.agent import Agent
    from alice.permissions import Permissions
    from alice.providers.router import Router
    from alice.tools.base import ToolContext

    seen = []

    def answer(*_a, **_k):
        long_ago(browser, 20)
        seen.append(browser.give_back())
        agent.busy_from -= 60  # the turn has been going on for a minute, and used it in between
        seen.append(browser.give_back())
        return "ok"

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    router = Router(cfg, provider_factory=lambda pc: FakeProvider("a", answer))
    agent = Agent(cfg, router, [], ToolContext(cwd=tmp_path, config=cfg, router=router), Permissions("auto"))
    browser.stop = lambda: None
    agent.run_turn("hello")
    assert seen[:2] == [FREED, BUSY]
    assert browser.give_back() == FREED  # the turn is over


def test_the_browser_tools_driver_ends_with_the_browser_it_drove(browser):
    s = br.BrowserSession.__new__(br.BrowserSession)
    s.aborted, s.driver_pid, s.app_browser, s._browser = "", None, browser, SimpleNamespace(is_connected=lambda: True)
    give_back.track(s)
    browser.touch()
    assert give_back.release_here()[FREED] == [] and s.alive()
    long_ago(browser)
    assert give_back.release_here()[FREED] == ["browser"]
    assert not s.alive()  # so the next action connects again (get_browser)


def test_the_browser_that_reads_pages_closes_between_two_pages(monkeypatch):
    closed = []
    monkeypatch.setattr(stealth, "_running", lambda: not closed)
    monkeypatch.setattr(stealth, "_shutdown", lambda: closed.append(1))
    with stealth._render_lock:
        assert stealth._hidden.give_back() == BUSY
    assert stealth._hidden.give_back() == FREED and closed == [1]
    assert stealth._hidden.give_back() == ""


def test_an_idle_mcp_server_stops_and_the_next_call_starts_it(server):  # noqa: F811
    srv = long_ago(server(idle_close=600))
    assert give_back.release_here()[FREED] == ["mcp"]
    assert srv.asleep and srv.proc.poll() is not None
    assert srv.call_tool("t", {})["content"][0]["text"] == "ok"
    assert srv.give_back() == BUSY  # just used
    long_ago(srv)
    srv._pending[99] = (threading.Event(), {})
    assert srv.give_back() == BUSY  # a call waits for its answer
    srv._pending.clear()
    srv.idle_close = 0
    assert srv.give_back() == KEPT and srv.proc.poll() is None


def test_hey_alice_hears_the_next_sentence_after_its_model_was_dropped(fake_fw):  # noqa: F811
    g = WakeGate("base", "tr", idle_unload=300)
    assert g.give_back() == ""
    g.heard(SPEECH)
    assert g._model is not None and g.give_back() == FREED and g._model is None
    assert g.heard(SPEECH) is not None and g._model is not None  # it loads itself


def test_hey_alices_model_stays_while_somebody_talks(fake_fw):  # noqa: F811
    g = WakeGate("base", "tr", idle_unload=300)
    g.heard(SPEECH)
    g.warm_up()  # a sentence has begun
    assert g.give_back() == BUSY
    g.heard(SPEECH)  # and is over
    with g._lock:
        assert g.give_back() == BUSY  # it is listening to it
    assert g.give_back() == FREED
    g.heard(SPEECH)
    g.idle_unload = 0
    assert g.give_back() == KEPT and g._model is not None


def test_the_local_speech_model_is_dropped_unless_a_recording_is_on_its_way(fake_fw):  # noqa: F811
    w = LocalWhisper(allow_gpu=lambda: False)
    assert w.give_back() == ""
    w.transcribe(SPEECH)
    w.warm_up()  # the bar's microphone is open
    assert w.give_back() == BUSY
    w.transcribe(SPEECH)
    assert w.give_back() == FREED and not w._models
    w.transcribe(SPEECH)
    assert "cpu" in w._models


def test_the_voiceprint_model_is_dropped_between_sentences():
    g = SpeakerGate({"vector": [1.0, 0.0]}, make_embedder=lambda: SimpleNamespace(embed=lambda pcm, rate: [1.0, 0.0]), idle_unload=300)
    g.embedder = g.make_embedder()
    g.warm_up()
    assert g.give_back() == BUSY
    assert g.check(SPEECH.pcm)
    assert g.give_back() == FREED and g.embedder is None


def test_a_hud_with_nothing_drawn_closes():
    now, stopped = [1000.0], []
    hud = ondemand.OnDemandHud(clock=lambda: now[0], watch=False, wanted=lambda: False)
    assert hud.give_back() == ""
    hud.sv, hud.last = SimpleNamespace(stop=lambda: stopped.append(1)), 990.0
    assert hud.give_back() == BUSY  # it may still be looked at
    now[0] = 1100.0
    assert hud.give_back() == FREED and stopped == [1]


@pytest.mark.parametrize("loaded,release,did", [(True, 200, FREED), (True, 500, BUSY), (False, 200, "")])
def test_the_local_voice_gives_its_models_back(loaded, release, did):
    from alice.voice.tts import Chatterbox

    asked = []
    client = SimpleNamespace(get=lambda url, timeout: SimpleNamespace(status_code=200, json=lambda: {"loaded": loaded}),
                             post=lambda url, timeout: asked.append(url) or SimpleNamespace(status_code=release))
    v = Chatterbox(client=client)
    assert v.give_back() == "" and not asked  # never used
    v._warm = True
    v._spoke = time.monotonic()
    assert v.give_back() == BUSY and not asked  # in the middle of an answer
    v._spoke -= 100
    assert v.give_back() == did


def test_one_part_that_fails_does_not_keep_the_others(browser):
    class Broken:
        gives = "hud"

        def give_back(self):
            raise OSError("no")

    broken = give_back.track(Broken())
    assert give_back.release_here()[FREED] == ["browser"] and broken


# ------------------------------------------------------------------------------------------------ the whole
def table(private, vram=None, window=0.0, pids=()):
    parts = [{"part": "core", "ram_mb": 0.0, "private_mb": private - window}]
    if window:
        parts.append({"part": "window", "ram_mb": 0.0, "private_mb": window})
    return {"parts": parts, "total": {"part": "total", "ram_mb": private + 500, "private_mb": private, "vram_mb": vram},
            "processes": [{"pid": p, "part": "window"} for p in pids]}


def freed(*tables):
    left = list(tables)
    return give_back.free_unused(measure=lambda cpu_seconds: left.pop(0), settle=0.2)


def test_the_answer_is_what_was_measured(browser):
    r = freed(table(500.4, vram=300.0), table(200.2, vram=60.0))
    assert (r["freed_mb"], r["vram_mb"], r["now_mb"], r["window_mb"]) == (300, 240, 200, 0)
    assert "300 MB of memory and 240 MB of graphics memory" in r["text"] and "built-in browser" in r["text"]


def test_it_says_when_nothing_came_back(browser):
    r = freed(table(200.0), table(230.0))
    assert r["freed_mb"] == -30 and r["vram_mb"] is None and "No measurable memory" in r["text"]
    assert "nothing to give back" in freed(table(200.0), table(200.0))["text"]


def test_it_says_what_stays_and_that_hey_alice_goes_on(browser, fake_fw, monkeypatch):  # noqa: F811
    browser.idle_close = 0
    g = WakeGate("base", "tr", idle_unload=300)
    g.heard(SPEECH)
    monkeypatch.setattr(give_back, "_window_rests", lambda: True)
    text = freed(table(900.0), table(700.0, window=370.0))["text"]
    assert "settings say so: the built-in browser" in text and "goes on listening" in text
    assert "window takes 370 MB" in text and "Minimize it" in text
    monkeypatch.setattr(give_back, "_window_rests", lambda: False)
    assert "Minimize" not in freed(table(900.0), table(700.0, window=370.0))["text"]


def test_the_second_measurement_waits_for_a_window_that_closes(monkeypatch):
    import psutil

    alive = [True, True, False]
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: alive.pop(0) if alive else False)
    left = [table(500.0, pids=[7]), table(100.0)]
    r = give_back.free_unused(measure=lambda cpu_seconds: left.pop(0), settle=5)
    assert not alive and r["freed_mb"] == 400


def test_the_terminal_asks_the_running_core_too(tmp_path, browser, monkeypatch):
    from alice.app.server import AppServer, AppState
    from alice.core import service

    monkeypatch.setattr(service, "is_core", lambda pid: True)  # the parent process stands in for a core

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    state = AppState(cfg, tmp_path, "auto", provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: "ok"))
    srv = AppServer(state).start()
    events = state.bus.subscribe()
    try:
        info = host.info_path()
        info.write_text(json.dumps({"url": srv.url, "pid": os.getpid()}), encoding="utf-8")
        assert give_back._ask_core() is None  # this is the core
        info.write_text(json.dumps({"url": srv.url, "pid": os.getppid()}), encoding="utf-8")
        assert give_back._ask_core() == {FREED: ["browser"], BUSY: [], KEPT: []}
        assert events.get(timeout=5) == {"type": "rest"}  # and its window was told
        info.write_text(json.dumps({"url": srv.url + "x", "pid": os.getppid()}), encoding="utf-8")
        assert give_back._ask_core() is None  # refused: the rest is still done and measured
    finally:
        host.info_path().unlink(missing_ok=True)
        srv.stop()
        state.shutdown()


def test_no_core_to_ask():
    assert give_back._ask_core() is None


# ------------------------------------------------------------------------------------------------ the ways to it
def test_she_can_do_it_when_asked(monkeypatch):
    from alice.tools.groups import groups_for_text

    monkeypatch.setattr(give_back, "free_unused", lambda: {"text": "12 MB"})
    tool = system.SystemInfo()
    assert tool.run(None, free_memory=True).text == "12 MB"
    assert tool.parallel_for(None, {}) and not tool.parallel_for(None, {"free_memory": True})
    for said in ("free up memory, I'm going to play", "bellek boşalt, oyun oynayacağım", "hafızada yer aç"):
        assert "system" in groups_for_text(said), said


def test_the_terminal_command(monkeypatch, capsys):
    from alice import cli

    monkeypatch.setattr(give_back, "free_unused", lambda: {"text": "12 MB [now]"})
    said = []
    monkeypatch.setattr(cli.console, "print", lambda text, **kw: said.append(text))
    assert cli.more_slash("/free", [], None, None, SimpleNamespace(state={}), None)
    assert said[-1] == "12 MB [now]"


def test_the_app_answers_with_the_result(monkeypatch):
    from alice.app.system import SystemPanel

    monkeypatch.setattr(give_back, "free_unused", lambda: {"text": "12 MB", "freed": []})
    monkeypatch.setattr(give_back, "release_here", lambda: {"freed": ["mcp"], "busy": [], "kept": []})
    panel = SystemPanel(make_config({"brain": ["a:m"]}))
    assert panel.action("free_memory", {}) == {"ok": True, "text": "12 MB", "freed": []}
    assert panel.action("free_memory", {"measure": False})["freed"] == ["mcp"]
