"""Resource-scoped desktop lock (issue #1376): disjoint parts of the machine are used at the same time."""

from __future__ import annotations

import random
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.tools import scoped_lock as sl
from alice.tools.base import COMPUTER, DesktopLock, Tool, ToolContext, ToolResult
from alice.tools.browser import Browser
from tests.conftest import tool_call
from tests.fixtures.fixture_app import SEARCH_FIELD, FixtureApp
from tests.test_agent import make_agent


def ctx(**agent) -> ToolContext:
    return ToolContext(cwd=Path("."), config=SimpleNamespace(agent=agent))  # type: ignore[arg-type]


def _span(lock, owner, keys, hold: float, log: list, name: str) -> None:
    assert lock.acquire(owner, lambda: False, keys=keys)
    start = time.monotonic()
    time.sleep(hold)
    log.append((name, start, time.monotonic()))
    lock.release(owner)


def _overlap(log) -> bool:
    (_, s1, e1), (_, s2, e2) = log
    return s1 < e2 and s2 < e1


def test_headless_browser_and_background_task_run_together():
    lock, a, b = DesktopLock(), ctx(), ctx()
    app = FixtureApp()
    log: list = []

    def background():
        assert lock.acquire(b, lambda: False, keys=(sl.app_target(4242),))
        start = time.monotonic()
        app.set_text(SEARCH_FIELD, "kedi")
        time.sleep(0.3)
        log.append(("background", start, time.monotonic()))
        lock.release(b)

    threads = [threading.Thread(target=_span, args=(lock, a, (sl.browser_profile("builtin"),), 0.3, log, "browser")),
               threading.Thread(target=background)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(3)
    assert len(log) == 2 and _overlap(log)
    assert app.query == "kedi"


def test_two_drive_tasks_serialize_on_the_mouse_and_keyboard():
    lock, a, b = DesktopLock(), ctx(), ctx()
    log: list = []
    threads = [threading.Thread(target=_span, args=(lock, o, (sl.PHYSICAL_HID,), 0.2, log, n)) for o, n in ((a, "a"), (b, "b"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(3)
    assert len(log) == 2 and not _overlap(log)


def test_background_tasks_on_the_same_app_serialize_and_on_different_apps_overlap():
    lock, a, b = DesktopLock(), ctx(), ctx()
    assert lock.acquire(a, lambda: False, keys=(sl.app_target(1),))
    assert lock.acquire(b, lambda: False, keys=(sl.app_target(2),))  # another app: no wait
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    assert lock.acquire(b, stop.is_set, keys=(sl.app_target(1),)) is False  # the same app: waits for a
    assert lock.owner_of(sl.app_target(1)) is a


def test_shared_overlay_never_blocks():
    lock, a, b = DesktopLock(), ctx(), ctx()
    assert lock.acquire(a, lambda: False, keys=(sl.hud_guide("hud"),))
    assert lock.acquire(b, lambda: False, keys=(sl.hud_guide("hud"),))
    assert lock.held(a) == set() and lock.held_by(b, (sl.hud_guide("hud"),))


def test_a_cycle_is_refused_instead_of_deadlocking():
    lock, a, b = DesktopLock(), ctx(), ctx()
    x, y = sl.app_target("x"), sl.app_target("y")
    lock.acquire(a, lambda: False, keys=(x,))
    lock.acquire(b, lambda: False, keys=(y,))
    got: list = []
    t = threading.Thread(target=lambda: got.append(lock.acquire(a, lambda: False, keys=(y,))))
    t.start()
    time.sleep(0.3)  # a waits for y
    with pytest.raises(sl.LockCycle):
        lock.acquire(b, lambda: False, keys=(x,))
    lock.release(b)
    t.join(2)
    assert got == [True] and lock.held(a) == {x, y}


def test_keys_are_taken_all_or_none():
    lock, a, b = DesktopLock(), ctx(), ctx()
    lock.acquire(a, lambda: False, keys=(sl.PHYSICAL_HID,))
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    assert lock.acquire(b, stop.is_set, keys=(sl.browser_profile(), sl.PHYSICAL_HID)) is False
    assert lock.owner_of(sl.browser_profile()) is None  # nothing half-taken


def test_handoff_drops_only_the_browser_that_lost_its_profile():
    class FakeBrowser:
        aborted = ""

        def abort(self, reason):
            self.aborted = reason

    lock, a, b = DesktopLock(), ctx(), ctx()
    a.state["browser"] = br = FakeBrowser()
    lock.acquire(a, lambda: False)
    lock.release(a)
    lock.acquire(b, lambda: False, keys=(sl.app_target(7),))  # a Background app: a's browser is untouched
    assert br.aborted == ""
    lock.acquire(b, lambda: False)
    assert br.aborted == "handoff"


def test_concurrent_acquire_and_cancel_never_deadlock():
    lock = DesktopLock()
    keys = [sl.PHYSICAL_HID, sl.browser_profile(), sl.browser_profile("builtin"), sl.app_target(1), sl.app_target(2)]
    owners = [ctx() for _ in range(8)]
    errors: list = []
    deadline = time.monotonic() + 1.5

    def worker(o, seed):
        rnd = random.Random(seed)
        while time.monotonic() < deadline:
            want = tuple(rnd.sample(keys, rnd.randint(1, 3)))
            give_up = time.monotonic() + rnd.uniform(0.0, 0.05)
            try:
                if lock.acquire(o, lambda g=give_up: time.monotonic() > g, keys=want):
                    held = lock.held(o)
                    if not set(want) <= held:
                        errors.append(("not held", want, held))
                    time.sleep(rnd.uniform(0, 0.01))
                    if rnd.random() < 0.5:  # keep some keys into the next request: cycles become possible
                        lock.release(o)
            except sl.LockCycle:
                lock.release(o)  # the turn ends: what it held is given back
        lock.release(o)

    threads = [threading.Thread(target=worker, args=(o, n)) for n, o in enumerate(owners)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not any(t.is_alive() for t in threads), "deadlock"
    assert errors == [] and all(lock.owner_of(k) is None for k in keys)


def test_browser_keys_follow_where_the_browser_is():
    tool = Browser()
    builtin = ctx()
    builtin.state["builtin_browser"] = lambda: None
    assert tool.desktop_keys(builtin, {"action": "click"}) == (sl.browser_profile("builtin"),)
    assert tool.desktop_keys(builtin, {"action": "click", "separate": True}) == sl.EVERYTHING
    headless = ctx(browser_headless=True)
    assert tool.desktop_keys(headless, {"action": "goto"}) == (sl.browser_profile(),)
    visible = ctx()
    assert tool.desktop_keys(visible, {"action": "click"}) == sl.EVERYTHING
    visible.state["browser"] = SimpleNamespace(extension=True, headless=False)  # the user's own browser
    assert tool.desktop_keys(visible, {"action": "click"}) == sl.EVERYTHING


class Hands(Tool):
    name = "hands"
    risk = COMPUTER

    def __init__(self, keys):
        self.keys, self.calls = keys, 0

    def desktop_keys(self, ctx, args):
        return self.keys

    def run(self, ctx, **args):
        self.calls += 1
        return ToolResult("done")


def test_agent_runs_a_tool_beside_a_chat_on_another_resource(workdir):
    agent, _, _ = make_agent([tool_call("hands", {}), "bitti"], workdir)
    agent.tools["hands"] = hands = Hands((sl.app_target(9),))
    lock = DesktopLock()
    lock.acquire(ctx(), lambda: False)  # another chat drives the desktop
    agent.ctx.state["desktop_lock"] = lock
    assert agent.run_turn("yap") == "bitti" and hands.calls == 1
    assert lock.owner_of(sl.app_target(9)) is None  # released at the end of the turn


def test_agent_reports_a_cycle_to_the_model(workdir):
    agent, _, _ = make_agent([tool_call("hands", {}), "bitti"], workdir)
    agent.tools["hands"] = hands = Hands((sl.app_target("y"),))
    lock, other = DesktopLock(), ctx()
    x, y = sl.app_target("x"), sl.app_target("y")
    lock.acquire(agent.ctx, lambda: False, keys=(x,))
    lock.acquire(other, lambda: False, keys=(y,))
    waiter = threading.Thread(target=lambda: lock.acquire(other, lambda: False, keys=(x,)))
    waiter.start()
    time.sleep(0.3)
    agent.ctx.state["desktop_lock"] = lock
    res = agent._run_tool(hands, {})
    assert res.is_error and "waiting for this chat" in res.text and hands.calls == 0
    lock.release(agent.ctx)
    waiter.join(2)
    assert lock.held(other) == {x, y}
