"""Computer-use readiness doctor and preflight (#1380)."""

from __future__ import annotations

import json
import time

import pytest

from alice.safety import privacy, readiness
from alice.safety.killswitch import global_kill_switch


class Cfg:
    def __init__(self, **sections):
        self.data = {"safety": {"kill_switch": True}, **sections}


class FakeRouter:
    def __init__(self, ref="claude:opus", vision=True):
        self.ref, self.vision = ref, vision

    def model_for(self, role):
        return self.ref

    def supports_vision(self, ref):
        return self.vision


@pytest.fixture(autouse=True)
def quiet_system(monkeypatch):
    """Every system query answers 'all fine' unless a test says otherwise; nothing real is asked."""
    monkeypatch.setattr(readiness, "ENABLED", True)
    readiness.clear_cache()
    monkeypatch.setattr(readiness, "_mac_screen_recording", lambda: True)
    monkeypatch.setattr(readiness, "_mac_accessibility", lambda: True)
    monkeypatch.setattr(readiness, "_mac_microphone", lambda: True)
    monkeypatch.setattr(readiness, "_win_is_admin", lambda: False)
    monkeypatch.setattr(readiness, "_win_foreground_elevated", lambda: ("Notepad", False))
    monkeypatch.setattr(readiness, "_win_microphone_denied", lambda: False)
    monkeypatch.setattr(readiness, "_module_available", lambda name: True)
    monkeypatch.setattr(readiness, "_linux_session", lambda: "x11")
    monkeypatch.setattr(readiness, "_linux_at_spi", lambda: True)
    monkeypatch.setattr(readiness, "_linux_global_shortcuts_portal", lambda timeout=0.15: True)
    monkeypatch.setattr(readiness, "_hud_listening", lambda port: True)
    monkeypatch.setattr(privacy, "visible_windows", lambda fresh=False: [])
    monkeypatch.setattr(privacy, "foreground_window", lambda: privacy.WindowInfo("Notepad", "notepad.exe", None, True))
    monkeypatch.setattr(global_kill_switch, "problem", "")
    yield
    readiness.clear_cache()


def test_missing_mac_accessibility_names_the_exact_settings_path(monkeypatch):
    monkeypatch.setattr(readiness, "_mac_accessibility", lambda: False)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="darwin")
    acc = rep.get("accessibility")
    assert acc is not None and acc.status == readiness.MISSING
    assert "Privacy & Security > Accessibility" in acc.fix
    assert not rep.ok and [c.name for c in rep.blocking] == ["accessibility"]
    assert rep.elapsed_ms < 200


def test_missing_mac_screen_recording_blocks_and_microphone_only_with_voice(monkeypatch):
    monkeypatch.setattr(readiness, "_mac_screen_recording", lambda: False)
    monkeypatch.setattr(readiness, "_mac_microphone", lambda: False)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="darwin", voice=False)
    assert rep.get("screen_recording").status == readiness.MISSING
    assert "Screen & System Audio Recording" in rep.get("screen_recording").fix
    assert rep.get("microphone") is None
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="darwin", voice=True)
    mic = rep.get("microphone")
    assert mic.status == readiness.MISSING and "Microphone" in mic.fix
    assert "microphone" not in readiness.BLOCKING  # a screen task does not need the microphone


def test_unknown_mac_permission_is_skipped_not_blocking(monkeypatch):
    monkeypatch.setattr(readiness, "_mac_accessibility", lambda: None)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="darwin")
    assert rep.get("accessibility").status == readiness.SKIP and rep.ok


def test_a_probe_that_raises_does_not_hide_the_others(monkeypatch):
    def boom():
        raise OSError("no framework")

    monkeypatch.setattr(readiness, "_mac_accessibility", boom)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="darwin")
    assert rep.get("accessibility").status == readiness.SKIP
    assert rep.get("screen_recording").status == readiness.OK


def test_windows_elevation_mismatch_is_blocking(monkeypatch):
    monkeypatch.setattr(readiness, "_win_foreground_elevated", lambda: ("Task Manager", True))
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="win32")
    el = rep.get("elevation")
    assert el.status == readiness.MISSING and "Task Manager" in el.detail and "administrator" in el.fix
    monkeypatch.setattr(readiness, "_win_is_admin", lambda: True)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="win32")
    assert rep.get("elevation").status == readiness.OK


def test_the_window_behind_the_bar_is_the_one_asked_about(monkeypatch):
    """The user has just spoken to the bar, so it is the window in front, and it never runs as administrator."""
    from alice.reflex import instant, observers
    from alice.safety.privacy import WindowInfo

    front = ["ALICE Live"]
    monkeypatch.setattr(observers, "foreground_title", lambda: front[0])
    monkeypatch.setattr(instant, "front_window", lambda: WindowInfo("Task Manager", "", (0, 0, 900, 700), False, 77))
    assert readiness._behind_the_bar() == 77
    front[0] = "Notepad"
    assert readiness._behind_the_bar() == 0


def test_windows_uia_and_microphone(monkeypatch):
    monkeypatch.setattr(readiness, "_module_available", lambda name: name != "pywinauto")
    monkeypatch.setattr(readiness, "_win_microphone_denied", lambda: True)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="win32", voice=True)
    assert rep.get("uia").status == readiness.MISSING
    mic = rep.get("microphone")
    assert mic.status == readiness.MISSING and "Privacy & security > Microphone" in mic.fix
    monkeypatch.setattr(readiness, "_win_microphone_denied", lambda: None)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="win32", voice=True)
    assert rep.get("microphone").status == readiness.SKIP


def test_linux_sessions(monkeypatch):
    monkeypatch.setattr(readiness, "_linux_session", lambda: "")
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="linux")
    assert rep.get("display").status == readiness.MISSING and rep.blocking
    monkeypatch.setattr(readiness, "_linux_session", lambda: "wayland")
    monkeypatch.setattr(readiness, "_linux_global_shortcuts_portal", lambda timeout=0.15: False)
    monkeypatch.setattr(readiness, "_linux_at_spi", lambda: False)
    rep = readiness.check_computer_use_readiness(Cfg(), FakeRouter(), platform="linux")
    assert rep.get("display").status == readiness.WARN and "Xorg" in rep.get("display").fix
    assert rep.get("global_shortcuts").status == readiness.WARN
    assert rep.get("at_spi").status == readiness.WARN and "toolkit-accessibility" in rep.get("at_spi").fix
    assert rep.ok  # limited, not missing


def test_kill_switch_vision_and_hud(monkeypatch):
    rep = readiness.check_computer_use_readiness(Cfg(safety={"kill_switch": False}), FakeRouter("local:x", False),
                                                 platform="linux")
    assert rep.get("kill_switch").status == readiness.MISSING and "kill_switch = true" in rep.get("kill_switch").fix
    assert rep.get("vision").status == readiness.WARN and "local:x" in rep.get("vision").detail
    assert rep.get("hud").status == readiness.SKIP
    monkeypatch.setattr(global_kill_switch, "problem", "no pynput")
    rep = readiness.check_computer_use_readiness(Cfg(hud={"enabled": True, "port": 41240}), FakeRouter(),
                                                 platform="linux")
    assert rep.get("kill_switch").status == readiness.MISSING and "no pynput" in rep.get("kill_switch").detail
    assert rep.get("vision").status == readiness.OK and rep.get("hud").status == readiness.OK
    monkeypatch.setattr(readiness, "_hud_listening", lambda port: False)
    rep = readiness.check_computer_use_readiness(Cfg(hud={"enabled": True}), None, platform="linux")
    assert rep.get("hud").status == readiness.WARN and rep.get("vision").status == readiness.SKIP


def test_hud_listening_sees_a_bound_port():
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    try:
        assert readiness._hud_listening(s.getsockname()[1]) is True
    finally:
        s.close()


def test_privacy_row(monkeypatch):
    cfg = Cfg(safety={"never_capture_apps": ["1Password"], "private_target_only": ["KeePass"]})
    rep = readiness.check_computer_use_readiness(cfg, FakeRouter(), platform="linux")
    assert rep.get("privacy").status == readiness.OK and "1password" in rep.get("privacy").detail
    monkeypatch.setattr(privacy, "visible_windows", lambda fresh=False: None)
    rep = readiness.check_computer_use_readiness(cfg, FakeRouter(), platform="linux")
    assert rep.get("privacy").status == readiness.WARN


def test_preflight_refuses_with_the_fix_and_caches(monkeypatch):
    calls = []

    def denied():
        calls.append(1)
        return False

    monkeypatch.setattr(readiness.sys, "platform", "darwin")
    monkeypatch.setattr(readiness, "_mac_accessibility", denied)
    t0 = time.perf_counter()
    msg = readiness.preflight(Cfg(), FakeRouter())
    assert (time.perf_counter() - t0) < 0.2
    assert "accessibility" in msg and "Privacy & Security > Accessibility" in msg
    assert readiness.preflight(Cfg(), FakeRouter()) == msg and len(calls) == 1  # cached
    monkeypatch.setattr(readiness, "ENABLED", False)
    assert readiness.preflight(Cfg(), FakeRouter()) == ""


def test_preflight_passes_when_ready_and_refuses_an_excluded_target(monkeypatch):
    monkeypatch.setattr(readiness.sys, "platform", "linux")
    cfg = Cfg(safety={"never_capture_apps": ["1Password"]})
    assert readiness.preflight(cfg, FakeRouter(), title="Notepad") == ""
    msg = readiness.preflight(cfg, FakeRouter(), title="1Password - Vault")
    assert "never_capture_apps" in msg
    monkeypatch.setattr(privacy, "foreground_window",
                        lambda: privacy.WindowInfo("Vault", "1Password.exe", None, True))
    assert "never_capture_apps" in readiness.preflight(cfg, FakeRouter(), goal="click save")


def test_reflex_tool_refuses_before_reading_the_screen(monkeypatch):
    from alice.tools.base import ToolError
    from alice.tools.meta import Reflex

    monkeypatch.setattr(readiness, "preflight", lambda cfg, router=None, title="", goal="": "not ready: fix X")

    class Ctx:
        config = Cfg()
        router = None
        decider = None
        state: dict = {}

    with pytest.raises(ToolError, match="fix X"):
        Reflex().run(Ctx(), goal="scroll down", target="desktop")


def test_computer_task_refuses_before_starting(monkeypatch):
    from alice.tools.base import ToolError
    from alice.tools.computer import ComputerTask

    monkeypatch.setattr(readiness, "preflight", lambda cfg, router=None, title="", goal="": "not ready: fix Y")

    class Ctx:
        config = Cfg()
        router = object()

    with pytest.raises(ToolError, match="fix Y"):
        ComputerTask().run(Ctx(), goal="open settings")


def test_doctor_row_and_cli(monkeypatch, capsys):
    from alice import cli, doctor

    monkeypatch.setattr(readiness, "_linux_session", lambda: "")
    monkeypatch.setattr(readiness.sys, "platform", "linux")
    row = doctor.check_computer_use(Cfg())
    assert row.status == "fail" and "DISPLAY" in row.detail and row.fix
    monkeypatch.setattr(readiness, "_linux_session", lambda: "x11")
    assert doctor.check_computer_use(Cfg(), FakeRouter()).status in ("ok", "warn")

    monkeypatch.setattr(cli, "load_config", Cfg)
    monkeypatch.setattr(cli, "Router", lambda cfg, max_wait=0: FakeRouter())
    monkeypatch.setattr(readiness, "check_computer_use_readiness",
                        lambda cfg, router=None, platform=None, voice=None: readiness.ReadinessReport(
                            "linux", [readiness.ReadinessCheck("display", "Desktop", "missing", "no session", "log in")]))
    assert cli.main(["doctor", "--computer-use", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False and data["checks"][0]["fix"] == "log in"
    assert cli.main(["doctor", "--computer-use"]) == 1
    assert "log in" in capsys.readouterr().out
