"""Stale-state, target-drift and PID/HWND/URL epoch guards before every actuation (issue #1363)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.reflex import guards, observers
from alice.reflex.agent import ScreenAgent
from alice.reflex.guards import (OffTargetWindow, StaleTarget, TargetEpoch, capture_epoch, rect_drifted,
                                 validate_epoch)
from alice.reflex.observers import BrowserObserver, DesktopObserver
from alice.reflex.perceive import Item
from alice.tools import computer, desktop


class FakeProbe:
    """Windows: A=100 (pid 10) with a dialog 101 owned by it; B=200 (pid 20)."""

    def __init__(self):
        self.fg = 100
        self.alive = {100: True, 101: True, 200: True}
        self.created = {10: 1000.0, 20: 2000.0}
        self.roots = {100: 100, 101: 100, 200: 200}
        self.pids = {100: 10, 101: 10, 200: 20}

    def process_create_time(self, pid):
        return self.created.get(pid)

    def window_alive(self, w):
        return self.alive.get(w, False)

    def foreground(self):
        return self.fg

    def root(self, w):
        return self.roots.get(w, w)

    def window_pid(self, w):
        return self.pids.get(w)


def test_capture_reads_process_window_and_root():
    p = FakeProbe()
    e = capture_epoch(p, 0, "Untitled - Notepad", 7)
    assert (e.pid, e.process_create_time, e.window_id, e.root_id, e.obs_seq) == (10, 1000.0, 100, 100, 7)


def test_window_switch_before_typing_is_off_target():
    p = FakeProbe()
    e = capture_epoch(p, 100, "A", 1)
    p.fg = 200
    with pytest.raises(OffTargetWindow) as ex:
        validate_epoch(e, p, "type_text")
    assert str(ex.value).startswith("off_target_window")
    validate_epoch(e, p, "click")  # a UIA click on a live window still works without focus


def test_the_targets_own_dialog_may_take_keys():
    p = FakeProbe()
    e = capture_epoch(p, 100, "A", 1)
    p.fg = 101  # Notepad's Save dialog
    validate_epoch(e, p, "type_keys")


def test_process_exit_or_restart_and_closed_window_are_stale():
    p = FakeProbe()
    e = capture_epoch(p, 100, "A", 1)
    p.created[10] = 1005.0  # same PID, a new process
    with pytest.raises(StaleTarget, match="restarted"):
        validate_epoch(e, p, "click")
    del p.created[10]
    with pytest.raises(StaleTarget, match="exited"):
        validate_epoch(e, p, "click")
    p.created[10] = 1000.0
    p.alive[100] = False
    with pytest.raises(StaleTarget, match="closed"):
        validate_epoch(e, p, "scroll_down")


def test_unreadable_facts_never_block():
    validate_epoch(None, FakeProbe(), "type_text")
    e = TargetEpoch(None, None, None, "", 1)
    validate_epoch(e, guards.NullProbe(), "type_text")


def test_url_change_is_stale_but_a_fragment_is_not():
    e = TargetEpoch(None, None, 1, "https://example.com/form", 1)
    validate_epoch(e, guards.NullProbe(), "click", url="https://example.com/form#top")
    with pytest.raises(StaleTarget, match="page changed"):
        validate_epoch(e, guards.NullProbe(), "click", url="https://example.com/thanks")


def test_rect_drift_tolerance():
    assert not rect_drifted((10, 10, 50, 30), (14, 12, 54, 32))
    assert rect_drifted((10, 10, 50, 30), (10, 40, 50, 60))
    assert not rect_drifted(None, (1, 2, 3, 4))


def test_validation_is_cheap():
    p = FakeProbe()
    e = capture_epoch(p, 100, "A", 1)
    t0 = time.perf_counter()
    for _ in range(1000):
        validate_epoch(e, p, "type_text")
    assert (time.perf_counter() - t0) / 1000 * 1000 < 3  # ms per validation (issue budget)


def test_real_process_create_time_of_this_process():
    import os

    assert guards.NullProbe().process_create_time(os.getpid()) is not None
    assert guards.NullProbe().process_create_time(2 ** 30) is None


# ------------------------------------------------------------------------------------------- desktop observer
RAW = [{"id": 1, "role": "Edit", "name": "Text editor", "auto_id": "", "value": "", "enabled": True,
        "rect": (120, 70, 380, 180)}]


@pytest.fixture
def desk(monkeypatch):
    sent: list[tuple] = []
    probe = FakeProbe()
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda ctx, title, limit, hwnd: ("Untitled - Notepad", RAW))
    monkeypatch.setattr(desktop, "ui_act", lambda ctx, ref, action, text=None: sent.append(("ui_act", ref, action, text)))
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: None)
    monkeypatch.setattr(computer, "type_text", lambda text: sent.append(("type", text)))
    monkeypatch.setattr(computer, "press_keys_game", lambda keys, s=None: sent.append(("keys", keys)))
    pg = SimpleNamespace(click=lambda x, y: sent.append(("click", x, y)),
                         doubleClick=lambda x, y: sent.append(("dbl", x, y)),
                         rightClick=lambda x, y: sent.append(("right", x, y)))
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(observers, "ocr_available", lambda: (False, ""))
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    monkeypatch.setattr(observers, "foreground_title", lambda: "Untitled - Notepad")
    ctx = SimpleNamespace(state={})
    obs = DesktopObserver(ctx=ctx, window_title="Notepad", goal="type secret")
    obs._probe = probe

    def snap(hwnd=0):
        obs._rect = (100, 50, 400, 200)
        return Image.new("RGB", (400, 200), "white")

    monkeypatch.setattr(obs, "snapshot", snap)
    monkeypatch.setattr(obs, "_target_hwnd", lambda: 0)
    monkeypatch.setattr(obs, "_window", lambda: 100)
    return obs, probe, sent


def test_typing_into_window_a_never_reaches_window_b(desk):
    obs, probe, sent = desk
    obs.screen("type secret")
    probe.fg = 200  # the user switched to window B between observe() and act()
    with pytest.raises(OffTargetWindow):
        obs.act("type_keys", None, text="secret")
    with pytest.raises(OffTargetWindow):
        obs.act("press_key", None, keys="enter")
    assert sent == []  # zero keystrokes reached B
    probe.fg = 100
    obs.act("type_keys", None, text="secret")
    assert sent == [("type", "secret")]


def test_restarted_app_is_stale_for_clicks_too(desk):
    obs, probe, sent = desk
    scr = obs.screen("click the editor")
    probe.created[10] = 1234.0
    with pytest.raises(StaleTarget):
        obs.act("click", scr.items[0])
    assert sent == []
    obs.screen("click the editor")  # a fresh read takes the new process as the target
    obs.act("click", obs.screen("x").items[0])
    assert sent == [("ui_act", 1, "click", None)]


def test_drifted_element_is_read_again_before_a_pixel_click(desk):
    obs, probe, sent = desk
    scr = obs.screen("double click the editor")
    item = scr.items[0]
    obs.ctx.state["ui_elems"] = {1: SimpleNamespace(rectangle=lambda: SimpleNamespace(left=220, top=150, right=380,
                                                                                         bottom=190))}
    obs.act("double_click", item)
    assert sent == [("dbl", 300, 170)]  # the live rect's centre, not the stale (250, 125)
    obs.ctx.state["ui_elems"] = {1: SimpleNamespace(rectangle=lambda: SimpleNamespace(left=121, top=71, right=381,
                                                                                         bottom=181))}
    obs.act("right_click", item)
    assert sent[-1] == ("right", 250, 125)  # within tolerance: the observed point


def test_screen_agent_logs_off_target_and_sends_nothing(desk):
    obs, probe, sent = desk

    class Switcher:
        supports_images = False
        names = ["fake"]

        def decide(self, state, questions, images=None):
            from alice.decider import Answer, Decision

            probe.fg = 200  # the focus moves while the decision is being made
            return Decision({"action": Answer("choice", "type_keys", 0.95), "done": Answer("noul", 0.02, 0.9),
                             "missing": Answer("noul", 0.02, 0.9), "key": Answer("choice", "enter", 0.9)}, "f", 0.0)

    res = ScreenAgent(obs, Switcher(), settle=0).run("type secret into the editor", max_steps=1,
                                                     inputs={"editor": "secret"})
    assert sent == [] and any("off_target_window" in line for line in res.log)


# ------------------------------------------------------------------------------------------- browser observer
def test_browser_page_that_navigated_on_its_own_is_stale():
    clicks: list = []
    page = SimpleNamespace(url="https://shop.example/cart", title=lambda: "Cart",
                           wait_for_load_state=lambda *a, **k: None, wait_for_timeout=lambda ms: None)
    b = SimpleNamespace(page=page, snapshot=lambda limit: [], attached=False,
                        locator=lambda ref: SimpleNamespace(click=lambda **k: clicks.append(ref),
                                                            scroll_into_view_if_needed=lambda **k: None))
    obs = BrowserObserver.__new__(BrowserObserver)
    obs.b, obs.ctx, obs.last_outcome = b, None, None
    obs.observe()
    page.url = "https://shop.example/checkout"
    with pytest.raises(StaleTarget):
        obs.act("click", Item("i1", "dom", "button", "Pay", ref=3))
    assert clicks == []
    obs.b.page = SimpleNamespace(**{**page.__dict__, "url": "https://shop.example/cart"})
    with pytest.raises(StaleTarget, match="tab changed"):
        obs.act("click", Item("i1", "dom", "button", "Pay", ref=3))
