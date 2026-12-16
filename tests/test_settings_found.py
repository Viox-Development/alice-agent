"""Two findings of the Settings audit (#1158): a sentence the model answers with something unexpected comes back as
"couldn't read it" instead of a 500 (item 46), and the phone pages never read .ok or .error of an answer they haven't
checked is there (item 47)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from alice.app.automations import Automations

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


class Odd:
    """A model client that breaks in a way the panel doesn't expect (the fake in the audit: an empty script)."""

    def __init__(self, exc):
        self.exc = exc

    def chat(self, role, msgs, **kw):
        raise self.exc


@pytest.mark.parametrize("action,what", [("task_parse", "a task"), ("rule_parse", "a rule"), ("parse", "a rule or a task")])
def test_an_unexpected_failure_says_the_sentence_couldnt_be_read(tmp_path, action, what):
    a = Automations(Odd(IndexError("pop from empty list")), None, rules_path=tmp_path / "r.json",
                    tasks_path=tmp_path / "t.json")
    r = a.action(action, {"text": "every morning at 9 summarize my mail"})
    assert r == {"ok": False, "error": f"Couldn't read this as {what}: pop from empty list"}
    assert not (tmp_path / "t.json").exists() and not (tmp_path / "r.json").exists()


# names an answer from api() is kept in, and the one fetch() Response in m.js (it is never null)
ANSWER = re.compile(r"\b(r|res|s)\.(ok|error)\b")
GUARD = re.compile(r"!(r|res|s) \|\||\b(r|res|s) && |\(\((r|res|s) && ")
FETCH_RESPONSE = "if (!r.ok) throw new Error(String(r.status));"


@pytest.mark.parametrize("name", ["m.js", "dm-more.js"])
def test_the_phone_checks_an_answer_is_there_before_reading_it(name):
    bad = [f"{name}:{i}: {line.strip()}" for i, line in enumerate((STATIC / name).read_text(encoding="utf-8").splitlines(), 1)
           if ANSWER.search(line) and not GUARD.search(line) and FETCH_RESPONSE not in line]
    assert not bad, "\n".join(bad)
