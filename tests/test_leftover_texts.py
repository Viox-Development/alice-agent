"""Texts that were still Turkish whatever the interface language: they follow it now."""
from __future__ import annotations


import pytest

from alice import i18n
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


