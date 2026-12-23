"""One Gemini Live conversation over several connections (#1604).

The service ends a connection after a while (its docs: about 10 minutes, about an hour for the newest models) and says so
shortly before (`goAway`). `Renewing` stands in for the connection: it remembers the newest resumption handle the service
gives, in memory only, and once `goAway` came it opens the next connection with it in the first quiet moment: nobody
speaks, no answer is coming and no tool call waits for its result. What is said while it opens is sent afterwards. The
service carries the conversation over, so nothing is told or done twice.

A session has one connection at a time: with the old one still open the service refuses the handle ("session is already connected
to an existing client", every renewal in a user's log of 23 December 2026). So the old one is closed as soon as the network
has a new one ready, just before the handle is sent.

When that can't be done, `goAway` is passed on and whoever uses the connection does what they did before.

Google doesn't say whether a resumed connection counts as one of a free key's sessions of the day.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from array import array
from typing import Any, Callable

from alice.voice.live_mind import still_thinking

SPEECH = 600  # the loudest sample of a piece of sound that is taken for speech
CALM = 0.8  # s without speech
MARGIN = 5.0  # s before the service ends it: now or never
LOOK = 0.1  # s between two looks for a quiet moment
GOODBYE = 1.0  # s: the longest wait for the old connection to be closed


def _seconds(left: Any) -> float:
    """"50s", or {"seconds": 50}."""
    try:
        return float(left.get("seconds") or 0) if isinstance(left, dict) else float(str(left or "").rstrip("s"))
    except ValueError:
        return 0.0


class Renewing:
    def __init__(self, ws: Any, reopen: Callable[[str, Callable[[], None]], Any], log: Callable[[str], None] = lambda s: None):
        self.ws, self._reopen, self._log = ws, reopen, log
        self._lock = threading.RLock()  # what is sent waits while the next connection opens
        self._handle = ""
        self._had = False  # it can be renewed at all
        self._away: Any = None  # the service's goodbye
        self._until = 0.0  # ...and when it takes effect
        self._calls: set[str] = set()  # tool calls without a result
        self._owed = False  # an answer is coming
        self._talking = False  # between the start and the end of what the user says, where the key tells them
        self._loud = -1e9  # the last speech
        self._closed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self.ws, name)

    # ------------------------------------------------------------------ what passes
    def send(self, data: str) -> None:
        with self._lock:
            self._out(data)
            self.ws.send(data)

    def _out(self, data: str) -> None:
        msg = json.loads(data)
        real = msg.get("realtimeInput") or {}
        if "audio" in real:
            pcm = base64.b64decode(real["audio"]["data"])
            if pcm and max(array("h", pcm[:len(pcm) // 2 * 2]), default=0) > SPEECH:
                self._loud = time.monotonic()
        elif "activityStart" in real:
            self._talking = True
        elif "activityEnd" in real:
            self._talking, self._owed = False, True
        elif "toolResponse" in msg:
            rows = msg["toolResponse"].get("functionResponses") or []
            self._calls -= {str(r.get("id")) for r in rows}
            self._owed = any(r.get("scheduling") != "SILENT" for r in rows)
        elif (msg.get("clientContent") or {}).get("turnComplete"):
            self._owed = True

    def _in(self, raw: Any) -> dict[str, Any]:
        """Note what a message changes; only those with something to note are read."""
        text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        if not any(k in text for k in ("sessionResumptionUpdate", "goAway", "toolCall", "turnComplete", "inputTranscription", "modelTurn")):
            return {}
        if '"modelTurn"' in text and "turnComplete" not in text and "toolCall" not in text:
            self._owed = True  # a piece of sound: nothing else to read in it
            return {}
        msg = json.loads(text)
        sc = msg.get("serverContent") or {}
        if sc.get("inputTranscription") or sc.get("modelTurn"):
            self._owed = True
        self._calls |= {str(c.get("id")) for c in (msg.get("toolCall") or {}).get("functionCalls") or []}
        self._calls -= {str(i) for i in (msg.get("toolCallCancellation") or {}).get("ids") or []}
        if sc.get("turnComplete") and not still_thinking(msg):
            self._owed = False
        news = msg.get("sessionResumptionUpdate")
        if news is not None:  # between two handles the service can't carry over what is happening
            self._handle = str(news.get("newHandle") or "") if news.get("resumable") else ""
            self._had = self._had or bool(self._handle)
        return msg

    def recv(self, timeout: float | None = None) -> Any:
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            if self._away is not None:
                if self._now():
                    self._renew()
                elif time.monotonic() > self._until - 1:
                    raw, self._away = self._away, None
                    return raw
            try:
                raw = self._next(end)
            except TimeoutError:
                if end is not None and time.monotonic() >= end:
                    raise
                continue
            msg = self._in(raw)
            if "goAway" in msg and self._had:
                self._away = raw
                self._until = time.monotonic() + max(2.0, _seconds((msg["goAway"] or {}).get("timeLeft")))
                continue
            if set(msg) == {"sessionResumptionUpdate"}:
                continue
            return raw

    def _next(self, end: float | None) -> Any:
        if self._away is None:
            return self.ws.recv() if end is None else self.ws.recv(timeout=max(0.0, end - time.monotonic()))
        return self.ws.recv(timeout=LOOK if end is None else max(0.0, min(LOOK, end - time.monotonic())))

    # ------------------------------------------------------------------ the next connection
    def _now(self) -> bool:
        if not self._handle or self._calls or self._talking or self._closed:
            return False
        now = time.monotonic()
        return (not self._owed and now - self._loud > CALM) or now > self._until - MARGIN

    def _renew(self) -> None:
        with self._lock:
            away, self._away, old = self._away, None, self.ws
            left = threading.Event()

            def leave() -> None:
                """`_reopen` calls it when the next connection stands and before it asks for the session."""
                if not left.is_set():
                    left.set()
                    self._shut(old).join(GOODBYE)

            try:
                ws = self._reopen(self._handle, leave)
            except Exception as e:  # noqa: BLE001 - whoever uses it goes on as without this
                self._log(f"live: the connection could not be renewed ({type(e).__name__}: {str(e)[:160]})")
                self._handle, self._away = "", away  # the old one, if it is still there, works for a moment: passed on at the last
                if left.is_set():
                    self._until = 0.0  # it isn't: passed on now
                return
            self.ws, self._owed = ws, False
            self._log("live: connection renewed, the conversation goes on")
        if self._closed:
            self._shut(ws)
        leave()

    @staticmethod
    def _shut(ws: Any) -> threading.Thread:
        def run() -> None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - gone already
                pass

        t = threading.Thread(target=run, daemon=True, name="alice-live-bye")
        t.start()
        return t

    def close(self) -> None:
        self._closed = True
        self.ws.close()
