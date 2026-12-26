"""Which Gemini Live model the one-model mode talks to (#1590): the newest that hears, sees and calls tools.

Google's own list for the user's key says what there is, asked at most twice a day in the background, so a newer Live
model is used without an update of ALICE. Its name must be a plain Live model's: previews, translators, transcribers and
the models that think longer before they speak are left out, and so are those with another protocol (Gemini Live Duplex:
the list doesn't give it `bidiGenerateContent`). One that refuses, or whose free daily sessions are used up, rests for an
hour, and the next newest takes over. When the key itself has no money left, no model of it answers: all of them stop at
once and one is asked again every ten minutes.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Callable

KNOWN = ["gemini-live-1", "gemini-4-live", "gemini-3.8-live"]  # until Google's list is here (December 2026)
FRESH = 12 * 3600.0  # s
RETRY = 600.0  # s after a failed look
REST = 3600.0  # s
UNPAID = 600.0  # s until the key is tried again
# A free key's "check your plan and billing details" is a usual limit, not this. Google sends 402, 429 or a closed socket.
_EMPTY = re.compile(r"pre-?pay(ment)?\b.{0,20}\bcredits?|credits? (are |is )?depleted|payment required|\b402\b", re.I)
_CAP = re.compile(r"spend(ing)?[ -](cap|limit)", re.I)
_NEW = re.compile(r"gemini-live-(\d+(?:\.\d+)?)")  # the newer way of naming them
_OLD = re.compile(r"gemini-(\d+(?:\.\d+)?)-live")

_lock = threading.Lock()
_found: list[str] = []
_next_look = 0.0
_rests: dict[str, float] = {}
_broke: dict[str, tuple[str, float]] = {}  # key -> (why, until when nothing is asked with it)
_told: dict[tuple[str, str], float] = {}  # (key, why) -> when the user heard of it


def _rank(name: str) -> tuple[int, float] | None:
    for era, rx in ((1, _NEW), (0, _OLD)):
        m = rx.fullmatch(name)
        if m:
            return era, float(m.group(1))
    return None


def pick(rows: list[dict[str, Any]]) -> list[str]:
    """The usable ones of Google's model list, newest first."""
    names = {str(r.get("name") or "").split("/", 1)[-1] for r in rows
             if "bidiGenerateContent" in (r.get("supportedGenerationMethods") or [])}
    ranked = [(rank, n) for n in names if (rank := _rank(n)) is not None and rank >= (0, 3.8)]
    return [n for _rank_, n in sorted(ranked, reverse=True)]


def look(key: str, get: Callable[..., Any] | None = None) -> None:
    """Ask Google which models this key has. Uses no quota; the key goes in a header."""
    global _next_look
    import httpx

    get = get or httpx.get
    wait = RETRY
    rows: list[dict[str, Any]] = []
    try:
        token = ""
        for _page in range(10):
            r = get("https://generativelanguage.googleapis.com/v1beta/models", timeout=15, headers={"x-goog-api-key": key},
                    params={"pageSize": 1000, **({"pageToken": token} if token else {})})
            r.raise_for_status()
            data = r.json()
            rows += data.get("models") or []
            token = data.get("nextPageToken") or ""
            if not token:
                break
        wait = FRESH
    except Exception:  # noqa: BLE001 - offline, or a key without the list: what is known is used
        rows = []
    got = pick(rows)
    with _lock:
        if got:
            _found[:] = got
        _next_look = time.monotonic() + wait


def keys(cfg: Any) -> list[str]:
    """The user's Gemini keys in their order: GEMINI_API_KEY, then GEMINI_API_KEY_2, _3 (as alice/config.py api_keys)."""
    env = str((((getattr(cfg, "data", None) or {}).get("providers", {}) or {}).get("gemini", {}) or {}).get("api_key_env") or "GEMINI_API_KEY")
    more = sorted((int(m.group(1)), v) for k, v in os.environ.items() if (m := re.fullmatch(re.escape(env) + r"_(\d+)", k)))
    return list(dict.fromkeys(k for k in (os.environ.get(env, "").strip(), *(v.strip() for _n, v in more)) if k))


def _key(cfg: Any) -> str:
    """The key that is asked: the first one with money. A second key pasted in Settings was never used by the live voice, which
    went on asking the first one, whose balance was empty. One that had none is asked again only when no other is left."""
    have, now = keys(cfg), time.monotonic()
    with _lock:
        until = {k: _broke[k][1] for k in have if k in _broke}
    return next((k for k in have if k not in until), None) or next((k for k in have if until[k] <= now), None) or (have[0] if have else "")


def refresh(cfg: Any) -> None:
    """Look in the background when the last look is old."""
    global _next_look
    key = _key(cfg)
    with _lock:
        if not key or time.monotonic() < _next_look:
            return
        _next_look = time.monotonic() + RETRY  # one at a time
    threading.Thread(target=look, args=(key,), daemon=True, name="alice-live-models").start()


def wanted(cfg: Any) -> str:
    """[live] one_model_name: a model the user fixed, "" = the newest."""
    name = str(((getattr(cfg, "data", None) or {}).get("live", {}) or {}).get("one_model_name", "auto") or "").strip()
    return "" if name.lower() in ("", "auto") else name


def models(cfg: Any) -> list[str]:
    """In the order they are tried. When all of them rest, all are tried again."""
    with _lock:
        order = list(_found or KNOWN)
        now = time.monotonic()
        tired = {m for m, until in _rests.items() if until > now}
    fixed = wanted(cfg)
    if fixed:
        order = [fixed] + [m for m in order if m != fixed]
    return [m for m in order if m not in tired] or order


def money(why: str) -> str:
    """Does this refusal say that the key has no money left? "credits" (the balance), "cap" (the user's own limit) or ""."""
    return "cap" if _CAP.search(why) else "credits" if _EMPTY.search(why) else ""


def broke(cfg: Any, why: str, key: str = "") -> bool:
    """No model of this key (the one that was asked) answers for a while. True: the user should hear of it, which is every six
    hours at most, and not while another key goes on."""
    key, now = key or _key(cfg), time.monotonic()
    with _lock:
        _broke[key] = (why, now + UNPAID)
    if not unpaid(cfg):
        return False
    with _lock:
        new = now - _told.get((key, why), -1e9) > 6 * 3600
        if new:
            _told[key, why] = now
    return new


def paid(cfg: Any, key: str = "") -> None:
    """A session opened: whatever was wrong with this key's money is over."""
    key = key or _key(cfg)  # it takes the lock itself
    with _lock:
        _broke.pop(key, None)


def unpaid(cfg: Any, now: bool = True) -> str:
    """Why nothing is asked now: no key has money. `now` False: also when it may be tried again, and wasn't yet."""
    key = _key(cfg)  # it takes the lock itself
    with _lock:
        why, until = _broke.get(key, ("", 0.0))
    return why if not now or until > time.monotonic() else ""


def fresh(cfg: Any) -> bool:
    """Is there one that doesn't rest?"""
    if unpaid(cfg):
        return False
    order = models(cfg)
    with _lock:
        return bool(order) and _rests.get(order[0], 0.0) <= time.monotonic()


def how_long(why: str) -> float:
    """How long a model rests after this refusal: a limit a minute is over in a minute, one a day at midnight in
    California, as Google counts it."""
    low = why.lower()
    if "perminute" in low.replace(" ", "").replace("_", ""):
        return 60.0
    if "perday" in low.replace(" ", "").replace("_", ""):
        from datetime import datetime, timedelta, timezone

        try:
            from zoneinfo import ZoneInfo

            now = datetime.now(ZoneInfo("America/Los_Angeles"))
        except Exception:  # noqa: BLE001 - Windows without tzdata: winter time there, an hour off in summer
            now = datetime.now(timezone(timedelta(hours=-8)))
        midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(60.0, (midnight - now).total_seconds() + 60)
    return REST


def title(model: str) -> str:
    """"gemini-live-1" -> "Gemini Live 1"."""
    return " ".join(p.capitalize() for p in model.split("-"))


def rest(model: str, seconds: float = REST) -> None:
    with _lock:
        _rests[model] = time.monotonic() + seconds


_PASSING = re.compile(r"\b(1011|1012|1013|1014|500|502|503|504)\b|timed out|timeout|internal error|unavailable|overloaded", re.I)


def passing(why: str) -> bool:
    """A hiccup of the service that says nothing about the model: over in a moment."""
    return bool(_PASSING.search(why))


def counts_sessions(model: str) -> bool:
    """Google counts the sessions of this one on a free key (20 a day), so none is opened ahead for nothing."""
    return bool(_NEW.fullmatch(model))


def _reset() -> None:
    """For tests."""
    global _next_look
    with _lock:
        _found.clear()
        _rests.clear()
        _broke.clear()
        _told.clear()
        _next_look = 0.0
