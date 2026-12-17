"""#569: desktop notifications on each platform, with subprocess faked so nothing real is shown."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from alice import winident
from alice.core import notify
from alice.core.notify import Notification, desktop_notify


@pytest.fixture
def runs(monkeypatch):
    """Record each command instead of running it; the return code comes from runs.code."""
    calls: list[dict] = []

    def fake_run(cmd, **kw):
        calls.append({"cmd": cmd, **kw})
        return SimpleNamespace(returncode=fake_run.code, stdout=b"", stderr=b"")

    fake_run.code = 0
    monkeypatch.setattr(notify.subprocess, "run", fake_run)
    return SimpleNamespace(calls=calls, set_code=lambda c: setattr(fake_run, "code", c))


def on(monkeypatch, platform: str, notify_send: bool = True, winrt: bool = False, registered: bool = False) -> list:
    """Pretend to be on `platform`. On Windows the WinRT toast and the AUMID registration are faked too (no real toast,
    no registry write); returns the WinRT toasts asked for."""
    toasts: list = []

    def fake_toast(title, body="", on_click=None):
        toasts.append((title, body, on_click))
        return winrt

    monkeypatch.setattr(notify.sys, "platform", platform)
    monkeypatch.setattr(winident, "toast", fake_toast)
    monkeypatch.setattr(winident, "register", lambda icon=None: registered)
    monkeypatch.setattr(notify.shutil, "which", lambda name: "/usr/bin/notify-send" if notify_send else None)
    return toasts


# ------------------------------------------------------------------------------ Windows
def test_ps_quote_doubles_single_quotes():
    assert notify._ps_quote("ALICE") == "'ALICE'"
    assert notify._ps_quote("it's") == "'it''s'"
    assert notify._ps_quote("''") == "''''''"


def test_windows_toast_goes_through_winrt_as_alice(monkeypatch, runs):
    toasts = on(monkeypatch, "win32", winrt=True)
    assert desktop_notify(Notification("disk full", "C: 95%")) is True
    assert runs.calls == []  # no PowerShell
    ((title, body, on_click),) = toasts
    assert (title, body, on_click) == ("disk full", "C: 95%", winident.open_alice)  # a click opens ALICE


def test_windows_fallback_keeps_alices_aumid_when_registered(monkeypatch, runs):
    on(monkeypatch, "win32", registered=True)
    assert desktop_notify(Notification("t", "b")) is True
    script = runs.calls[0]["cmd"][3]
    assert "$app='Viox.ALICE';" in script and "WindowsPowerShell" not in script


def test_windows_fallback_uses_powershells_aumid_only_as_a_last_resort(monkeypatch, runs):
    on(monkeypatch, "win32", registered=False)
    desktop_notify(Notification("t", "b"))
    assert "WindowsPowerShell\\v1.0\\powershell.exe" in runs.calls[0]["cmd"][3]


def test_windows_toast_runs_powershell_with_quoted_text(monkeypatch, runs):
    on(monkeypatch, "win32")
    monkeypatch.setattr(notify.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert desktop_notify(Notification("Hayat's PC", "disk 'C' is full")) is True
    (call,) = runs.calls
    cmd = call["cmd"]
    assert cmd[:3] == ["powershell", "-NoProfile", "-Command"]
    script = cmd[3]
    assert "$x.Item(0).InnerText='Hayat''s PC';" in script
    assert "$x.Item(1).InnerText='disk ''C'' is full';" in script
    assert "ToastText02" in script
    assert call["creationflags"] == 0x08000000 and call["capture_output"] is True and call["timeout"] == 15


def test_windows_text_cannot_end_the_quoted_string(monkeypatch, runs):
    on(monkeypatch, "win32")
    desktop_notify(Notification("x'; Remove-Item C:\\ -Recurse; '", ""))
    script = runs.calls[0]["cmd"][3]
    assert "InnerText='x''; Remove-Item C:\\ -Recurse; ''';" in script


def test_windows_failed_command_returns_false(monkeypatch, runs):
    on(monkeypatch, "win32")
    runs.set_code(1)
    assert desktop_notify(Notification("t", "b")) is False


# ------------------------------------------------------------------------------ macOS
def test_macos_runs_osascript(monkeypatch, runs):
    on(monkeypatch, "darwin")
    assert desktop_notify(Notification("ALICE", "flight saved")) is True
    (call,) = runs.calls
    assert call["cmd"] == ["osascript", "-e", 'display notification "flight saved" with title "ALICE"']
    assert call["timeout"] == 10


@pytest.mark.parametrize(("text", "literal"), [
    ("it's", '"it\'s"'),
    ('say "hi"', '"say \\"hi\\""'),
    ("C:\\temp", '"C:\\\\temp"'),
    ('both \' and "', '"both \' and \\""'),
])
def test_macos_quotes_text_as_applescript_strings(monkeypatch, runs, text, literal):
    """AppleScript strings use double quotes only, with backslash escapes; Python's repr gave 'single quotes',
    which osascript rejects, so no notification showed on macOS."""
    on(monkeypatch, "darwin")
    desktop_notify(Notification(text, text))
    assert runs.calls[0]["cmd"][2] == f"display notification {literal} with title {literal}"


def test_macos_failed_command_returns_false(monkeypatch, runs):
    on(monkeypatch, "darwin")
    runs.set_code(1)
    assert desktop_notify(Notification("t", "b")) is False


# ------------------------------------------------------------------------------ Linux
@pytest.mark.parametrize(("severity", "urgency"), [("critical", "critical"), ("warn", "normal"), ("info", "low"),
                                                   ("other", "low")])
def test_linux_notify_send_urgency(monkeypatch, runs, severity, urgency):
    on(monkeypatch, "linux")
    assert desktop_notify(Notification("ALICE", "it's \"done\"", severity=severity)) is True
    (call,) = runs.calls
    # A list of arguments: the shell never sees the text, so quotes need no escaping.
    assert call["cmd"] == ["notify-send", "-u", urgency, "-a", "ALICE", "ALICE", "it's \"done\""]
    assert call["timeout"] == 10


def test_linux_without_notify_send_returns_false(monkeypatch, runs):
    on(monkeypatch, "linux", notify_send=False)
    assert desktop_notify(Notification("t", "b")) is False
    assert runs.calls == []


def test_linux_failed_command_returns_false(monkeypatch, runs):
    on(monkeypatch, "linux")
    runs.set_code(2)
    assert desktop_notify(Notification("t", "b")) is False


# ------------------------------------------------------------------------------ errors
@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("error", [FileNotFoundError("no such program"), PermissionError("denied"),
                                   subprocess.TimeoutExpired("cmd", 10)])
def test_a_command_that_cannot_run_returns_false(monkeypatch, platform, error):
    on(monkeypatch, platform)

    def boom(*a, **kw):
        raise error

    monkeypatch.setattr(notify.subprocess, "run", boom)
    assert desktop_notify(Notification("t", "b")) is False


# ------------------------------------------------------------------------------ Notifier
class _Store:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.events: list[tuple] = []

    def add_event(self, *a, **kw):
        if self.fail:
            raise OSError("database is locked")
        self.events.append((a, kw))


def test_a_crashing_channel_does_not_stop_the_others(monkeypatch):
    from alice.core.modes import Policy

    monkeypatch.setattr(notify, "ACTIVE", None)  # Notifier() replaces the process-wide notifier
    got: list[str] = []
    n = notify.Notifier(_Store(), lambda: Policy(mode="normal"), desktop=False)
    n.channels += [lambda note, pol: 1 / 0, lambda note, pol: got.append(note.title)]
    assert n.send(Notification("disk full", severity="warn")) is True
    assert got == ["disk full"]


def test_a_failing_event_log_does_not_lose_the_notification(monkeypatch):
    from alice.core.modes import Policy

    monkeypatch.setattr(notify, "ACTIVE", None)  # Notifier() replaces the process-wide notifier
    got: list[str] = []
    n = notify.Notifier(_Store(fail=True), lambda: Policy(mode="normal"), desktop=False)
    n.channels.append(lambda note, pol: got.append(note.title))
    assert n.send(Notification("backup done")) is True
    assert got == ["backup done"]
