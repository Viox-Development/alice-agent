"""The phone's chat opener is one function (#1098).

dm.js had two functions called dmResume: the one that opens a chat by its id and, further down, the one that draws
the "usage limit reached" card. The later declaration replaced the first for the whole file, so tapping an earlier
session, a channel or a task's "Open the chat" drew a card nobody saw and opened nothing.
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


def _declared(src: str) -> list[str]:
    return re.findall(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", src, re.M)


def test_dm_js_declares_each_function_once():
    names = _declared((STATIC / "dm.js").read_text(encoding="utf-8"))
    twice = sorted({n for n in names if names.count(n) > 1})
    assert twice == []


def test_the_chat_opener_takes_an_id_and_the_card_has_its_own_name():
    src = (STATIC / "dm.js").read_text(encoding="utf-8")
    assert re.search(r"^async function dmResume\(id\)", src, re.M)
    assert re.search(r"^function dmResumeCard\(card\)", src, re.M)
    assert 'card.kind === "resume") return dmResumeCard(card)' in src
