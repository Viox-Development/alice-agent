"""The HUD's drawing-independent state: validate incoming commands, keep items, remove expired ones.

The window (window.py) only reads this, so the protocol and lifetime rules can be tested without tkinter.
"""

from __future__ import annotations

import json
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from alice.i18n import _

KINDS = ("arrow", "edge", "label", "card", "box", "progress", "cursor", "circle", "guide_arrow", "frame", "say", "line",
         "highlight", "pen", "note", "badge")
# What ALICE draws on the screen to show something. They have a limit of their own, so three circles and an arrow never
# push a notification out, nor the other way round.
DRAWN = ("box", "circle", "guide_arrow", "line", "highlight", "pen", "note", "badge")
MIN_SHAPE = 2.0  # px: a box or circle narrower or lower than this is degenerate and is not drawn (#1367)
MIN_ARROW = 8.0  # px: a pointing arrow shorter than this points nowhere
CONTROL = ("clear", "toggle", "mode", "context", "history", "move")
# Density: auto is "game" in a game and "all" on the desktop. game: only threats, warnings and game-related;
# quiet: only critical. A user setting like in game HUDs (reduce, not remove).
MODES = ("auto", "all", "game", "quiet")
MODE_NAMES = {"auto": "automatic", "all": "all", "game": "game", "quiet": "quiet"}  # shown via _()
GAME_KEEP = ("kill", "voice", "say", "computer", "__mode__")  # still shown in game mode even at info level (id prefixes)
HISTORY_MAX, HISTORY_SHOW = 8, 3
MAX_ITEMS = 6          # at most this many items at once: the HUD informs, it does not cover the screen
MAX_DRAWN = 24         # drawings at once
MAX_POINTS = 64        # of a freehand line
MAX_BYTES = 8192
TTL_DEFAULT, TTL_MIN, TTL_MAX = 3.0, 0.2, 60.0
SEVERITIES = ("info", "warn", "critical")
SAY_STATES = ("say", "heard")  # beside ALICE's pointer: her words, or that she heard you and is thinking
READ_SPEED, READ_LEAST = 22.0, 2.2  # characters a second somebody reads while looking at something else; s for one word
FRAME_TINTS = ("blue", "aqua", "yellow", "violet", "orange", "green")  # ALICE Live's mode and state tints


@dataclass
class Item:
    kind: str
    data: dict[str, Any]
    born: float
    until: float
    id: str = ""
    seq: int = field(default=0, compare=False)


def read_seconds(text: str) -> float:
    """How long these words stay so that they can be read."""
    return max(READ_LEAST, 1.0 + len(text) / READ_SPEED)


def parse(raw: bytes) -> dict[str, Any] | None:
    """One datagram from the network -> command. Broken, oversized, or unknown kind gives None (silently ignored)."""
    if not raw or len(raw) > MAX_BYTES:
        return None
    try:
        msg = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(msg, dict) or msg.get("kind") not in KINDS + CONTROL:
        return None
    return msg


def clock_of(value: Any) -> int | None:
    """Clock direction 1-12 (0 and 12 are the same spot). None if not understood."""
    try:
        c = round(float(value))
    except (TypeError, ValueError):
        return None
    if not 0 <= c <= 12:
        return None
    return c or 12


def _num(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def points_of(value: Any) -> list[tuple[float, float]]:
    """[[x, y], ...] as numbers; empty when any of it is not one."""
    if not isinstance(value, list) or not 2 <= len(value) <= MAX_POINTS:
        return []
    out = []
    for p in value:
        x, y = (_num(p[0]), _num(p[1])) if isinstance(p, (list, tuple)) and len(p) == 2 else (None, None)
        if x is None or y is None:
            return []
        out.append((x, y))
    return out


def _valid(msg: dict[str, Any]) -> bool:
    kind = msg["kind"]
    if kind == "say":
        return msg.get("state") == "heard" or bool(str(msg.get("text") or "").strip())
    if kind == "pen":
        pts = points_of(msg.get("points"))
        return bool(pts) and max(abs(x - pts[0][0]) + abs(y - pts[0][1]) for x, y in pts) >= MIN_SHAPE
    if kind in ("note", "badge"):
        near = msg.get("beside")
        if near is not None and not (isinstance(near, list) and len(near) == 4 and all(_num(v) is not None for v in near)):
            return False
        return all(_num(msg.get(k)) is not None for k in ("x", "y")) and bool(str(msg.get("text") or "").strip())
    if kind == "edge":
        return clock_of(msg.get("clock")) is not None
    if kind == "arrow":  # unknown-direction threat (directionless lock/missile warning) shown too: arrowless, pulsing
        if msg.get("clock") in (None, ""):
            return bool(str(msg.get("text") or ""))  # directionless: at least its text must say what it is
        return clock_of(msg.get("clock")) is not None
    if kind == "cursor":
        return all(_num(msg.get(k)) is not None for k in ("x", "y"))
    if kind in ("box", "circle", "highlight"):
        vals = [_num(msg.get(k)) for k in ("x", "y", "w", "h")]
        return all(v is not None for v in vals) and vals[2] >= MIN_SHAPE and vals[3] >= MIN_SHAPE  # type: ignore[operator]
    if kind in ("guide_arrow", "line"):
        pts = [_num(msg.get(k)) for k in ("x1", "y1", "x2", "y2")]
        if any(v is None for v in pts):
            return False
        x1, y1, x2, y2 = pts  # type: ignore[misc]
        return ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5 >= MIN_ARROW
    if kind == "progress":
        return _num(msg.get("value")) is not None
    if kind == "frame":  # ALICE Live (#1538): the light round the screen's edge while ALICE works on it
        return str(msg.get("tint") or "") in FRAME_TINTS
    return bool(str(msg.get("text") or msg.get("title") or ""))  # label, card: empty text is not drawn


def shifted(data: dict[str, Any], dx: float, dy: float) -> dict[str, Any]:
    """An item's data with every place in it moved."""
    out = dict(data)
    for names, by in ((("x", "x1", "x2"), dx), (("y", "y1", "y2"), dy)):
        for name in names:
            if _num(out.get(name)) is not None:
                out[name] = float(out[name]) + by
    if "beside" in out:
        l, t, r, b = out["beside"]
        out["beside"] = [l + dx, t + dy, r + dx, b + dy]
    if "points" in out:
        out["points"] = [(x + dx, y + dy) for x, y in points_of(out["points"])]
    return out


def scaled(data: dict[str, Any], by: float) -> dict[str, Any]:
    """An item's data in a unit `by` times as fine: places and sizes, not its colours or its text."""
    out = dict(data)
    for name in ("x", "y", "w", "h", "x1", "x2", "y1", "y2"):
        if _num(out.get(name)) is not None:
            out[name] = float(out[name]) * by
    if "beside" in out:
        out["beside"] = [v * by for v in out["beside"]]
    if "points" in out:
        out["points"] = [(x * by, y * by) for x, y in points_of(out["points"])]
    return out


class HudModel:
    def __init__(self, max_items: int = MAX_ITEMS, mode: str = "auto"):
        self.max_items = max_items
        self.items: list[Item] = []
        self.hidden = False
        self.mode = mode if mode in MODES else "auto"
        self.in_game = False  # the core reports this (flight/game mode)
        self.history: deque[tuple[str, str, str]] = deque(maxlen=HISTORY_MAX)  # (time, title, text)
        self.version = 0  # increases on every change: the window only redraws when it changes
        self._seq = 0

    def apply(self, msg: dict[str, Any], now: float) -> bool:
        """Apply the command. True if something changed."""
        kind = msg.get("kind")
        if kind == "toggle":
            self.hidden = not self.hidden
            self.version += 1
            return True
        if kind == "mode":
            value = str(msg.get("value") or "")
            self.mode = value if value in MODES else MODES[(MODES.index(self.mode) + 1) % len(MODES)]
            self.version += 1
            self._put("label", {"text": f"HUD · {_(MODE_NAMES[self.mode])}", "icon": "sparkle"}, now, 2.0, "__mode__")
            return True
        if kind == "context":
            game = bool(msg.get("game"))
            changed = game != self.in_game
            self.in_game = game
            self.version += changed
            return changed
        if kind == "history":
            return self._show_history(now)
        if kind == "move":
            return self._move(msg)
        if kind == "clear":
            key = str(msg.get("id") or "")
            prefix = str(msg.get("prefix") or "")
            if prefix:  # a whole group, e.g. every Guide annotation ("guide:")
                keep = [i for i in self.items if not i.id.startswith(prefix)]
            else:
                keep = [i for i in self.items if key and i.id != key]
            changed = len(keep) != len(self.items)
            self.items = keep
            self.version += changed
            return changed
        if kind not in KINDS or not _valid(msg):
            return False
        ttl = _num(msg.get("ttl"))
        ttl = TTL_DEFAULT if ttl is None else min(TTL_MAX, max(TTL_MIN, ttl))
        key = str(msg.get("id") or "")
        data = {k: v for k, v in msg.items() if k not in ("kind", "ttl", "id")}
        if data.get("severity") not in SEVERITIES:
            data["severity"] = "info"
        if kind == "card" and not key.startswith(("__", "kill")):
            self.history.append((time.strftime("%H:%M"), str(data.get("title") or "ALICE"),
                                 " ".join(str(data.get("text") or "").split())))
        self._put(kind, data, now, ttl, key)
        return True

    def _put(self, kind: str, data: dict[str, Any], now: float, ttl: float, key: str) -> None:
        data.setdefault("severity", "info")
        if key:  # the same id is replaced by the new one: a repeated threat does not pile up on screen
            self.items = [i for i in self.items if i.id != key]
        self._seq += 1
        self.items.append(Item(kind, data, now, now + ttl, key, self._seq))
        for drawn, most in ((True, MAX_DRAWN), (False, self.max_items)):
            group = [i for i in self.items if (i.kind in DRAWN) is drawn]
            while len(group) > most:  # drop the oldest non-critical item first
                calm = [i for i in group if i.data["severity"] != "critical"]
                gone = min(calm or group, key=lambda i: i.seq)
                self.items.remove(gone)
                group.remove(gone)
        self.version += 1

    def _move(self, msg: dict[str, Any]) -> bool:
        """What a drawing points at moved (the page was scrolled, the window dragged): the drawing goes along. It is still
        the same drawing: it keeps its time and does not appear anew."""
        key, dx, dy = str(msg.get("id") or ""), _num(msg.get("dx")), _num(msg.get("dy"))
        it = next((i for i in self.items if key and i.id == key), None)
        if it is None or dx is None or dy is None or not (dx or dy):
            return False
        it.data = shifted(it.data, dx, dy)
        self.version += 1
        return True

    def _show_history(self, now: float) -> bool:
        """Recently missed notifications on one card (Ada is not clicked: it is opened with a shortcut)."""
        last = list(self.history)[-HISTORY_SHOW:][::-1]
        body = " · ".join(f"{t} {title}: {text[:60]}" if text else f"{t} {title}" for t, title, text in last)
        self._put("card", {"title": _("Recent notifications"), "text": body or _("No notifications yet."), "icon": "clock"},
                  now, 10.0, "__history__")
        return True

    def effective_mode(self) -> str:
        if self.mode == "auto":
            return "game" if self.in_game else "all"
        return self.mode

    def allows(self, it: Item) -> bool:
        mode = self.effective_mode()
        if mode == "all" or it.id.startswith("__mode__") or it.id == "__history__":  # asked for by the person
            return True
        sev = it.data.get("severity")
        if mode == "quiet":
            return sev == "critical"
        return it.kind in ("arrow", "edge") or sev in ("warn", "critical") or it.id.startswith(GAME_KEEP)

    def expire(self, now: float) -> bool:
        keep = [i for i in self.items if i.until > now]
        if len(keep) == len(self.items):
            return False
        self.items = keep
        self.version += 1
        return True

    def visible(self) -> list[Item]:
        return [] if self.hidden else [i for i in self.items if self.allows(i)]
