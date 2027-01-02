"""A notification when ALICE finishes a reply or a background task (#1018): only when no ALICE page is in front and
the reply took a while, never read aloud, muted by game/flight mode (and listed in the summary after it), and on the
phone when you are away from the computer."""

from __future__ import annotations

import time
from typing import Any

import pytest

from alice.app import reply_notify as rn
from alice.app.reply_notify import Presence, ReplyNotifier, Settings, phone_wanted, preview, wanted
from alice.core import notify as nt
from alice.core.modes import ModeManager, Policy
from tests.test_app import app, collect  # noqa: F401 - the app fixture


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _notifier(data: dict[str, Any] | None = None, looking: bool = False, idle: float | None = None,
              muted: bool = False) -> tuple[ReplyNotifier, list[Any], list[dict[str, Any]]]:
    sent: list[Any] = []
    events: list[dict[str, Any]] = []
    pres = Presence()
    if looking:
        pres.report("p1", "desktop", True)

    def send(n: Any) -> bool:
        sent.append(n)
        return not muted

    return ReplyNotifier(data or {}, events.append, pres, idle=lambda: idle, send=send), sent, events


# ------------------------------------------------------------------------------------------------ presence
def test_presence_follows_each_page_and_forgets_a_silent_one():
    clock = Clock()
    p = Presence(clock)
    assert not p.looking() and p.last_client == ""
    p.report("desk", "desktop", True)
    p.report("tab2", "desktop", True)
    p.report("tab2", "desktop", False)  # a second tab going back doesn't hide the window you look at
    assert p.looking() and p.last_client == "desktop"
    clock.t += rn.FRESH  # the window crashed or closed without saying so
    assert not p.looking()
    p.report("ph", "phone", True)
    p.report("ph", "phone", False)
    assert not p.looking() and p.last_client == "phone"  # where you were last stays known


# ------------------------------------------------------------------------------------------------ rules
def test_settings_from_config_and_bad_values():
    s = Settings.from_config({"notify": {"replies": False, "reply_min_seconds": "30", "phone_away_minutes": "x"}})
    assert s.replies is False and s.tasks is True and s.reply_min_seconds == 30 and s.phone_away_minutes == 5
    assert Settings.from_config({}) == Settings()
    assert Settings.from_config({"notify": {"reply_min_seconds": -4}}).reply_min_seconds == 0


def test_when_a_notification_is_wanted():
    s = Settings()
    assert wanted(s, task=False, seconds=12, looking=False)
    assert not wanted(s, task=False, seconds=3, looking=False)  # a quick answer: you were still there
    assert not wanted(s, task=False, seconds=600, looking=True)  # you are looking at it
    assert wanted(s, task=True, seconds=1, looking=False)  # a background task always, however short
    assert not wanted(Settings(tasks=False), task=True, seconds=60, looking=False)
    assert not wanted(Settings(replies=False), task=False, seconds=60, looking=False)


def test_phone_gets_it_when_you_are_away_from_the_computer():
    s = Settings()
    assert phone_wanted(s, "phone", 0)  # you last used ALICE on the phone
    assert phone_wanted(s, "desktop", 6 * 60)  # nobody touched the computer for 6 minutes
    assert not phone_wanted(s, "desktop", 30)
    assert not phone_wanted(s, "desktop", None)  # idle time unknown: no guess
    assert not phone_wanted(Settings(phone_away_minutes=0), "phone", 9999)


def test_preview_is_one_plain_short_line():
    text = "## Bitti\n\n**Testler** geçti, [PR](https://x/1) açık.\n```py\nprint(1)\n```\nSon satır."
    assert preview(text) == "Bitti Testler geçti, PR açık. Son satır."
    long = preview("a " * 500)
    assert len(long) == rn.PREVIEW and long.endswith("…")


# ------------------------------------------------------------------------------------------------ notifier
def test_finished_reply_notifies_silently_and_tells_the_phone():
    r, sent, events = _notifier(idle=10 * 60)
    assert r.finished(sid="s1", text="**Hazır**: rapor yazıldı.", seconds=40)
    n = sent[0]
    assert n.title == "ALICE answered" and n.body == "Hazır: rapor yazıldı."
    assert n.spoken is False and n.topic == "chat" and n.severity == "info" and n.kind == "reply"
    assert events == [{"type": "reply_done", "sid": "s1", "title": "ALICE answered", "text": "Hazır: rapor yazıldı.",
                       "task": False, "phone": True}]


def test_finished_reply_skipped_when_quick_watched_or_empty():
    r, sent, _ = _notifier()
    assert not r.finished(sid="s", text="selam", seconds=2)
    r, sent2, _ = _notifier(looking=True)
    assert not r.finished(sid="s", text="selam", seconds=60)
    r, sent3, _ = _notifier()
    assert not r.finished(sid="s", text="  ", seconds=60)  # only a reaction: nothing to read
    assert sent == sent2 == sent3 == []


@pytest.mark.parametrize("may, told", [(True, True), (False, False)])
def test_a_phone_in_front_is_told_and_decides_itself(may, told):
    # Swiped out of the recent apps, its page ends without saying so, and the reply was lost for the next 75 s
    r, sent, events = _notifier()
    r.may = lambda n: may  # the mode
    r.presence.report("m1", "phone", True)
    assert r.finished(sid="s", text="cevap", seconds=60) is told
    assert sent == [] and [e["phone"] for e in events] == [True] * told  # nothing on the computer's screen
    r.presence.report("w1", "desktop", True)
    assert not r.finished(sid="s", text="cevap", seconds=60) and len(events) == told


def test_finished_task_and_a_stopped_turn():
    r, sent, events = _notifier()
    assert r.finished(sid="t", text="3 PR merge edildi", seconds=1, task_title="Release")
    assert sent[0].title == "Task finished: Release" and sent[0].topic == "task" and sent[0].kind == "task"
    assert events[0]["task"] is True and events[0]["phone"] is False
    r.finished(sid="t", text="", seconds=1, task_title="Release", outcome="step_limit")
    assert sent[1].title == "Task stopped: Release"
    r.finished(sid="s", text="", seconds=60, outcome="error")
    assert sent[2].title == "ALICE stopped before answering"


def test_muted_by_the_mode_sends_nothing_to_the_phone():
    r, sent, events = _notifier(muted=True, idle=10 * 60)
    assert not r.finished(sid="s", text="cevap", seconds=60)
    assert len(sent) == 1 and events == []


# ------------------------------------------------------------------------------------------------ delivery
class _Store:
    def __init__(self) -> None:
        self.events: list[tuple[Any, ...]] = []

    def add_event(self, kind, title, body="", severity="info", topic="", delivered=True):
        self.events.append((kind, title, topic, delivered))


def test_deliver_goes_through_the_core_and_its_mode(monkeypatch):
    modes = ModeManager({})
    store = _Store()
    shown: list[Any] = []
    hub = nt.Notifier(store, lambda: modes.policy, desktop=False)  # type: ignore[arg-type]
    hub.channels.append(lambda n, pol: shown.append(n))
    monkeypatch.setattr(nt, "ACTIVE", hub)
    n = nt.Notification("ALICE answered", "cevap", "info", "chat", kind="reply", spoken=False)
    assert rn.deliver(n) and shown == [n]
    modes.current = "flight"  # a game: muted and logged, so the summary after the game lists it (#1016)
    n2 = nt.Notification("ALICE answered", "başka", "info", "chat", kind="reply", spoken=False)
    assert not rn.deliver(n2) and shown == [n]
    assert store.events[-1] == ("reply", "ALICE answered", "chat", False)
    modes.current = "quiet"  # at night a reply you wait for still shows; a task's waits for the morning
    assert rn.deliver(nt.Notification("ALICE answered", "gece", "info", "chat", kind="reply", spoken=False))
    assert not rn.deliver(nt.Notification("Task finished: x", "", "info", "task", kind="task", spoken=False))


def test_deliver_without_the_core_reads_its_state(monkeypatch):
    from alice.core import service

    monkeypatch.setattr(nt, "ACTIVE", None)
    toasts: list[Any] = []
    monkeypatch.setattr(nt, "desktop_notify", lambda n: toasts.append(n) or True)
    n = nt.Notification("ALICE answered", "x", "info", "chat")
    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    assert rn.deliver(n) and toasts == [n]
    flight = {"mode": "flight", "min_severity": "critical", "topics": ["flight"], "voice": True, "local_gpu": False}
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "policy": flight})
    assert not rn.deliver(n) and len(toasts) == 1
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "policy": {"bogus": 1}})
    assert rn.deliver(n) and len(toasts) == 2  # a broken state file acts as normal mode


def test_notification_is_spoken_by_default_and_quiet_mode_lets_chat_through():
    assert nt.Notification("t").spoken is True
    q = ModeManager({}).policies["quiet"]
    assert q.allows("info", "chat") and not q.allows("info", "task") and not q.voice
    assert not Policy("flight", "critical", ["flight", "phone"]).allows("info", "chat")


# ------------------------------------------------------------------------------------------------ app
def _capture(state) -> list[Any]:
    sent: list[Any] = []
    state.reply_notify.send = lambda n: sent.append(n) or True
    state.reply_notify.idle = lambda: None
    state.cfg.data["notify"] = {"reply_min_seconds": 0}
    return sent


def _wait(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_app_notifies_when_a_reply_ends_and_nobody_looks(app):  # noqa: F811
    state, _srv, client, prov = app
    sent = _capture(state)
    prov.script.append("Rapor hazır.")
    events, t = collect(state, lambda e: e["type"] == "reply_done")
    assert client.post("/api/send", json={"text": "raporu yaz"}).json()["ok"]
    t.join()
    assert sent and sent[0].body == "Rapor hazır." and sent[0].spoken is False
    assert any(e["type"] == "reply_done" and e["sid"] == state.sid and e["phone"] is False for e in events)


def test_app_page_in_front_means_no_notification(app):  # noqa: F811
    state, _srv, client, prov = app
    sent = _capture(state)
    assert client.post("/api/focus", json={"page": "w1", "client": "desktop", "focused": True}).json()["ok"]
    prov.script.append("cevap")
    events, t = collect(state, lambda e: e["type"] == "busy" and e.get("value") is False)
    client.post("/api/send", json={"text": "soru"})
    t.join()
    time.sleep(0.3)
    assert sent == []
    client.post("/api/focus", json={"page": "w1", "client": "desktop", "focused": False})
    assert not state.presence.looking()


def test_app_background_turn_does_not_notify_but_a_task_does(app):  # noqa: F811
    state, _srv, _client, prov = app
    sent = _capture(state)
    prov.script.append("PR olayına baktım")
    events, t = collect(state, lambda e: e["type"] == "busy" and e.get("value") is False)
    assert state.send("[PR watch] CI failed", background=True)[0]
    t.join()
    time.sleep(0.3)
    assert sent == []  # ALICE's own background work, not a reply you wait for
    prov.script = lambda model, messages, tools, **kw: "görev bitti"
    sid, err = state.chat.ctx.state["sessions"].start("işi yap", "Sürüm notları", False)
    assert sid and not err
    assert _wait(lambda: any(n.title == "Task finished: Sürüm notları" for n in sent))


def test_app_stop_pressed_sends_nothing(app):  # noqa: F811
    state, _srv, _client, _prov = app
    sent = _capture(state)
    chat = state.chat
    chat.turn_since, chat.outcome = time.monotonic() - 100, "stopped"
    state._notify_done(chat)
    assert chat.turn_since is None
    chat.turn_since, chat.outcome = time.monotonic() - 100, "done"
    chat.agent.cancel.set()
    state._notify_done(chat)
    chat.agent.cancel.clear()
    state._notify_done(chat)  # no turn running: nothing to report
    time.sleep(0.2)
    assert sent == []


# ------------------------------------------------------------------------------------------------ a watch's problem (#1968)
def test_a_watchs_problem_is_shown_when_nobody_looks():
    n, sent, events = _notifier(idle=600)
    assert n.problem(sid="s", title="Problem: train.log", text="No new output for a while")
    assert (sent[0].severity, sent[0].spoken) == ("warn", False)
    assert events == [{"type": "reply_done", "sid": "s", "title": "Problem: train.log", "text": "No new output for a while",
                       "task": True, "phone": True}]
    for other in (_notifier(looking=True), _notifier({"notify": {"tasks": False}}), _notifier(muted=True)):
        assert not other[0].problem(sid="s", title="t", text="x") and other[2] == []
