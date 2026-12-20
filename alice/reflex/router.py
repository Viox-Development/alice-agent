"""Tiered action routing (API/CLI -> DOM -> UIA -> S1 -> S2 vision) and the S1 decision cache (issue #1359).

Pixel vision is the slowest and most brittle way to act; structured routes are faster and exact. `ActionRouter`
orders them by cost:

1. ``api``  a native route exists: the instant-command fast path (#1357) or a connected service/CLI tool;
2. ``dom``  browser DOM / CDP candidates (`BrowserObserver`);
3. ``uia``  OS accessibility candidates (UI Automation, AX, AT-SPI);
4. ``s1``   System One (Jev) picks among those structured candidates, without a screenshot;
5. ``s2``   vision (screenshot to the decision engine, visual click / zoom, ComputerAgent): only when there are no
            structured candidates for the goal, when the last decision's confidence was below the threshold, or after
            one failed S1 attempt.

Tiers 2-4 are one decision in the screen agent (the candidates come from the DOM or the UIA tree, S1 decides), so the
router's practical output per step is: is vision needed (`TierDecision.vision`)? When the task is solvable from DOM
or UIA, no screenshot is sent and no visual click is offered, so S2 vision calls stay at zero.

`DecisionCache` keeps S1 decisions for a short time, keyed by the screen signature, the goal, the recent history and
the execution mode. A re-run of the same goal on the same screen (a consult round, the tool called again) reuses the
decision instead of asking again; any screen change gives a new signature (a new key), and a decision whose action
did not verify is dropped at once.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

TIERS = ("api", "dom", "uia", "s1", "s2")
STRUCTURED_SOURCES = ("ax", "ax+ocr", "dom")
CONFIDENCE_MIN = 0.4  # below this the S1 decision is not trusted: the next step looks at the screen (S2)
MATCH_MIN = 3  # pre-rank score of the best structured candidate (one goal word on it) for S1 to go without vision
CACHE_TTL = 20.0  # seconds
CACHE_MAX = 256
_WORD = re.compile(r"[\wçğıöşüÇĞİÖŞÜ]{3,}", re.U)


def _words(s: str) -> set[str]:
    return {w.lower().replace("ı", "i").replace("İ", "i") for w in _WORD.findall(s or "")}


def prerank(items: list[Any], goal: str) -> list[tuple[int, Any]]:
    """Structured candidates scored against the goal (word overlap x3, +1 for an editable field when the goal types,
    +1 for an accessibility/DOM source): a cheap pre-ranking before any model call. Best first."""
    gw = _words(goal)
    typing = bool(re.search(r"\b(type|write|enter|fill|search|yaz|gir|doldur|ara)\b", goal or "", re.I))
    out = []
    for order, it in enumerate(items):
        if getattr(it, "source", "") not in STRUCTURED_SOURCES:
            continue
        score = 3 * len(gw & _words(f"{getattr(it, 'label', '')} {getattr(it, 'value', '')}"))
        if typing and getattr(it, "editable", False):
            score += 1
        out.append((score, order, it))
    out.sort(key=lambda t: (-t[0], t[1]))
    return [(s, it) for s, _o, it in out]


@dataclass(frozen=True)
class TierDecision:
    tier: str
    reason: str
    ms: float = 0.0

    @property
    def vision(self) -> bool:
        return self.tier == "s2"


class ActionRouter:
    """Chooses the cheapest tier that can do the step."""

    def __init__(self, confidence_min: float = CONFIDENCE_MIN, failures_to_escalate: int = 1):
        self.confidence_min = confidence_min
        self.failures_to_escalate = failures_to_escalate

    def route(self, goal: str, *, target: str = "desktop", items: list[Any] | None = None, native: bool = False,
              last_confidence: float | None = None, missing: float | None = None, s1_failures: int = 0,
              vision_available: bool = True, game: bool = False) -> TierDecision:
        t0 = time.perf_counter()

        def done(tier: str, why: str) -> TierDecision:
            return TierDecision(tier, why, round((time.perf_counter() - t0) * 1000, 3))

        if native:
            return done("api", "a native route (instant command / connected tool) does it without the screen")
        if game and vision_available:
            return done("s2", "a game session: the board is not in the accessibility tree")
        ranked = prerank(items or [], goal)
        structured = [it for _s, it in ranked]
        source = "dom" if target == "browser" else "uia"
        if not vision_available:
            return done("s1" if structured else source, "no screenshot can be used: structured candidates only")
        if not structured:
            return done("s2", f"no {source.upper()} candidates on screen: vision is needed")
        if s1_failures >= self.failures_to_escalate:
            return done("s2", f"{s1_failures} failed S1 attempt(s): escalating to vision")
        if last_confidence is not None and last_confidence < self.confidence_min:
            return done("s2", f"S1 confidence {last_confidence:.2f} < {self.confidence_min}: escalating to vision")
        if missing is not None and missing >= 0.7:
            return done("s2", f"S1 says the target is not in the {source.upper()} list ({missing:.2f})")
        best = ranked[0][0] if ranked else 0
        if best < MATCH_MIN:
            # Candidates exist but none names what the goal talks about: an icon, a board, a picture; S1 alone would
            # be guessing, so it gets the screenshot too.
            return done("s2", f"no {source.upper()} candidate matches the goal: vision is needed")
        return done("s1", f"{len(structured)} {source.upper()} candidates (best match score {best}): "
                          "S1 decides without a screenshot")


# ------------------------------------------------------------------ the S1 decision cache
class DecisionCache:
    """Short-lived S1 decisions, process wide (the reflex tool builds a new agent for each call)."""

    def __init__(self, ttl: float = CACHE_TTL, max_entries: int = CACHE_MAX):
        self.ttl = ttl
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(signature: str, state: dict[str, Any], questions: dict[str, Any], mode: str = "drive",
            engine: str = "") -> str:
        """Screen signature + the decision's inputs (goal, recent actions, notes, the options offered) + mode + the
        decision engine (a decision made by another model is not reused)."""
        q = {k: sorted(getattr(v, "criteria", {}) or {}) for k, v in questions.items()}
        raw = json.dumps([signature, mode, engine, state, q], sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def get(self, key: str, now: float | None = None) -> Any:
        now = time.monotonic() if now is None else now
        with self._lock:
            hit = self._data.get(key)
            if hit is None or now - hit[0] > self.ttl:
                if hit is not None:
                    del self._data[key]
                self.misses += 1
                return None
            self.hits += 1
            return hit[1]

    def put(self, key: str, decision: Any, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._data[key] = (now, decision)
            if len(self._data) > self.max_entries:
                for k, _v in sorted(self._data.items(), key=lambda kv: kv[1][0])[: len(self._data) - self.max_entries]:
                    del self._data[k]

    def invalidate(self, key: str | None = None) -> None:
        """Drop one decision (its action did not verify), or all of them (a mode change)."""
        with self._lock:
            if key is None:
                self._data.clear()
            else:
                self._data.pop(key, None)

    def __len__(self) -> int:
        return len(self._data)


decision_cache = DecisionCache()
