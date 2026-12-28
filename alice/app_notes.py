"""Notes for one app: "in Outlook sign mails with 'Best, K.'".

What the user wants everywhere is in the memory. A wish about one program would be read in every chat there, or not at all; these are
given to the model only when that program is in front of a step on the screen, once in a conversation. They never loosen a rule: what
has to be asked first is still asked. Kept in ~/.alice/app-notes.json, written with the `app` tool or by hand.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from alice.reflex.target import norm

APPS, NOTES, LENGTH = 20, 5, 200
STEPS = frozenset({"windows", "app", "reflex", "hands", "computer", "ui_act", "ui_elements", "look", "clipboard"})
TOLD = "app_notes_told"
_lock = threading.Lock()


def path() -> Path:
    from alice.config import alice_home

    return alice_home() / "app-notes.json"


def load() -> dict[str, list[str]]:
    try:
        raw = json.loads(path().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(app): [" ".join(str(n).split())[:LENGTH] for n in notes if str(n).strip()][:NOTES]
            for app, notes in list(raw.items())[:APPS] if isinstance(notes, list)}


def _save(rows: dict[str, list[str]]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    part = p.with_suffix(".part")
    part.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, p)


def add(app: str, note: str) -> str:
    app, note = " ".join(app.split())[:60], " ".join(note.split())
    if len(norm(app).strip()) < 2 or not note:
        raise ValueError("a note needs the app's name and what to do there")
    if len(note) > LENGTH:
        raise ValueError(f"a note has at most {LENGTH} characters")
    with _lock:
        rows = load()
        key = next((k for k in rows if norm(k) == norm(app)), app)
        notes = [n for n in rows.get(key, []) if norm(n) != norm(note)]
        if len(notes) >= NOTES:
            raise ValueError(f"{key} has {NOTES} notes already; remove one first: " + " | ".join(notes))
        if key not in rows and len(rows) >= APPS:
            raise ValueError(f"notes are kept for at most {APPS} apps")
        rows[key] = [*notes, note]
        _save(rows)
    return key


def remove(app: str, note: str = "") -> int:
    """Take one note away, or with no note all of that app's. How many went."""
    with _lock:
        rows = load()
        key = next((k for k in rows if norm(k) == norm(app)), "")
        if not key:
            return 0
        keep = [n for n in rows[key] if note and norm(note) not in norm(n)]
        gone = len(rows[key]) - len(keep)
        if keep:
            rows[key] = keep
        else:
            del rows[key]
        if gone:
            _save(rows)
    return gone


def of(title: str, process: str) -> dict[str, list[str]]:
    """The notes for this window: the app's name in its program or at the end of its title, where a program puts its own. A mail with
    the word Outlook in its subject is not Outlook."""
    from alice.reflex.observers import app_name

    rows = load()
    if not rows:
        return {}
    own = [_plain(app_name(title)), _plain(process.removesuffix(".exe"))]
    # A site puts its name last, right before the browser's: "Inbox (3) - Gmail - Google Chrome". There it has to be all of that part
    site = _plain(re.sub(r"^\(\d+\) ", "", (re.split(r" [-–—|•·] ", title)[:-1] or [""])[-1])) if _browser(title, process) else ""
    return {app: notes for app, notes in rows.items() if (name := _plain(app)) and (name == site or any(f" {name} " in f" {n} " for n in own))}


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", norm(text)).split())


def _browser(title: str, process: str) -> bool:
    from types import SimpleNamespace

    from alice.reflex.instant import _is_browser

    return _is_browser(SimpleNamespace(title=title, process=process))


def line(ctx: Any, window: Any = None) -> str:
    """What the model is told now about the window in front; "" when there is nothing, or it has been told in this conversation."""
    state = getattr(ctx, "state", None)
    if not isinstance(state, dict) or not path().is_file():
        return ""
    if window is None:
        from alice.reflex.instant import front_window

        window = front_window()
    if window is None:
        return ""
    told = state.setdefault(TOLD, set())
    new = {app: notes for app, notes in of(window.title or "", getattr(window, "process", "") or "").items() if (app, *notes) not in told}
    told.update((app, *notes) for app, notes in new.items())
    return "\n".join(f"[The user's own notes for {app}, the app in front: {' | '.join(notes)}. They hold only there, and what has to be "
                     "asked first is still asked.]" for app, notes in new.items())
