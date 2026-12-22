"""The way back from a service (Google, Spotify, ...) that a person connects to their ALICE on the web.

The service is told one fixed address of this server, https://<web host>/connect/return, and the browser comes back to it
with a code. This server only sees that the right browser brought it: the state is made here, belongs to one session of
one account, works once and not for long. Then the code goes to that person's own ALICE and to nobody else; the secret
that turns it into a token (PKCE) is hers and was never here (alice/connect/web.py). Nothing is kept or written down."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any

from alice.account import webapps

PATH = "/connect/return"
HERS = "/api/connect/web"
WAIT = 600.0
MOST = 5  # trips of one browser at once


class Returns:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._trips: dict[str, tuple[str, float]] = {}  # state: (the browser's session, when it began)
        self._lock = threading.Lock()

    def begin(self, browser: str) -> str:
        state, now = secrets.token_urlsafe(32), self.clock()
        with self._lock:
            self._trips = {s: t for s, t in self._trips.items() if now - t[1] <= WAIT}
            mine = [s for s, t in self._trips.items() if t[0] == browser]
            for old in mine[:max(0, len(mine) - MOST + 1)]:
                del self._trips[old]
            self._trips[state] = (browser, now)
        return state

    def take(self, state: str, browser: str) -> bool:
        """Did this browser begin that trip? Another browser's try doesn't end it."""
        with self._lock:
            trip = self._trips.get(state)
            if trip is None or trip[0] != browser:
                return False
            del self._trips[state]
        return self.clock() - trip[1] <= WAIT


def ask(app: webapps.App, data: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
    """What her own part of it answers. OSError or ValueError when there is no answer."""
    body = json.dumps(data).encode()
    with webapps.connect(app.path) as sock:
        sock.settimeout(timeout)
        webapps.send_head(sock, app.token, "POST", HERS, {"Content-Type": "application/json", "Content-Length": str(len(body))})
        sock.sendall(body)
        _status, _headers, answer = webapps.read_head(sock)
        while len(answer) < 100_000 and (part := sock.recv(65536)):
            answer += part
    found = json.loads(answer)
    if not isinstance(found, dict):
        raise ValueError("not an answer")
    return found
