"""A TV screensaver is turned off, a new Mac shutdown time replaces the old one, a due reminder shows each time, and the
first song started after ALICE is announced."""

from __future__ import annotations

from types import SimpleNamespace

from alice.core import notify
from alice.core.modes import Policy
from alice.core.notify import Notification, Notifier
from alice.core.store import Store
from alice.extras import media, nowplaying
from alice.home import android


def test_off_turns_off_a_tv_showing_its_screensaver(monkeypatch):
    sent = []

    def shell(self, command, timeout=15):
        sent.append(command)
        return "mWakefulness=Dreaming" if "mWakefulness" in command else ""

    monkeypatch.setattr(android.Device, "shell", shell)
    android.Device("192.168.1.50", "tv", "adb").power("off")
    assert "input keyevent KEYCODE_SLEEP" in sent


def test_a_new_mac_shutdown_time_cancels_the_old_timer(monkeypatch):
    done = []
    monkeypatch.setattr(media.sys, "platform", "darwin")
    monkeypatch.setattr(media, "_run", lambda cmd: done.append(cmd[0]) or True)
    monkeypatch.setattr(media.subprocess, "Popen", lambda *a, **kw: done.append("timer"))
    media.shutdown_in(60)
    assert done == ["pkill", "timer"]


def test_a_reminder_due_again_is_shown_again(monkeypatch, tmp_path):
    shown = []
    monkeypatch.setattr(notify, "desktop_notify", lambda n: shown.append(n.body))
    monkeypatch.setattr(notify, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    n = Notifier(Store(tmp_path / "s.db"), lambda: Policy(mode="normal"))
    for _ in range(2):
        n.send(Notification("Task: water", "drink water", "info", "reminder", kind="task", asked=True))
    assert shown == ["drink water", "drink water"]


def test_the_first_song_started_after_alice_is_announced():
    now = [None]
    shown = []
    w = nowplaying.Watcher(shown.append, read=lambda: now[0])
    assert not w.tick()  # nothing is loaded when ALICE starts
    now[0] = {"title": "A", "artist": "X", "status": "playing"}
    assert w.tick() and shown[-1]["title"] == "A"


def test_a_song_paused_at_start_is_not_announced_when_resumed():
    now = [{"title": "A", "artist": "X", "status": "paused"}]
    w = nowplaying.Watcher(lambda n: None, read=lambda: dict(now[0]))
    assert not w.tick()
    now[0]["status"] = "playing"
    assert not w.tick()
