"""An open Gemini Live connection between two uses (#1590).

Opening one takes most of a second, and on a free key Google counts them: 20 a day for the newest model. So a session that
is done hands its connection over instead of closing it, and the next one goes on with it. While it waits nothing goes out
but the library's ping: no sound, no picture. What the service still says about the last use is read and dropped here; a
connection it wants to end, that no longer answers, or whose last answer is not complete is not used again.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

DONE = "The app has dealt with it. Say nothing and wait for the user."


@dataclass
class Row:
    ws: Any
    model: str
    owed: bool = False  # an answer of the last use is still coming
    facts: dict[str, Any] = field(default_factory=dict)  # what the next user of it wants to compare
    at: float = field(default_factory=time.time)
    seen: float = field(default_factory=time.time)  # the last sign of life
    dead: bool = False
    out: threading.Event = field(default_factory=threading.Event)
    free: threading.Event = field(default_factory=threading.Event)


def shut(ws: Any) -> None:
    """Close without making anyone wait for the goodbye."""
    def run() -> None:
        try:
            ws.close()
        except Exception:  # noqa: BLE001 - gone already
            pass

    threading.Thread(target=run, daemon=True, name="alice-live-bye").start()


class Line:
    PING = 20.0  # s
    LIVES = 110.0  # s: Google ends a connection that sent nothing for 120, a ping doesn't count, and it says so only then
    LOOK = 0.05  # s: how fast it is handed over

    def __init__(self, on: Callable[[], bool] = lambda: True, log: Callable[[str], None] = lambda s: None):
        self._on, self._log = on, log
        self._row: Row | None = None
        self._lock = threading.Lock()

    @property
    def waiting(self) -> bool:
        return self._row is not None

    def put(self, ws: Any, model: str, owed: bool = False, calls: Any = (), **facts: Any) -> None:
        """`calls`: (id, name) of tool calls nobody answered."""
        row = Row(ws, model, owed or bool(calls), facts)
        if calls:
            self._answer(row, list(calls))
        with self._lock:
            old, self._row = self._row, row
        if old is not None:
            self._release(old)
            shut(old.ws)
        threading.Thread(target=self._sit, args=(row,), daemon=True, name="alice-live-line").start()

    def take(self, fits: Callable[[Row], bool] = lambda row: True) -> Row | None:
        with self._lock:
            row, self._row = self._row, None
        if row is None:
            return None
        self._release(row)
        # After the computer slept a connection can be dead without knowing it: ask.
        asked = time.time() - row.seen < self.PING + 10 or self._answers(row)
        if row.dead or row.owed or not asked or not row.free.is_set() or not fits(row):
            shut(row.ws)
            return None
        return row

    def drop(self) -> None:
        with self._lock:
            row, self._row = self._row, None
        if row is not None:
            self._release(row)
            shut(row.ws)

    # ------------------------------------------------------------------ while it waits
    @staticmethod
    def _release(row: Row) -> None:
        row.out.set()
        row.free.wait(1.0)

    @staticmethod
    def _answers(row: Row) -> bool:
        try:
            return row.ws.ping().wait(1.0)
        except Exception:  # noqa: BLE001 - it doesn't
            return False

    @staticmethod
    def _answer(row: Row, calls: list[tuple[str, str]]) -> None:
        try:
            row.ws.send(json.dumps({"toolResponse": {"functionResponses": [
                {"id": i, "name": n, "response": {"result": DONE}, **({} if row.facts.get("how") else {"scheduling": "SILENT"})}
                for i, n in calls]}}))
        except Exception:  # noqa: BLE001
            row.dead = True

    def _sit(self, row: Row) -> None:
        from alice.voice.live import decode
        from alice.voice.live_mind import only_the_end

        pong: Any = None
        asked = looked = time.time()
        try:
            while not row.out.is_set() and not row.dead:
                try:
                    msg = decode(row.ws.recv(timeout=self.LOOK))
                    msg = only_the_end(msg) if row.facts.get("how") else msg
                    row.seen = time.time()
                    if "goAway" in msg:
                        row.dead = True
                    calls = (msg.get("toolCall") or {}).get("functionCalls") or []
                    if calls:  # it came after everybody had left
                        row.owed = True
                        self._answer(row, [(str(c.get("id") or ""), str(c.get("name") or "")) for c in calls])
                    if (msg.get("serverContent") or {}).get("turnComplete"):
                        row.owed = False
                    continue
                except TimeoutError:
                    pass  # nothing came: look at the clocks below
                now = time.time()
                if now - row.at > self.LIVES:
                    row.dead = True
                    break
                if pong is not None and pong.is_set():
                    row.seen, pong = now, None
                if pong is not None and now - asked > 10:
                    row.dead = True
                elif pong is None and now - asked > self.PING and hasattr(row.ws, "ping"):
                    pong, asked = row.ws.ping(), now
                if now - looked > 3:
                    looked = now
                    row.dead = row.dead or not self._on()
        except Exception:  # noqa: BLE001 - closed
            row.dead = True
        finally:
            row.free.set()
        if row.dead:
            with self._lock:
                mine = self._row is row
                if mine:
                    self._row = None
            if mine:
                self._log(f"live one model: the waiting connection ended after {time.time() - row.at:.0f} s")
                shut(row.ws)
