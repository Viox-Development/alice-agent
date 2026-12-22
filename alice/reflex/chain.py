"""Several certain steps in one go (#1596): "arama kutusuna tıkla, lofi yaz, Enter'a bas".

Each step used to cost a decision of its own, about a second. When the words say every step (a click, a text to type, a
key) and every thing they name is on the screen now, the code does them one after the other and no model is asked
(`ScreenAgent._run_chain`). Before each step the screen is read again: if the window changed, or the next thing moved or
is gone, the rest is dropped and goes the usual way, one step at a time.

As strict as alice/reflex/instant.py: one clause it doesn't understand, and the whole request is the planner's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from alice.reflex.perceive import Item, Screen
from alice.reflex.target import Spec, norm, parse, resolve

MAX_ACTS = 8
MOVED = 0.02  # of the window: a thing whose edges moved more than this is not where it was

_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»|(?:(?<=\s)|^)'[^']{1,80}'(?=[\s,;.]|$)")
_SPLIT = re.compile(r"\s*[,;]\s*(?:(?:ve|sonra|ardından|and|then)\s+)*|"
                    r"\s+(?:ve\s+sonra|ve\s+ardından|ve|sonra|ardından|and\s+then|and|then)\s+", re.I)
_KEY = r"(?P<key>(?:(?:ctrl|alt|shift|win)\s?\+\s?)*(?:enter|escape|esc|tab|space|boşluk|backspace|delete|home|end|f\d{1,2}|[a-z0-9]))"
_KEY_TR = re.compile(rf"^{_KEY}(?:['’]?(?:a|e|ya|ye))?(?:\s+tuşuna)?\s+(?:bas|tuşla)$", re.I)
_KEY_EN = re.compile(rf"^(?:press|hit)\s+(?:the\s+)?{_KEY}(?:\s+key)?$", re.I)
_LONE = re.compile(r"^[a-z0-9]$", re.I)  # "a'ya bas" may be a button called A
_NAMES = {"esc": "escape", "boşluk": "space"}
_BAR = r"(?:kutu|kutucu[kğ]|alan|çubu[kğ])\w*"
_TYPE_TR = re.compile(rf"^(?:(?P<field>(?:\S+\s+){{0,4}}{_BAR})\s+)?(?P<text>.+?)\s+yaz$", re.I)
_TYPE_EN = re.compile(r"^(?:type|write|enter)\s+(?P<text>.+?)(?:\s+(?:in|into)\s+(?P<field>.+?\s(?:field|box|bar|input)))?$", re.I)
_NO_TEXT = re.compile(r"^(?:bir\s+)?(?:şunu|bunu|onu|şey|şeyler|bir şey|it|this|that|something|\S+['’]?(?:a|e|ya|ye|na|ne))$", re.I)
_SEARCH = re.compile(r"\b(ara|arama|search|find|bul)\b")


@dataclass(frozen=True)
class Act:
    kind: str  # click | type_text | press_key
    said: str  # the clause it was read from
    spec: Spec | None = None  # what to click, or the field to type into
    text: str = ""
    keys: str = ""


def _clauses(goal: str) -> list[str]:
    kept: list[str] = []

    def hide(m: re.Match[str]) -> str:
        kept.append(m.group(0))
        return f"\0{len(kept) - 1}\0"

    parts = _SPLIT.split(_QUOTED.sub(hide, " ".join(goal.split()).rstrip(".!… ")))
    return [re.sub(r"\0(\d+)\0", lambda m: kept[int(m.group(1))], p).strip() for p in parts if p and p.strip()]


def _bare(text: str) -> str:
    text = text.strip()
    return text[1:-1] if _QUOTED.fullmatch(text) else text


def _field(said: str) -> Spec | None:
    return parse(re.sub(r"çubu[kğ]\w*|\bbar\b", "kutusuna", said, flags=re.I) + " tıkla")


def _act(clause: str, before: Act | None) -> Act | None:
    m = _KEY_TR.match(clause) or _KEY_EN.match(clause)
    if m:
        combo = re.sub(r"\s", "", m.group("key").lower())
        return None if _LONE.match(combo) else Act("press_key", clause, keys=_NAMES.get(combo, combo))
    m = _TYPE_TR.match(clause) or _TYPE_EN.match(clause)
    if m:
        text, field = _bare(m.group("text")), m.group("field")
        if not text or (text == m.group("text").strip() and _NO_TEXT.match(text)):
            return None
        if field:
            spec = _field(field)
            return Act("type_text", clause, spec, text) if spec is not None else None
        # Without a field it goes where the step before it put the cursor.
        in_field = before is not None and before.kind == "click" and before.spec is not None and before.spec.kind == "field"
        return Act("type_text", clause, before.spec, text) if in_field and before is not None else None
    spec = _field(clause[:clause.rfind(" ")]) if re.search(r"(çubu[kğ]\w*|\bbar\w*)\s+tıkla$", clause, re.I) else parse(clause)
    return Act("click", clause, spec) if spec is not None else None


def read(goal: str) -> list[Act]:
    """The steps the words say, or none when any of them is not clear."""
    clauses = _clauses(goal or "")
    if not 2 <= len(clauses) <= MAX_ACTS:
        return []
    acts: list[Act] = []
    for clause in clauses:
        before = acts[-1] if acts else None
        act = _act(clause, before)
        if act is None or (before is not None and _leads_elsewhere(before, act)):
            return []
        acts.append(act)
    return acts if any(a.spec for a in acts) else []


def _leads_elsewhere(before: Act, act: Act) -> bool:
    """"YouTube'u aç ve ilk videoya tıkla": the second thing comes with the first. The page may take a moment to change,
    and the first video of the old one is still there."""
    if before.kind != "click" or before.spec is None or before.spec.kind == "field":
        return False
    return before.spec.opens or before.spec.plays or (act.spec is not None and not (act.spec.name or act.spec.exact))


def find(act: Act, screen: Screen, pointer: tuple[float, float] | None = None) -> Item | None:
    """The one thing on this screen the step is for; None when that isn't certain."""
    if act.spec is None:
        return None
    match = resolve(act.spec, screen, pointer)
    item = match.item if match.status == "clear" else None
    if act.spec.kind != "field":
        return item
    if item is not None and item.editable:
        return item
    fields = [i for i in screen.items if i.editable and i.rect]
    if len(fields) > 1 and _SEARCH.search(" ".join(act.spec.name)):
        fields = [i for i in fields if _SEARCH.search(norm(f"{i.label} {i.context}"))]
    return fields[0] if len(fields) == 1 else None


def same_place(a: Item, b: Item) -> bool:
    if norm(a.label) != norm(b.label) or a.role != b.role:
        return False
    return a.rect is None or b.rect is None or all(abs(x - y) <= MOVED for x, y in zip(a.rect, b.rect))
