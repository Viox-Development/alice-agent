"""Which Gemini Live model the one-model mode talks to (#1590): the newest that hears, sees and calls tools.

Google's own list for the user's key says what there is, asked at most twice a day in the background, so a newer Live
model is used without an update of ALICE. Its name must be a plain Live model's: previews, translators, transcribers and
the models that think longer before they speak are left out, and so are those with another protocol (Gemini Live Duplex:
the list doesn't give it `bidiGenerateContent`). One that refuses, or whose free daily sessions are used up, rests for an
hour, and the next newest takes over.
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
_NEW = re.compile(r"gemini-live-(\d+(?:\.\d+)?)")  # the newer way of naming them
_OLD = re.compile(r"gemini-(\d+(?:\.\d+)?)-live")

_lock = threading.Lock()
_found: list[str] = []
_next_look = 0.0
_rests: dict[str, float] = {}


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


def refresh(cfg: Any) -> None:
    """Look in the background when the last look is old."""
    global _next_look
    env = (((getattr(cfg, "data", None) or {}).get("providers", {}) or {}).get("gemini", {}) or {}).get("api_key_env")
    key = os.environ.get(str(env or "GEMINI_API_KEY"), "")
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


def rest(model: str, seconds: float = REST) -> None:
    with _lock:
        _rests[model] = time.monotonic() + seconds


def counts_sessions(model: str) -> bool:
    """Google counts the sessions of this one on a free key (20 a day), so none is opened ahead for nothing."""
    return bool(_NEW.fullmatch(model))


def _reset() -> None:
    """For tests."""
    global _next_look
    with _lock:
        _found.clear()
        _rests.clear()
        _next_look = 0.0
