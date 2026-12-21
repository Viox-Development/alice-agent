"""What the one live model used today, and what that costs with a paid key (#1590).

The service reports the tokens of each answer, everything the session still remembers included, and Google bills them that
way. The rows stay on this computer (~/.alice/voice/live-usage.jsonl: numbers and the model's name, no words). The prices
are Google's for its Live models (December 2026); the bill is Google's, this is an estimate of it. A free key pays nothing,
and nothing here can tell which kind the key is.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

IN = {"TEXT": 0.75, "AUDIO": 3.0, "IMAGE": 1.0, "VIDEO": 1.0}  # USD per million tokens
OUT = {"TEXT": 4.5, "AUDIO": 12.0}
MAX_BYTES = 512_000
_lock = threading.Lock()


def path() -> Path:
    from alice.config import alice_home

    return alice_home() / "voice" / "live-usage.jsonl"


def cost(usage: dict[str, Any]) -> float:
    """USD for one answer. Tokens the service gives no kind for are priced as pictures in, and sound out."""
    total = 0.0
    for count, details, prices, other in (("promptTokenCount", "promptTokensDetails", IN, IN["IMAGE"]),
                                          ("responseTokenCount", "responseTokensDetails", OUT, OUT["AUDIO"])):
        left = int(usage.get(count) or 0)
        for row in usage.get(details) or []:
            n = int(row.get("tokenCount") or 0)
            left -= n
            total += n * prices.get(str(row.get("modality")), other)
        total += max(0, left) * other
    return (total + int(usage.get("thoughtsTokenCount") or 0) * OUT["TEXT"]) / 1e6


class Meter:
    """The answers of one use of a connection, written down when it ends or after a while."""

    EVERY = 60.0  # s

    def __init__(self) -> None:
        self.answers = self.tokens = 0
        self.usd = 0.0
        self._last: dict[str, Any] = {}
        self._at = time.monotonic()

    def add(self, usage: dict[str, Any], model: str) -> None:
        if not usage or usage == self._last:  # the same report can come twice
            return
        self._last = usage
        self.answers += 1
        self.tokens += int(usage.get("totalTokenCount") or 0) or sum(
            int(usage.get(k) or 0) for k in ("promptTokenCount", "responseTokenCount"))
        self.usd += cost(usage)
        if time.monotonic() - self._at > self.EVERY:
            self.write(model)

    def write(self, model: str) -> None:
        if not self.answers:
            return
        row = {"ts": round(time.time()), "model": model, "answers": self.answers, "tokens": self.tokens, "usd": round(self.usd, 6)}
        self.answers = self.tokens = 0
        self.usd, self._at = 0.0, time.monotonic()
        try:
            with _lock:
                p = path()
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                if p.stat().st_size > MAX_BYTES:
                    p.write_text("".join(p.read_text(encoding="utf-8").splitlines(keepends=True)[-1000:]), encoding="utf-8")
        except OSError:
            pass  # a number for the user to look at; never in the way of a request


def today() -> dict[str, Any]:
    """{"answers", "tokens", "usd"} since midnight here."""
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    out: dict[str, Any] = {"answers": 0, "tokens": 0, "usd": 0.0}
    try:
        lines = path().read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return out
    for line in lines:
        try:
            row = json.loads(line)
            if float(row["ts"]) >= start:
                out = {k: out[k] + type(out[k])(row[k]) for k in out}
        except (ValueError, KeyError, TypeError):  # half a line
            continue
    out["usd"] = round(out["usd"], 4)
    return out
