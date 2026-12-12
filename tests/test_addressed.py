"""alice/voice/addressed.py: was a follow-up sentence said to ALICE or to someone else in the room?"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.voice import addressed
from alice.voice.addressed import ADDRESSED, build_state, is_addressed


class FakeEngine:
    """Stands in for the decision engine: returns a fixed probability and records what it was asked."""

    def __init__(self, value=None, error: Exception | None = None):
        self.value = value
        self.error = error
        self.calls: list[tuple[dict, dict]] = []

    def decide(self, state, questions):
        self.calls.append((state, questions))
        if self.error is not None:
            raise self.error
        return {"addressed": SimpleNamespace(value=self.value)}


def test_empty_utterance_is_not_answered_and_engine_is_not_asked():
    engine = FakeEngine(value=0.99)
    assert is_addressed(None, "   ", "Merhaba", engine=engine) == (False, None)
    assert engine.calls == []


def test_missing_engine_answers(monkeypatch):
    import alice.providers.jev_route as jev_route

    monkeypatch.setattr(jev_route, "_get_engine", lambda config: None)
    assert is_addressed(object(), "bunu kaydet", "Tamam") == (True, None)


def test_engine_comes_from_config_when_not_given(monkeypatch):
    import alice.providers.jev_route as jev_route

    engine = FakeEngine(value=0.9)
    seen = []
    monkeypatch.setattr(jev_route, "_get_engine", lambda config: seen.append(config) or engine)
    cfg = object()
    assert is_addressed(cfg, "bunu kaydet") == (True, 0.9)
    assert seen == [cfg]


def test_engine_error_answers_and_logs():
    lines: list[str] = []
    engine = FakeEngine(error=RuntimeError("connection refused"))
    assert is_addressed(None, "ne diyorsun", "Hazırım", engine=engine, log=lines.append) == (True, None)
    assert lines == ["addressed check failed (connection refused), answering"]  # English since #480


def test_engine_error_message_is_cut_in_the_log():
    lines: list[str] = []
    engine = FakeEngine(error=RuntimeError("x" * 500))
    is_addressed(None, "ne diyorsun", engine=engine, log=lines.append)
    assert "x" * 120 in lines[0]
    assert "x" * 121 not in lines[0]


def test_unreadable_probability_counts_as_engine_error():
    lines: list[str] = []
    engine = FakeEngine(value="not a number")
    assert is_addressed(None, "ne diyorsun", engine=engine, log=lines.append) == (True, None)
    assert len(lines) == 1


@pytest.mark.parametrize(("p", "answered"), [(ADDRESSED - 0.01, False), (ADDRESSED, True), (0.93, True), (0.05, False)])
def test_threshold(p, answered):
    assert is_addressed(None, "bunu kaydet", "Ne yapayım?", engine=FakeEngine(value=p)) == (answered, p)


def test_threshold_value():
    assert ADDRESSED == 0.7


def test_engine_gets_the_state_and_the_question():
    engine = FakeEngine(value=0.8)
    is_addressed(None, "  bunu kaydet  ", "  Ne yapayım?  ", engine=engine)
    (state, questions), = engine.calls
    assert state == build_state("bunu kaydet", "Ne yapayım?")
    assert questions == {"addressed": addressed.QUESTION}


def test_build_state_strips_text():
    state = build_state("  bunu kaydet \n", "  Tamam, hazırım.  ")
    assert state == {"setting": addressed.SETTING, "alice_last_reply": "Tamam, hazırım.", "utterance": "bunu kaydet"}


def test_build_state_cuts_long_text_to_600_characters():
    state = build_state("u" * 1000, "r" * 1000)
    assert state["utterance"] == "u" * 600
    assert state["alice_last_reply"] == "r" * 600


def test_build_state_empty_last_reply_becomes_none():
    assert build_state("bunu kaydet", "")["alice_last_reply"] == "(none)"
    assert build_state("bunu kaydet", "   \n")["alice_last_reply"] == "(none)"
