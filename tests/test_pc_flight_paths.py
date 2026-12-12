"""Remaining paths of alice/home/pc.py (Windows and macOS branches, plan matching) and alice/tools/flight.py
(cockpit, brief, wingman send failure). Everything is faked: no Win32 call, no pmset, no DCS."""

from __future__ import annotations

import ctypes
import subprocess
from types import SimpleNamespace

import pytest

from alice.home import pc
from alice.tools import flight as flight_mod
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


def _done(code: int = 0, out: str = "", err: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, out, err)


@pytest.fixture
def calls(monkeypatch):
    seen: list[list[str]] = []
    results: dict[str, subprocess.CompletedProcess] = {}

    def fake_run(cmd, *a, **k):
        seen.append(list(cmd))
        return results.get(cmd[1] if len(cmd) > 1 else cmd[0], _done())

    monkeypatch.setattr(pc, "run", fake_run)
    return SimpleNamespace(seen=seen, results=results)


# ================================================================== macOS


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(pc.sys, "platform", "darwin")
    monkeypatch.setattr(pc.shutil, "which", lambda n: f"/usr/bin/{n}")


def test_mac_lock_falls_back_to_display_sleep_without_accessibility(mac, calls):
    calls.results["-e"] = _done(1, err="not allowed assistive access")
    assert "locks when macOS asks" in pc.lock()
    assert calls.seen[-1] == ["/usr/bin/pmset", "displaysleepnow"]


def test_mac_lock_fallback_failure_is_reported(mac, calls):
    calls.results["-e"] = _done(1)
    calls.results["displaysleepnow"] = _done(1, err="pmset busy")
    with pytest.raises(RuntimeError, match="could not lock the computer: pmset busy"):
        pc.lock()


def test_mac_brightness_without_adjustable_display(mac, calls):
    calls.results["-l"] = _done(0, out="display 0: main, active, awake, online, built-in, ID 0x1\n")
    with pytest.raises(RuntimeError, match="no display with adjustable brightness"):
        pc._mac_brightness(None, None)


# ================================================================== Windows (ctypes faked)


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(pc.sys, "platform", "win32")
    seen = []
    user32 = SimpleNamespace(LockWorkStation=lambda: seen.append("lock") or 1,
                             PostMessageW=lambda *a: seen.append(("post", *a)) or 1)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    return seen


def test_windows_lock_calls_lock_workstation(win):
    assert pc.lock() == "computer locked"
    assert win == ["lock"]


def test_windows_monitor_off_posts_sc_monitorpower_off(win):
    assert "screen turned off" in pc.monitor_off()
    # HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2 = off; PostMessage so the broadcast never blocks.
    assert win == [("post", 0xFFFF, 0x0112, 0xF170, 2)]


def test_windows_set_plan_failure_shows_powercfg_message(monkeypatch, calls):
    monkeypatch.setattr(pc.sys, "platform", "win32")
    calls.results["/list"] = _done(0, out="Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced) *\n")
    calls.results["/setactive"] = _done(1, err="Access denied.\n")
    with pytest.raises(RuntimeError, match="^Access denied.$"):
        pc.set_plan("balanced")


def test_windows_set_plan_failure_without_output(monkeypatch, calls):
    monkeypatch.setattr(pc.sys, "platform", "win32")
    calls.results["/list"] = _done(0, out="Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced) *\n")
    calls.results["/setactive"] = _done(1)
    with pytest.raises(RuntimeError, match="could not change the power plan"):
        pc.set_plan("balanced")


# ================================================================== plan matching

PLANS = [{"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Dengeli", "active": True},
         {"guid": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "name": "Yüksek performans", "active": False},
         {"guid": "a1841308-3bc4-4ac8-ba48-0d6b2e1bf3f2", "name": "Güç tasarrufu", "active": False},
         {"guid": "0f0e0d0c-0b0a-0908-0706-050403020100", "name": "Oyun modu", "active": False}]


def test_find_plan_by_name_part_and_by_alias():
    assert pc.find_plan(PLANS, "oyun")["name"] == "Oyun modu"  # part of a custom plan's name
    assert pc.find_plan(PLANS, "Power Saver")["name"] == "Güç tasarrufu"  # English alias, Turkish system


def test_find_plan_by_longer_phrase_containing_an_alias():
    assert pc.find_plan(PLANS, "tasarruf modu lütfen")["name"] == "Güç tasarrufu"


@pytest.mark.parametrize("wanted", ["", "   "])
def test_find_plan_blank_name_matches_nothing(wanted):
    # "" is in every name, so a blank name used to switch silently to the first plan.
    assert pc.find_plan(PLANS, wanted) is None


def test_set_plan_blank_name_is_refused(monkeypatch, calls):
    monkeypatch.setattr(pc.sys, "platform", "win32")
    calls.results["/list"] = _done(0, out="Power Scheme GUID: 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c  (High performance)\n")
    with pytest.raises(RuntimeError, match="no power plan called"):
        pc.set_plan("  ")
    assert not any("/setactive" in c for c in calls.seen)


def test_find_plan_unknown():
    assert pc.find_plan(PLANS, "uçak modu") is None


# ================================================================== flight: cockpit and brief


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


class CockpitHub:
    def __init__(self, mission="Görev: tanker buluşması"):
        self._briefed = "old"
        self.mission = mission
        self.sent = []

    def brief_mission(self):
        assert self._briefed == ""  # the tool clears it so the briefing is read again
        return self.mission

    def cockpit(self, command, mhz):
        self.sent.append((command, mhz))
        return f"{command} ok"


@pytest.mark.parametrize("action", ["cockpit", "brief"])
def test_cockpit_and_brief_without_hub(ctx, monkeypatch, action):
    from alice.sims import hub

    monkeypatch.setattr(hub, "ACTIVE", None)
    assert "isn't running" in flight_mod.Flight().run(ctx, action=action, command="gear_up").text


def test_brief_rereads_the_mission(ctx, monkeypatch):
    from alice.sims import hub

    monkeypatch.setattr(hub, "ACTIVE", CockpitHub())
    assert flight_mod.Flight().run(ctx, action="brief").text == "Görev: tanker buluşması"


def test_brief_without_loaded_mission(ctx, monkeypatch):
    from alice.sims import hub

    monkeypatch.setattr(hub, "ACTIVE", CockpitHub(mission=""))
    assert flight_mod.Flight().run(ctx, action="brief").text == "no loaded mission found"


def test_cockpit_requires_command(ctx, monkeypatch):
    from alice.sims import hub

    monkeypatch.setattr(hub, "ACTIVE", CockpitHub())
    with pytest.raises(ToolError, match="command is required"):
        flight_mod.Flight().run(ctx, action="cockpit")


@pytest.mark.parametrize("mhz,want", [(None, None), (251, 251.0), ("124,5", 124.5)])
def test_cockpit_passes_command_and_frequency(ctx, monkeypatch, mhz, want):
    from alice.sims import hub

    fake = CockpitHub()
    monkeypatch.setattr(hub, "ACTIVE", fake)
    assert flight_mod.Flight().run(ctx, action="cockpit", command="radio", mhz=mhz).text == "radio ok"
    assert fake.sent == [("radio", want)]


def test_alert_error_message_is_english(ctx, monkeypatch):
    from alice.sims import hub

    monkeypatch.setattr(hub, "ACTIVE", SimpleNamespace(alert_home=None, alert_altitude=None, alert_fuel=None))
    with pytest.raises(ToolError, match="^kg is required"):
        flight_mod.Flight().run(ctx, action="alert_fuel", kg=0)


# ================================================================== wingman: send failure


def test_wingman_local_udp_error(ctx, monkeypatch):
    from alice.sims import wingmen as wm

    monkeypatch.setattr(wm, "send", lambda cmd, port: False)
    r = flight_mod.DcsWingman().run(ctx, verb="hold", index=2)
    assert r.text.startswith("could not send (") and r.text.endswith("local UDP error")
