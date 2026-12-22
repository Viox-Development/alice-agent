"""The Live bar reads the window while the first step is still being chosen (#1587)."""

from __future__ import annotations

import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from alice import session as sess
from alice.app import live
from alice.app.server import AppState
from alice.reflex import observers
from alice.reflex.agent import ScreenAgent
from alice.reflex.observers import DesktopObserver
from alice.reflex.perceive import Item, Screen
from alice.reflex.target import about_the_screen
from alice.safety.privacy import WindowInfo
from alice.telemetry import request
from alice.tools import meta
from tests.conftest import FakeProvider, make_config


@pytest.mark.parametrize("text,yes", [
    ("ekrandaki videoya tıkla", True), ("şuna tıkla sonra kaydet'e bas", True), ("ekrandaki formu doldur", True),
    ("click the second link", True), ("hava nasıl", False), ("yeni sekmede youtube aç", False),
    ("bana bir video bul", False), ("what is on my calendar", False)])
def test_only_requests_about_the_screen_are_worth_a_look(text, yes):
    assert about_the_screen(text) is yes


# ---------------------------------------------------------------------------------------------------- the observer
@pytest.fixture
def desk(monkeypatch):
    """A desktop with one window in front; `d.front`, `d.picture` and `d.reads` are what the tests change and count."""
    d = NS(front="Shop", behind=[], picture=Image.new("RGB", (64, 64), "white"), reads=0, focused=[])

    def read(self):
        d.reads += 1
        self._bring_forward()
        self.ctx.state["ui_elems"] = {1: object()}
        self._rect = (0, 0, 64, 64)
        return d.front, [], [], d.picture, None

    monkeypatch.setattr(observers, "foreground_title", lambda: d.front)
    monkeypatch.setattr(observers, "user_windows", lambda windows=None: d.behind)
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    monkeypatch.setattr("alice.tools.desktop.focus_window", lambda title: d.focused.append(title))
    monkeypatch.setattr(DesktopObserver, "_read", read)
    monkeypatch.setattr(DesktopObserver, "snapshot", lambda self, hwnd=0: d.picture)
    monkeypatch.setattr(DesktopObserver, "_target_hwnd", lambda self: 0)
    return d


def _ctx(**safety):
    return NS(state={}, config=NS(data={"safety": safety}, agent={}))


def test_the_read_made_ahead_is_used_once(desk):
    ctx = _ctx()
    clock = ctx.state[request.STATE_KEY] = request.RequestClock()
    meta.prepare_screen(ctx)
    obs = meta._prepared(ctx, None)
    assert obs is not None and desk.reads == 1 and meta._prepared(ctx, None) is None
    time.sleep(0.05)  # Windows' clock moves in steps of 16 ms
    began = time.monotonic()
    obs.screen("click it")
    assert desk.reads == 1 and obs.warm and clock._saw < began  # she looked when it was read, not now
    assert not obs.moved_on()
    assert clock.values["read_ahead"] == 1
    obs.screen("click it")
    assert desk.reads == 2 and not obs.warm


def test_a_window_that_changed_is_noticed(desk):
    ctx = _ctx()
    meta.prepare_screen(ctx)
    obs = meta._prepared(ctx, None)
    obs.screen("x")
    desk.picture = Image.new("RGB", (64, 64), "black")
    assert obs.moved_on()
    half = Image.new("RGB", (64, 64), "white")
    half.paste("black", (0, 32, 64, 64))
    desk.picture = half
    top, low = (Item("i1", "ax", "Button", n, r, ref=1) for n, r in (("a", (0, 0, 1, 0.4)), ("b", (0, 0.6, 1, 1))))
    assert not obs.moved_on(top) and obs.moved_on(low)  # only the place that is clicked counts
    obs.snapshot = lambda hwnd=0: setattr(obs, "_rect", (9, 0, 73, 64)) or half
    assert obs.moved_on(top)  # moved or resized: it can't be compared


def test_without_pictures_only_a_control_is_trusted(desk):
    desk.picture = None
    ctx = _ctx()
    meta.prepare_screen(ctx)
    obs = meta._prepared(ctx, None)
    obs.screen("x")
    control, text = (Item("i1", s, "Button", "a", (0, 0, 1, 1), ref=1) for s in ("ax", "ocr"))
    assert not obs.moved_on(control) and obs.moved_on(text) and obs.moved_on()


class Loop:
    """An observer whose first read was made ahead."""

    kind = "desktop"

    def __init__(self, moved):
        self.moved, self.reads, self.acts, self.warm = moved, 0, [], False

    def screen(self, goal=""):
        self.reads += 1
        self.warm = self.reads == 1
        items = [] if self.acts else [Item("i1", "ax", "Button", "Kaydet", (0.1, 0.1, 0.3, 0.2), ref=1)]
        return Screen("sonra" if self.acts else "Editör", "desktop", items)

    def moved_on(self, item=None):
        return self.warm and self.moved

    def act(self, action, item=None, text="", keys="", drop=None):
        self.acts.append((action, self.reads))


@pytest.mark.parametrize("moved,at", [(False, 1), (True, 2)])
def test_a_click_is_made_on_a_new_read_when_the_place_changed(moved, at):
    obs = Loop(moved)
    res = ScreenAgent(obs, NS(supports_images=False), settle=0).run("Kaydet'e tıkla")
    assert res.status == "done" and obs.acts == [("click", at)]


def test_the_loop_looks_again_too():
    obs = Loop(True)
    decide = NS(supports_images=False, decide=lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        ScreenAgent(obs, decide, settle=0, translate=lambda g: g).run("formu doldur ve gönder", inputs={"ad": "x"})
    assert obs.reads == 2


def test_another_window_or_renumbered_elements_make_it_worthless(desk):
    ctx = _ctx()
    meta.prepare_screen(ctx)
    desk.front = "Bank"
    assert meta._prepared(ctx, None) is None
    desk.front = "Shop"
    meta.prepare_screen(ctx)
    ctx.state["ui_elems"] = {1: object()}  # another tool listed a window: id 1 is something else now
    assert meta._prepared(ctx, None) is None
    meta.prepare_screen(ctx)
    assert meta._prepared(ctx, "Other window") is None


def test_the_window_behind_the_bar_is_read_and_stays_behind(desk):
    ctx = _ctx()
    desk.front, desk.behind = observers.BAR_TITLE, [WindowInfo(title="Shop", process="shop.exe", rect=(0, 0, 800, 600))]
    meta.prepare_screen(ctx)
    assert desk.reads == 1 and desk.focused == []  # the keyboard stays in the bar while the user is still in it
    desk.front = "Shop"  # the bar gave it back
    obs = meta._prepared(ctx, None)
    assert obs is not None and obs.title == "Shop"
    obs.screen("x")
    assert desk.reads == 1 and desk.focused == ["Shop"]


@pytest.mark.parametrize("bar", [False, True])
def test_an_app_alice_must_never_look_at_is_not_read(desk, monkeypatch, bar):
    win = WindowInfo(title="Vault", process="keepass.exe", rect=(0, 0, 800, 600))
    monkeypatch.setattr("alice.safety.privacy.foreground_window", lambda: win)
    desk.front, desk.behind = (observers.BAR_TITLE if bar else "Vault"), [win]
    ctx = _ctx(never_capture_apps=["keepass"])
    meta.prepare_screen(ctx)
    assert desk.reads == 0 and meta.PREPARED not in ctx.state
    monkeypatch.setattr("alice.safety.privacy.foreground_window", lambda: None)
    desk.behind = []
    meta.prepare_screen(ctx)  # it can't be told which window it is
    assert desk.reads == 0


# ---------------------------------------------------------------------------------------------------- the bar
@pytest.fixture
def app(workdir):
    script: list = []
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]}, quick_replies=False, suggestions=False)
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: script.pop(0)()))
    return state, script


def _idle(chat):
    end = time.monotonic() + 10
    while chat.busy and time.monotonic() < end:
        time.sleep(0.01)


def test_the_window_is_read_beside_the_models_choice(app, monkeypatch):
    state, script = app
    asked, looked = threading.Event(), threading.Event()
    threads = []

    def look(ctx):
        threads.append(threading.current_thread().name)
        assert asked.wait(5)  # the model has the request already
        looked.set()

    def answer():
        asked.set()
        assert looked.wait(5)
        return "ok"

    monkeypatch.setattr(meta, "prepare_screen", look)
    script.append(answer)
    chat = state.live_chat()
    name = []
    chat.run(lambda: name.append(threading.current_thread().name), wait=5)
    state.send("ekrandaki formu doldur", sid=sess.LIVE_SID)
    _idle(chat)
    assert looked.is_set() and threads == name  # on the thread the tools run on
    script.append(lambda: "sunny")
    state.send("hava nasıl", sid=sess.LIVE_SID)
    _idle(chat)
    assert len(threads) == 1 and chat.agent.meanwhile is None


def test_a_failed_look_costs_nothing(app, monkeypatch):
    state, script = app
    monkeypatch.setattr(meta, "prepare_screen", lambda ctx: 1 / 0)
    script.append(lambda: "done")
    chat = state.live_chat()
    state.send("ekrandaki formu doldur", sid=sess.LIVE_SID)
    _idle(chat)
    assert chat.last_final == "done"


def test_when_the_bar_looks(monkeypatch):
    looks, jobs = [], []
    monkeypatch.setattr(meta, "prepare_screen", lambda ctx: looks.append(ctx))
    chat = NS(busy=False, ctx="ctx", agent=NS(tools={"reflex": 1}, _enable_groups_for=lambda t: None, warm_up=lambda: None),
              run=lambda fn: jobs.append(fn))
    st = NS(cfg=NS(data={}), live_chat=lambda: chat, _stt=NS(transcribe_file=lambda d, n: d.decode()))
    live.heard(st, "ekrandaki videoya tıkla")
    live.heard(st, "hava nasıl")
    live.partial(st, "şuna tıkla ve".encode(), "a.webm")
    live.partial(st, b"play some music", "a.webm")
    live.spoken(st)  # still talking or just finished: not without the user's consent
    assert len(jobs) == 2
    st.cfg.data["voice"] = {"live_prepare": True}
    live.spoken(st)
    assert len(jobs) == 3
    jobs[0]()
    chat.busy = True  # the turn has begun: it reads for itself
    jobs[1]()
    live.heard(st, "ekrandaki videoya tıkla")
    assert looks == ["ctx"] and len(jobs) == 3


def _decide(words, answer, talk_on=False):
    """What the voice session asked for, and how often it had the window read by then."""
    from tests.test_live_direct_voice import PCM, Server, session

    q, ended, looks = queue.Queue(), threading.Event(), []
    s = session(Server(*answer, words=words))
    s.look = lambda: looks.append(1)
    q.put(PCM)
    if talk_on:  # a pause in the middle: the words so far are known, and the user still holds the key
        q.put(b"\0\0" * 2400)
        box = {}
        t = threading.Thread(target=lambda: box.update(d=s.decide(q, ended, threading.Event())))
        t.start()
        time.sleep(0.15)
        assert looks == []
        ended.set()
        t.join(5)
        return box["d"], looks
    ended.set()
    return s.decide(q, ended, threading.Event()), looks


def test_the_window_is_read_beside_the_voice_models_choice():
    from tests.test_live_direct_voice import call

    hand = [call("hand_over", request="x")]
    assert _decide("ekrandaki formu doldur", hand)[1] == [1]
    assert _decide("yarın hava nasıl", hand)[1] == []
    assert _decide("ekrandaki formu doldur", hand, talk_on=True)[1] == [1]
