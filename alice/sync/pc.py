"""The PC's side of the account sync, run by the core (alice/core/service.py) while the PC is signed in.

One job, at most one run at a time in a background thread: it writes the chat list (chats.py) when it changed. It
uses the account client the app's Settings → Account page and the gateway bridge use (account_panel.shared()), so the PC
refreshes its sign-in in one place only. Nothing runs when the PC isn't signed in and approved.
"""

from __future__ import annotations

import logging
import platform
import threading
import time
from typing import Any, Callable

from alice.sync import chats, items

log = logging.getLogger(__name__)

EVERY = 15.0  # seconds between two looks; each part keeps its own pace


def signed_in_client() -> Any:
    """The PC's signed-in, approved account client, or None."""
    from alice.app import account_panel

    try:
        c = account_panel.shared().client()
    except Exception:  # noqa: BLE001 - no keys or a broken session file: not signed in
        return None
    return c if c is not None and c.state == "approved" else None


def _name() -> str:
    return (platform.node() or "PC")[:60]


class PcSync:
    def __init__(self, client: Callable[[], Any] = signed_in_client, clock: Callable[[], float] = time.time,
                 running: Callable[[], list[str]] | None = None):
        self.client = client
        self.clock = clock
        # the core's job (no clock or running list given) uses the pusher forget() resets; tests get their own
        default = running is None and clock is time.time
        self.chats = PUSHER if default else chats.ChatListPusher(clock, running)
        self._thread: threading.Thread | None = None
        self._last = 0.0
        self._errors: dict[str, float] = {}

    def run_once(self) -> dict[str, Any]:
        """One pass over every part; returns what each did. A part that fails doesn't stop the others."""
        c = self.client()
        if c is None:
            return {"signed_in": False}
        out: dict[str, Any] = {"signed_in": True}
        try:
            out["chats"] = self.chats.tick(items.ClientIO(c, "devices"), c.keys.device_id, _name())
        except Exception as e:  # noqa: BLE001 - logged once an hour, tried again next time
            self._error("chats", e)
            out["chats"] = "error"
        return out

    def _error(self, part: str, e: Exception) -> None:
        now = self.clock()
        if now - self._errors.get(part, 0.0) > 3600:
            self._errors[part] = now
            log.warning("account sync (%s) failed: %s", part, e)

    def maybe_start(self) -> bool:
        """From the core's tick: start a pass in the background if EVERY has passed and none is running."""
        now = time.monotonic()
        if (self._thread is not None and self._thread.is_alive()) or 0 <= now - self._last < EVERY:
            return False
        self._last = now
        self._thread = threading.Thread(target=self._safe_run, daemon=True, name="alice-account-sync")
        self._thread.start()
        return True

    def _safe_run(self) -> None:
        try:
            self.run_once()
        except Exception as e:  # noqa: BLE001 - a background pass must never take the core down
            self._error("pass", e)


# The pusher the core's sync job uses, shared with forget(): signing out waits for a pass that is writing, and resets
# what the job last wrote, so the list is written again after the next sign-in.
PUSHER = chats.ChatListPusher()


def forget(client: Any) -> None:
    """Before signing out: remove what only this PC keeps up to date (its chat list)."""
    PUSHER.forget(items.ClientIO(client, "devices"))
