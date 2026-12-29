"""Notification channels.

Notifier first passes each notification through the mode policy: any that do not pass are recorded
as "muted" (so one can ask later, "what happened while I was in-game?"), and those that pass go to each channel.
Channels: desktop notification (Windows toast / macOS / notify-send) and each added
callable (system tray, ALICE's voice in the future).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable

from alice import hosts
from alice.core.modes import Policy
from alice.core.store import Store


@dataclass
class Notification:
    title: str
    body: str = ""
    severity: str = "info"  # info | warn | critical
    topic: str = ""         # e.g. "flight", "pc", "task", "health"
    kind: str = "alert"     # alert | task | mode | info | flight
    emotion: str = ""       # if empty, voice chooses the tone itself from severity and topic
    spoken: bool = True     # False: shown only, never read aloud (a finished reply is already on screen, #1018)
    asked: bool = False     # the user asked to be told this at this time (a reminder): no mode holds it back
    read_only: bool = False  # a report on ALICE herself or on the week: shown wherever news is shown, never read aloud


# PowerShell's own AUMID: the last resort, the toast then says "Windows PowerShell".
_PS_AUMID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _as_quote(s: str) -> str:
    """AppleScript string literal: double quotes only, with backslash escapes. Python's repr gave 'single quotes',
    which osascript rejects as a syntax error, so no notification showed on macOS."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def desktop_notify(n: Notification) -> bool:
    """Show the operating system's notification toast. False if failed."""
    try:
        if sys.platform == "win32":
            # As ALICE (its own AppUserModelID, name and icon; a click opens ALICE) through WinRT in this process (#1198).
            from alice import winident

            if winident.toast(n.title, n.body, on_click=winident.open_alice):
                return True
            # WinRT missing or refused: PowerShell shows it, still under ALICE's AUMID when that could be registered.
            app = winident.AUMID if winident.register() else _PS_AUMID
            script = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime]"
                " | Out-Null;"
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
                "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                f"$x=$t.GetElementsByTagName('text');$x.Item(0).InnerText={_ps_quote(n.title)};"
                f"$x.Item(1).InnerText={_ps_quote(n.body)};"
                f"$app={_ps_quote(app)};"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show("
                "[Windows.UI.Notifications.ToastNotification]::new($t))"
            )
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=15,
                               creationflags=flags)
            return r.returncode == 0
        if sys.platform == "darwin":
            script = f"display notification {_as_quote(n.body)} with title {_as_quote(n.title)}"
            r = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
            return r.returncode == 0
        if shutil.which("notify-send"):
            urgency = {"critical": "critical", "warn": "normal"}.get(n.severity, "low")
            r = subprocess.run(["notify-send", "-u", urgency, "-a", "ALICE", n.title, n.body], capture_output=True,
                               timeout=10)
            return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return False


# Notifier of the core running in this process (app runs inside core): notify tool sends from here.
ACTIVE: "Notifier | None" = None
# Where the person uses this ALICE in a browser (hosts.place()): how it is told (alice/app/web_notify.py sets it).
WEB: "Callable[[Notification], object] | None" = None


class Notifier:
    def __init__(self, store: Store, policy: Callable[[], Policy], desktop: bool = True):
        self.store = store
        self.policy = policy
        self.channels: list[Callable[[Notification, Policy], None]] = []
        self._toasted: dict[str, float] = {}
        self._muted: dict[str, float] = {}
        if desktop:
            self.channels.append(self._desktop)
        if hosts.place() == hosts.WEB:
            self.channels.append(self._web)
        global ACTIVE
        ACTIVE = self

    TOAST_REPEAT = 600.0  # sec: the same notification toast is not shown again within this period
    MUTED_REPEAT = 1800.0  # sec: the same muted notification is not recorded again within this period

    def _web(self, n: Notification, pol: Policy) -> None:
        if WEB is not None:
            WEB(n)

    def _desktop(self, n: Notification, pol: Policy) -> None:
        """Windows notification toast. Flight announcements are spoken, toasts spammed during games: do not show.
        Also do not show if the same notification arrives again within 10 min."""
        if n.kind == "flight" or n.topic == "flight":
            return
        key = f"{n.title}|{n.body}"
        now = time.monotonic()
        # A reminder that is due again is shown again: the user asked for each time.
        if not n.asked and now - self._toasted.get(key, -1e9) < self.TOAST_REPEAT:
            return
        self._toasted[key] = now
        desktop_notify(n)

    def send(self, n: Notification) -> bool:
        """Send notification. False if muted by mode policy."""
        pol = self.policy()
        ok = n.asked or pol.allows(n.severity, n.topic)
        if ok:  # voice first: flight announcements should not wait if the log database is busy
            for ch in self.channels:
                try:
                    ch(n, pol)
                except Exception:  # keep other channels running even if one crashes
                    pass
        if not ok:
            # A muted report is retried on each cycle (health report every 10 min during flight): prevent event log
            # from filling with the same line on each retry (Nov 1: 36 "health report", 24 "weekly summary" in 2 days).
            key, now = f"{n.title}|{n.body}", time.monotonic()
            if now - self._muted.get(key, -1e9) < self.MUTED_REPEAT:
                return ok
            self._muted[key] = now
        try:
            self.store.add_event(n.kind, n.title, n.body, n.severity, n.topic, delivered=ok)
        except Exception:  # noqa: BLE001 - notification was delivered even if log write failed
            pass
        return ok
