"""The server's gateway between an account's devices (#1050 step 6).

A PC that runs PC chats dials out to the server and long-polls here, so it needs no open port and works behind CGNAT.
A phone or desktop sends the PC envelopes (alice/account/envelope.py), and the PC answers the same way. The gateway
only queues and hands over envelopes: it can't read them and can't make them, and it checks only what it must to
deliver one, that the account and the sender are the device that sent it and that the recipient is an approved
device of the same account. The PC checks everything else before it acts.

Queues are in memory and short-lived: an envelope that isn't collected within its validity window is dropped, since the
recipient would refuse it anyway. A device counts as online while it has polled in the last ONLINE seconds.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from alice.account import envelope as ev

POLL_MAX = 25.0  # seconds one poll may wait; under the usual 30 to 60 s proxy timeouts
ONLINE = 60.0
MAX_QUEUED = 500  # envelopes waiting for one device
MAX_QUEUED_BYTES = 16 * 1024 * 1024
ACCOUNT_BYTES = 32 * 1024 * 1024  # for all devices of one account
ALL_BYTES = 128 * 1024 * 1024  # for everyone: the queues are in memory
BATCH = 100  # envelopes handed over per poll


class GatewayError(Exception):
    pass


class Gateway:
    def __init__(self, clock: Callable[[], float] = time.time, ttl: float = ev.WINDOW):
        self._clock = clock
        self._ttl = ttl
        self._cond = threading.Condition()
        self._queues: dict[tuple[str, str], deque[tuple[float, int, dict[str, Any]]]] = {}
        self._sizes: dict[tuple[str, str], int] = {}
        self._polled: dict[tuple[str, str], float] = {}

    def _drop_old(self, key: tuple[str, str], now: float) -> None:
        q = self._queues.get(key)
        while q and q[0][0] < now:
            _, size, _ = q.popleft()
            self._sizes[key] -= size
        if q is not None and not q:
            del self._queues[key]
            self._sizes.pop(key, None)

    def send(self, account: str, sender: str, envelope: Any, size: int) -> str:
        """Queue an envelope that sender (signed in to account) sent. Returns the recipient device id. The caller
        checks first that the recipient is an approved device of the account."""
        try:
            to_account, from_device, to = ev.route(envelope)
        except ev.EnvelopeError as e:
            raise GatewayError(str(e)) from None
        if to_account != account or from_device != sender:
            raise GatewayError("The envelope isn't from this device.")
        if to == sender:
            raise GatewayError("A device can't send to itself.")
        key = (account, to)
        with self._cond:
            now = self._clock()
            self._drop_old(key, now)
            q = self._queues.setdefault(key, deque())
            for other in [k for k in self._queues if k != key]:
                self._drop_old(other, now)
            mine = sum(n for (a, _d), n in self._sizes.items() if a == account)
            if len(q) >= MAX_QUEUED or self._sizes.get(key, 0) + size > MAX_QUEUED_BYTES or mine + size > ACCOUNT_BYTES \
                    or sum(self._sizes.values()) + size > ALL_BYTES:
                if not q:
                    del self._queues[key]
                raise GatewayError("That device has too many messages waiting; try again later.")
            q.append((now + self._ttl, size, envelope))
            self._sizes[key] = self._sizes.get(key, 0) + size
            self._cond.notify_all()
        return to

    def poll(self, account: str, device: str, wait: float) -> list[dict[str, Any]]:
        """Envelopes waiting for this device, waiting up to wait seconds (at most POLL_MAX) for the first one."""
        key = (account, device)
        wait = max(0.0, min(float(wait), POLL_MAX))
        with self._cond:
            deadline = self._clock() + wait
            while True:
                now = self._clock()
                self._polled[key] = now
                self._drop_old(key, now)
                q = self._queues.get(key)
                if q or now >= deadline:
                    break
                self._cond.wait(min(deadline - now, 5.0))
            out = []
            while q and len(out) < BATCH:
                _, size, env = q.popleft()
                self._sizes[key] -= size
                out.append(env)
            if q is not None and not q:
                self._queues.pop(key, None)
                self._sizes.pop(key, None)
            self._polled[key] = self._clock()
            return out

    def online(self, account: str) -> list[str]:
        """The account's devices that polled in the last ONLINE seconds."""
        with self._cond:
            now = self._clock()
            return sorted(d for (a, d), t in self._polled.items() if a == account and now - t <= ONLINE)

    def forget(self, account: str, device: str) -> None:
        """A removed device: drop what waits for it and stop listing it as online."""
        with self._cond:
            self._queues.pop((account, device), None)
            self._sizes.pop((account, device), None)
            self._polled.pop((account, device), None)
            self._cond.notify_all()
