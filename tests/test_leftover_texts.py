"""Texts that were still Turkish whatever the interface language: they follow it now."""
from __future__ import annotations

import time

import pytest

from alice import i18n
from alice.memory import LongMemory
from alice.presence import compose
from alice.tools.review import CodeReview
from tests.test_setup_panel import panel


@pytest.fixture
def lang():
    yield i18n.set_language
    i18n.set_language(None)


def test_review_summary_in_the_interface_language(lang):
    tool = CodeReview()
    lang("en")
    assert tool.summary({"number": 12, "post": True}) == "PR #12 (bugs), post to the PR"
    assert tool.summary({"focus": "security"}) == "local changes (security)"
    lang("tr")
    assert tool.summary({"number": 12, "post": True}) == "PR #12 (bugs), PR'a yaz"
    assert tool.summary({}) == "yerel değişiklikler (bugs)"


def test_setup_panel_errors_in_the_interface_language(lang):
    from alice.providers import chatgpt

    lang("en")
    p = panel()
    assert p.action("weights_set", {"role": "uzay", "reset": True})["error"] == "unknown role: uzay"
    assert p.action("weights_set", {"weights": {"zeka": 1}})["error"] == "pick a role"
    assert not chatgpt.use("no-such-key")
    assert p.action("chatgpt_use", {"key": "no-such-key"})["error"] == "no such account"
    lang("tr")
    assert p.action("weights_set", {"weights": {"zeka": 1}})["error"] == "rol gerekli"


def test_plugin_that_exists_already_says_so_in_the_interface_language(lang, monkeypatch):
    from alice.app import setup_panel

    monkeypatch.setattr(setup_panel, "open_file", lambda path: None)
    lang("en")
    p = panel()
    assert p.action("plugin_new", {"name": "hava-durumu"})["ok"]
    assert p.action("plugin_new", {"name": "hava-durumu"})["error"].startswith("already exists: ")


def test_fallback_greeting_does_not_read_alice_own_note(lang):
    """Without a model, an "ask" note ("Ask how ... went.") is ALICE's note to itself: it isn't read out as is."""
    lang("en")
    mem = LongMemory(":memory:", {})
    mem.add_followup("Ask how 'Dentist' on the calendar (12.12) went.", time.time() - 60, "ask")
    b = {"greeting": "Good evening", "away": "", "followups": mem.due_followups(), "events": [], "mail": []}
    text = compose(b, mem, None)
    assert "Ask how" not in text and "There is something I wanted to ask you about." in text
    lang("tr")
    assert "Sana sormak istediğim bir şey var." in compose(b, mem, None)


def test_fallback_greeting_reads_a_reminder(lang):
    lang("en")
    mem = LongMemory(":memory:", {})
    mem.add_followup("Electricity bill: 15.12.", time.time() - 60, "remind")
    mem.add_followup("Ask how the exam went.", time.time() - 60, "ask")
    b = {"greeting": "Good evening", "away": "", "followups": mem.due_followups(), "events": [], "mail": []}
    text = compose(b, mem, None)
    assert "Electricity bill: 15.12." in text and "Ask how" not in text
