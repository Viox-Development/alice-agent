"""Spoken checklists.

Lists are markdown: the heading is the list's name, each "- " line is a step. First ~/.alice/checklists/
(your own lists) is searched, then the bundled ones (F-16C, simplified; checklists/en/ when the speech language is
English). An aircraft in AIRCRAFT_FOLDERS has lists of its own in a subfolder, in both places: they are used when DCS
reports that aircraft. Any other aircraft, or none, gets the F-16C's.
"Alice, iniş kontrol listesi" (landing checklist) -> the first step is read; "tamam" / "devam" -> the next step.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from alice.config import alice_home
from alice.i18n import speech_language, spoken

BUILTIN = Path(__file__).with_name("checklists")
AIRCRAFT_FOLDERS = {"FA-18C_hornet": "fa18c"}  # the name DCS reports -> the subfolder with that aircraft's lists


def _norm(s: str) -> str:
    s = s.lower().replace("ı", "i")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


@dataclass
class Checklist:
    key: str
    title: str
    steps: list[str]
    borrowed: bool = False  # a bundled F-16C list, while an aircraft with lists of its own is flown


def current_aircraft() -> str:
    """The aircraft DCS reports right now; "" without live data (game closed, mission over, restricted server)."""
    from alice.sims import hub

    dcs = hub.ACTIVE.companions.get("dcs") if hub.ACTIVE is not None else None
    return dcs.aircraft if dcs is not None else ""


def load_all(aircraft: str | None = None) -> dict[str, Checklist]:
    """The lists for this aircraft (None: the one being flown)."""
    out: dict[str, Checklist] = {}
    builtin = BUILTIN / "en" if speech_language() == "en" and (BUILTIN / "en").is_dir() else BUILTIN
    own = AIRCRAFT_FOLDERS.get(current_aircraft() if aircraft is None else aircraft)
    folders = []
    for root in (builtin, alice_home() / "checklists"):  # the user's own lists overwrite the built-in ones
        folders += [root, root / own] if own else [root]
    for folder in folders:
        if not folder.is_dir():
            continue
        for p in sorted(folder.glob("*.md")):
            text = p.read_text(encoding="utf-8")
            text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
            title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("#")), p.stem)
            steps = [ln[2:].strip() for ln in text.splitlines() if ln.startswith(("- ", "* "))]
            if steps:
                out[p.stem] = Checklist(p.stem, title, steps, borrowed=own is not None and folder == builtin)
    return out


def find(name: str, lists: dict[str, Checklist] | None = None) -> Checklist | None:
    lists = lists if lists is not None else load_all()
    q = _norm(name).replace("kontrol listesi", "").replace("checklist", "").strip()
    best, score = None, 0
    for cl in lists.values():
        words = set(_norm(cl.title).split()) | set(_norm(cl.key).replace("-", " ").split())
        qs = set(q.split())
        s = len(words & qs) * 2 - len(words - qs) * 0.1
        if _norm(cl.key) == q or _norm(cl.title) == q:
            s += 10
        if s > score:
            best, score = cl, s
    return best


class Runner:
    """Keeps track of where we are in a list."""

    def __init__(self, cl: Checklist):
        self.cl = cl
        self.i = 0

    def current(self) -> str:
        if self.i >= len(self.cl.steps):
            return spoken("{title} checklist complete.", title=self.cl.title)
        return spoken("Step {n}/{total}: {step}", n=self.i + 1, total=len(self.cl.steps), step=self.cl.steps[self.i])

    def next(self) -> str:
        self.i = min(self.i + 1, len(self.cl.steps))
        return self.current()

    def prev(self) -> str:
        self.i = max(self.i - 1, 0)
        return self.current()

    @property
    def done(self) -> bool:
        return self.i >= len(self.cl.steps)
