"""Wait for a short (5-hour) usage limit to reset and carry on by itself (#966).

When a turn stops because every model is at its usage limit and the limit that blocks it is the provider's short,
session window (Claude's 5-hour window, ChatGPT's primary window), the work is not over: it can go on when the window
resets. ALICE reads the reset time, waits until one minute after it, and sends the chat or task "continue" itself,
like Claude Code does. Weekly, daily and monthly quotas keep the old behaviour (stop and tell the user): waiting days
for them is not what anyone wants.

Where the reset time comes from, in order:
- the cliproxy accounts' quota windows (alice/app/cliproxy.py: each window has a span, "short" or "long"): the
  earliest reset of an account whose short window is full and whose long window is not;
- an explicit wait in the provider's error text ("resets in 2h 13m", "try again in 47 minutes").

The planned resumes are kept in ~/.alice/resume.json, so an app restart does not lose them.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from alice.config import alice_home

MARGIN = 60.0  # s after the reset: the provider's clock and ours differ a little
SHORT_MAX = 6 * 3600.0  # s: a wait longer than this is not a session limit
TEXT_MIN = 5 * 60.0  # s: a shorter wait named in an error is a per-minute rate limit the router retries itself
TICK = 20.0  # s between checks of the planned resumes
RESUME_TEXT = ("[Usage limit reset] The usage limit that stopped your last turn has reset. Continue the work "
               "from where you stopped; don't start over.")

_LIMIT_WORDS = ("[quota]", "[rate_limit]", "usage limit", "rate limit", "rate_limit", "auth_unavailable",
                "resource_exhausted", "429", "limit reached")
_LONG_WORDS = ("weekly", "per week", "7-day", "7 day", "7d", "daily", "per day", "monthly", "per month",
               "billing", "credit balance", "insufficient")


def _accounts() -> list[dict[str, Any]]:
    from alice.quota_watch import proxy_accounts

    try:
        return proxy_accounts()
    except Exception:  # noqa: BLE001 - proxy off or broken: no reset time from it
        return []


_ROUTE_RX = re.compile(r"\bcliproxy(?:-([a-z0-9]+))?:(\S+?):")


def _failing_services(text: str) -> set[str]:
    """The cliproxy services whose routes failed: "cliproxy-claude:claude-opus-5-5: ..." -> claude. A plain
    "cliproxy:<model>" route counts for a service named in the model ("cliproxy:claude-sonnet" -> claude). Other
    providers' routes (openrouter:anthropic/claude-...) don't: their limits are not the proxy accounts'."""
    out: set[str] = set()
    from alice.app.cliproxy import model_group

    for service, model in _ROUTE_RX.findall(text):
        group = {"gpt": "codex", "openai": "codex", "chatgpt": "codex"}.get(g := model_group(model)[0], g)
        named = next((s for s in ("claude", "codex", "gemini", "antigravity", "grok", "qwen") if s in model), "")
        out.add(service or (group if group != "other" else named))
        if not service and named == "gemini":  # Google's models come from either kind of account
            out.add("antigravity")
    out.discard("")
    return out


def _from_accounts(accounts: list[dict[str, Any]], text: str, now: float) -> float | None:
    """The earliest reset of a short window that blocks an account of the failing service; None if an account of
    that service is ready (the failure is something else) or none is blocked by a short window only."""
    services = _failing_services(text)
    resets: list[float] = []
    for acc in accounts:
        provider = str(acc.get("provider") or "").lower()
        if not provider or provider not in services or acc.get("disabled") or acc.get("needs_sign_in"):
            continue
        windows = (acc.get("quota") or {}).get("windows") or []
        if any(w.get("span") == "long" and int(w.get("percent") or 0) >= 100 for w in windows):
            continue  # the weekly window is full too: this account does not come back in hours
        full = [float(w.get("reset") or 0) for w in windows
                if w.get("span") == "short" and int(w.get("percent") or 0) >= 100 and float(w.get("reset") or 0) > now]
        if full:
            resets.append(min(full))
        elif acc.get("ready"):
            return None
    return min(resets) if resets else None


_WAIT_RX = re.compile(
    r"(?:reset|resets|try again|retry|available again)\D{0,30}?(?=\d)"
    r"(?:(\d+)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*m(?!s)(?:in(?:ute)?s?)?)?(?:\s*(\d+)\s*s(?:ec(?:ond)?s?)?)?", re.I)


def _from_text(text: str) -> float | None:
    """Seconds named in the error text ("resets in 2h 13m", "try again in 47 minutes"); None if there is none."""
    best: float | None = None
    for m in _WAIT_RX.finditer(text):
        h, mnt, s = (int(x) if x else 0 for x in m.groups())
        secs = h * 3600 + mnt * 60 + s
        if secs > 0:
            best = secs if best is None else min(best, secs)
    return best


def short_limit_reset(errors: list[str], now: float | None = None,
                      accounts: Callable[[], list[dict[str, Any]]] = _accounts) -> float | None:
    """When the failures are a short (session) usage limit: the time (epoch) it resets. None otherwise."""
    now = time.time() if now is None else now
    # Each model's own error: the daily quota of one is no reason to give up another that is back in an hour
    text = "\n".join(e for x in errors if not any(w in (e := str(x).lower()) for w in _LONG_WORDS))
    if not text or not any(w in text for w in _LIMIT_WORDS):
        return None
    reset = _from_accounts(accounts(), text, now)
    if reset is None:
        secs = _from_text(text)
        reset = now + secs if secs and secs >= TEXT_MIN else None
    if reset is None or reset - now > SHORT_MAX:
        return None
    return max(reset, now)


# ------------------------------------------------------------------------------------- planned resumes
def _path() -> Path:
    return alice_home() / "resume.json"


class Resumer:
    """Planned resumes: {sid: {"at": epoch, "reset": epoch, "gen": str}}. A thread checks them every TICK seconds and
    calls send(sid, RESUME_TEXT) when one is due; plans survive a restart (resume.json).

    Every plan has a generation ("gen"). A resume is sent only after it claims that generation: the claim takes the
    row out of the file under the lock, so a tick, Continue now, Cancel and a new plan for the same chat compete for
    one claim (#1295). A tick that read a plan which was cancelled or replaced meanwhile finds no claim and sends
    nothing; a failed send puts back only its own plan, and never over a newer one or after a cancel."""

    def __init__(self, send: Callable[[str, str], bool], busy: Callable[[str], bool] = lambda sid: False,
                 path: Path | None = None, tick: float = TICK,
                 on_done: Callable[[str, str], None] = lambda sid, how: None):
        """on_done(sid, how): the plan ended ("continued", "cancelled", "taken_over"); the app updates the chat's card."""
        self.send, self.busy, self.tick, self.on_done = send, busy, tick, on_done
        self.path = path or _path()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sending: dict[str, str] = {}  # sid -> the generation whose resume is being sent right now

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in data.items() if isinstance(v, dict) and v.get("at")} if isinstance(data, dict) else {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass  # not kept across a restart; the plan in memory still runs

    def plan(self, sid: str, reset: float) -> float:
        """Plan a resume one minute after reset; returns the time it will run. A new plan replaces the chat's old one
        (a new generation): a tick that already read the old one cannot send it any more."""
        at = float(reset) + MARGIN
        with self._lock:
            data = self._load()
            data[sid] = {"at": at, "reset": float(reset), "gen": uuid.uuid4().hex}
            self._save(data)
        return at

    def planned(self, sid: str) -> float:
        with self._lock:
            return float((self._load().get(sid) or {}).get("at") or 0)

    def _drop(self, sid: str) -> bool:
        with self._lock:
            data = self._load()
            gone = data.pop(sid, None) is not None
            if gone:
                self._save(data)
            self._sending.pop(sid, None)  # a resume being sent now may not put its plan back if it fails
        return gone

    def cancel(self, sid: str, how: str = "cancelled") -> bool:
        """Drop the plan. how: what the card says it ended with ("cancelled" by its button or a stop,
        "taken_over" when the user wrote to the chat themselves). True means no resume of that plan will be sent."""
        gone = self._drop(sid)
        if gone:
            self.on_done(sid, how)
        return gone

    def _claim(self, sid: str, gen: str | None = None, now: float | None = None) -> dict[str, Any] | None:
        """Take the plan out of the file for sending: only the plan of that generation (gen None: whatever plan the
        chat has), only when it is due by now (None: any time), and only when no resume of the chat is being sent."""
        with self._lock:
            data = self._load()
            row = data.get(sid)
            if row is None or sid in self._sending:
                return None
            if gen is not None and str(row.get("gen") or "") != gen:
                return None
            if now is not None and float(row.get("at") or 0) > now:
                return None
            del data[sid]
            self._save(data)
            self._sending[sid] = str(row.get("gen") or "")
            return row

    def _run(self, sid: str, row: dict[str, Any]) -> bool:
        """Send the claimed resume. When it fails, the plan goes back for the next tick (a full app retries), unless
        it was cancelled or a newer plan was made while it was being sent."""
        gen = str(row.get("gen") or "")
        try:
            ok = bool(self.send(sid, RESUME_TEXT))
        except Exception:  # noqa: BLE001 - kept for the next tick
            ok = False
        with self._lock:
            mine = self._sending.get(sid) == gen
            if mine:
                del self._sending[sid]
            newer = sid in self._load()
            if not ok and mine and not newer:
                data = self._load()
                data[sid] = row
                self._save(data)
        if ok and not newer:
            self.on_done(sid, "continued")
        return ok

    def now(self, sid: str) -> bool:
        """Continue now instead of waiting."""
        row = self._claim(sid)
        return row is not None and self._run(sid, row)

    def due(self, now: float | None = None) -> list[str]:
        """Send every resume whose time has come (a chat still busy waits for the next tick)."""
        now = time.time() if now is None else now
        sent: list[str] = []
        for sid, row in list(self._load().items()):
            if float(row.get("at") or 0) > now or self.busy(sid):
                continue
            claimed = self._claim(sid, gen=str(row.get("gen") or ""), now=now)
            if claimed is not None and self._run(sid, claimed):
                sent.append(sid)
        return sent

    def start(self) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.wait(self.tick):
                self.due()

        self._thread = threading.Thread(target=loop, daemon=True, name="alice-limit-resume")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
