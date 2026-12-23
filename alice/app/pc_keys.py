"""The API keys that a person marked on their computer for ALICE in the cloud, in their ALICE in the browser.

The account server hands them to her when she starts and whenever the marks change (alice/account/webapps.py). They stay
in this process's memory and are written nowhere, so one whose mark is taken away is gone here too. A key typed in the
browser is the person's word for this place: it comes first, and when it is deleted the computer's is used again.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any

from alice.i18n import _

ON, NONE, NO_PC = "on", "none", "no_pc"  # keys came; a computer is there but marks none; no computer in the account
MOST = 200
LONGEST = 4096


class PcKeys:
    def __init__(self, changed: Callable[[set[str]], None]):
        """changed(names): these keys have another value now, or none."""
        self.changed, self.state = changed, ""
        self._given: dict[str, str] = {}
        self._used: dict[str, str] = {}  # those in use now, put into the environment here
        self._lock = threading.Lock()

    def take(self, data: Any) -> bool:
        """What the account server says. It replaces everything it said before."""
        from alice.sync.logins import env_name_ok

        keys, state = (data.get("keys"), data.get("state")) if isinstance(data, dict) else (None, None)
        if not isinstance(keys, dict) or state not in (ON, NONE, NO_PC) or len(keys) > MOST:
            return False
        with self._lock:
            self._given = {k: v for k, v in keys.items() if env_name_ok(k) and isinstance(v, str) and 0 < len(v) <= LONGEST
                           and v == v.strip() and v.isprintable()}
            self.state = state
            names = self._apply()
        if names:
            self.changed(names)
        return True

    def again(self) -> None:
        """A key was typed or deleted here."""
        with self._lock:
            self._apply()

    def _apply(self) -> set[str]:
        from alice.config import LOADED_ENV_KEYS, read_env

        typed, names = read_env(), set()
        for name, value in list(self._used.items()):
            if self._given.get(name) == value and name not in typed and os.environ.get(name) == value:
                continue
            del self._used[name]
            if name not in typed:
                names.add(name)
                if os.environ.get(name) == value:
                    del os.environ[name]
        for name, value in self._given.items():
            if name in typed or name in os.environ:  # typed here, in use already, or the server owner's
                continue
            os.environ[name] = self._used[name] = value
            LOADED_ENV_KEYS.add(name)
            names.add(name)
        return names

    def uses(self, name: str) -> bool:
        return name in self._used

    def hint(self) -> str:
        """What to do so that the computer's keys work here too; "" when they do, or nobody has said yet."""
        if self.state == NO_PC:
            return _("To use the API keys of your computer here too, sign in to this account in ALICE on your computer: "
                     "Settings, Connections, Cloud and phone.")
        if self.state == NONE:
            return _("To use the API keys of your computer here too, turn them on in ALICE on your computer: Settings, "
                     "Connections, Cloud and phone, What ALICE in the cloud may use.")
        return ""
