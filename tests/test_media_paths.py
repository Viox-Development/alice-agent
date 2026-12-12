"""Windows key presses, the pycaw volume path and the shutdown message (alice/extras/media.py)."""

from __future__ import annotations

import ctypes
import sys
import types

import pytest

from alice.extras import media


def test_press_sends_key_down_and_up_each_time(monkeypatch):
    events, sleeps = [], []
    fake_user32 = types.SimpleNamespace(keybd_event=lambda *a: events.append(a))
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=fake_user32), raising=False)
    monkeypatch.setattr(media.time, "sleep", sleeps.append)
    media._press(0xB3, 2)
    assert events == [(0xB3, 0, 0, 0), (0xB3, 0, 2, 0)] * 2
    assert sleeps == [0.01, 0.01]


def test_press_zero_times_does_nothing(monkeypatch):
    events = []
    fake_user32 = types.SimpleNamespace(keybd_event=lambda *a: events.append(a))
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=fake_user32), raising=False)
    media._press(0xAF, 0)
    assert events == []


@pytest.fixture
def pycaw(monkeypatch):
    """A fake pycaw/comtypes pair that records the scalar the volume was set to."""
    seen = {}

    class Endpoint:
        _iid_ = "iid"

        def SetMasterVolumeLevelScalar(self, level, ctx):
            seen["level"] = level

    class Speakers:
        def Activate(self, iid, ctx, extra):
            seen["activate"] = (iid, ctx, extra)
            return "interface"

    pycaw_mod = types.ModuleType("pycaw.pycaw")
    pycaw_mod.AudioUtilities = types.SimpleNamespace(GetSpeakers=Speakers)
    pycaw_mod.IAudioEndpointVolume = Endpoint
    comtypes_mod = types.ModuleType("comtypes")
    comtypes_mod.CLSCTX_ALL = 23
    monkeypatch.setitem(sys.modules, "pycaw", types.ModuleType("pycaw"))
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", pycaw_mod)
    monkeypatch.setitem(sys.modules, "comtypes", comtypes_mod)
    monkeypatch.setattr(ctypes, "POINTER", lambda cls: ("ptr", cls))
    monkeypatch.setattr(ctypes, "cast", lambda obj, typ: Endpoint())
    monkeypatch.setattr(media.sys, "platform", "win32")
    presses = []
    monkeypatch.setattr(media, "_press", lambda vk, times=1: presses.append((vk, times)))
    seen["presses"] = presses
    return seen


@pytest.mark.parametrize("given, want", [(40, 40), (130, 100), (-1, 0)])
def test_set_volume_windows_with_pycaw_sets_the_exact_level(pycaw, given, want):
    assert media.set_volume(given) == f"volume {want}%"
    assert pycaw["level"] == want / 100
    assert pycaw["activate"] == ("iid", 23, None)
    assert pycaw["presses"] == []  # no key presses when pycaw works


def test_set_volume_windows_falls_back_to_keys_when_pycaw_fails(pycaw, monkeypatch):
    def broken(obj, typ):
        raise OSError("no audio endpoint")

    monkeypatch.setattr(ctypes, "cast", broken)
    assert media.set_volume(20) == "volume about 20%"
    assert pycaw["presses"] == [(media.VK["volume_down"], 50), (media.VK["volume_up"], 10)]


@pytest.fixture
def runs(monkeypatch):
    calls = []
    monkeypatch.setattr(media, "_run", lambda cmd: calls.append(cmd) or True)
    return calls


@pytest.mark.parametrize("minutes, arg, said", [(0, "+1", "1"), (2.6, "+3", "3"), (0.2, "+1", "1"), (30, "+30", "30")])
def test_shutdown_message_on_linux_says_the_minutes_that_were_set(monkeypatch, runs, minutes, arg, said):
    monkeypatch.setattr(media.sys, "platform", "linux")
    assert media.shutdown_in(minutes) == f"the computer will shut down in {said} min"
    assert runs == [["shutdown", "-h", arg]]


@pytest.mark.parametrize("minutes, secs, said", [(1.5, "90", "1.5"), (-3, "0", "0"), (0.25, "15", "0.25")])
def test_shutdown_message_on_windows_matches_the_timer(monkeypatch, runs, minutes, secs, said):
    monkeypatch.setattr(media.sys, "platform", "win32")
    assert media.shutdown_in(minutes) == f"the computer will shut down in {said} min"
    assert runs == [["shutdown", "/s", "/t", secs]]
