"""Directions said while a game is in front: "sağa", "aşağı kaydır", "sola, sonra yukarı", "swipe left" (#1674).

In 2048 "aşağı kaydır" is a move, not a turn of the mouse wheel: the page would scroll away under the board. So while a
window that is played with the arrow keys is in front, a sentence that is nothing but directions becomes those keys, with
no model call in between. Everywhere else the same words mean what they always did (alice/reflex/instant.py).

A window is played with the arrows when its title names such a game, or when ALICE has just played it so: arrow keys sent
both along and across (`played`), which scrolling a list or moving a text cursor hardly ever does.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Iterable

from alice.reflex.target import norm

ARROWS = ("up", "down", "left", "right")
MOVES = 12  # in one sentence; more than that is not a list of moves
GAP = 0.06  # s between two moves of one sentence: a board that slides still takes the second one
PLAYED_FOR = 600.0  # s: how long a window counts as a game after its last arrow key

_WAY = {"asagi": "down", "asagiya": "down", "yukari": "up", "yukariya": "up", "sola": "left", "sol": "left",
        "saga": "right", "sag": "right", "down": "down", "up": "up", "left": "left", "right": "right"}
_VERB = {"kaydir", "git", "cek", "bas", "oyna", "gec", "cik", "in", "don", "at", "yap", "it", "gotur"}
_LEAD = {"swipe", "go", "move", "slide", "press", "push", "turn", "scroll", "play"}
_FILL = {"dogru", "bir", "bi", "kere", "kez", "defa", "daha", "tekrar", "yine", "sonra", "simdi", "ve", "tamam", "tusuna",
         "ok", "okay", "then", "and", "again", "now", "once", "more", "time", "times", "the", "arrow", "key", "please",
         "lutfen", "alice", "hadi", "haydi", "hemen", "can", "could", "you"}
_GOES_ON = {"ve", "sonra", "then", "and", "bir", "bi", "the"}  # more is coming: "sola ve"
_COUNT = {"iki": 2, "uc": 3, "dort": 4, "bes": 5, "two": 2, "twice": 2, "three": 3, "four": 4, "five": 5,
          "2": 2, "3": 3, "4": 4, "5": 5}

_GAME = re.compile(r"(?<!\d)2048(?!\d)|\b(1024|tetris|tetrio|snake|yilan oyunu|pac ?man|threes|sokoban|frogger|crossy road|"
                   r"dr\.? ?mario)\b")
# The game is only talked about there: a video, a search, an article, its source code.
_ABOUT = re.compile(r"\b(youtube|twitch|kick|vimeo|wikipedia|vikipedi|google search|google'?da ara|reddit|github|gitlab|"
                    r"stack overflow|bing|duckduckgo|discord|whatsapp|telegram|gmail|outlook|steam|nasil|how to|"
                    r"visual studio|pycharm|intellij|notepad|not defteri|word|excel|vim)\b|\.\w{1,5}\b(?! ?(com|io|net|org))")
_SITE = re.compile(r"\b[\w-]+\.(com|io|net|org|app|gg|co|me)\b")

_lock = threading.Lock()
_ways: dict[str, tuple[float, frozenset[str]]] = {}  # window title -> (last arrow key, the arrows sent there)


def directions(text: str) -> list[str]:
    """The moves of a sentence that is nothing but directions, in order; [] for anything else."""
    # "kaydırır mısın" is one word for the verb table, as speech recognition often writes it
    words = re.sub(r" (m[iu]s[iu]n([iu]z)?)\b", r"\1", re.sub(r"[^\w']+", " ", norm(text or ""))).split()
    if not words or len(words) > 4 * MOVES or words[-1] in _GOES_ON:
        return []
    if "right" in words and set(words) <= {"right", "now", "ok", "okay", "alice", "then"} and len(words) > 1:
        return []  # "right now", "ok, right": talk, not a move
    if {"turn", "it"} <= set(words) or words == ["asagi", "yukari"]:
        return []  # "turn it up" is the volume, "aşağı yukarı" is "more or less"
    out: list[str] = []
    times = 1
    for word in words:
        if way := _WAY.get(word):
            out += [way] * times
            times = 1
        elif n := _COUNT.get(word):
            times = n
        elif word not in _FILL and word not in _LEAD and _imperative(word) not in _VERB:
            return []
    out += out[-1:] * (times - 1)  # "sola iki kere"
    return out if len(out) <= MOVES else []


def _imperative(word: str) -> str:
    from alice.reflex.instant import _FORMS

    return _FORMS.get(word, word)


def played(title: str, keys: Iterable[str]) -> None:
    """ALICE sent these keys to the window with this title. Only the arrows count."""
    ways = frozenset(k for k in keys if k in ARROWS)
    title = _key(title)
    if not ways or not title:
        return
    now = time.monotonic()
    with _lock:
        at, before = _ways.get(title, (0.0, frozenset()))
        _ways[title] = (now, ways | before if now - at <= PLAYED_FOR else ways)
        for old in [t for t, (at, _w) in _ways.items() if now - at > PLAYED_FOR]:
            del _ways[old]


def forget() -> None:
    with _lock:
        _ways.clear()


def arrow_game(window: Any) -> bool:
    """Is this window (safety.privacy.WindowInfo) played with the arrow keys?"""
    title = _key(getattr(window, "title", "") or "")
    if not title:
        return False
    with _lock:
        at, ways = _ways.get(title, (0.0, frozenset()))
    if ways and time.monotonic() - at <= PLAYED_FOR and ways & {"left", "right"} and ways & {"up", "down"}:
        return True
    return bool(_GAME.search(title)) and not _ABOUT.search(_SITE.sub(" ", title))


def _key(title: str) -> str:
    """The title without the browser's own name and without a score that changes with every move."""
    from alice.reflex.instant import _BROWSER

    plain = _BROWSER.sub("", norm(title).strip())
    return " ".join(re.sub(r"\b(?!(2048|1024)\b)\d[\d.,]*\b", " ", plain).split()).strip(" -–—|:")


def moves(text: str) -> list[str]:
    """The arrow keys this sentence means here and now; [] when it is not a list of directions or no game is in front."""
    ways = directions(text)
    if not ways:
        return []
    from alice.reflex import instant

    window = instant.front_window()
    if not arrow_game(window):
        return []
    title = _key(window.title or "")
    with _lock:
        if title in _ways:  # still being played: it goes on counting as a game
            _ways[title] = (time.monotonic(), _ways[title][1])
    return ways
