"""HUD summary card for a long page ALICE reads (#578): the card's content, when it is shown, and the browser tool's
text action sending it. The HUD client and the browser are faked; no window, socket or real browser is used."""

from __future__ import annotations

import pytest

from alice.hud import client, views
from alice.tools import browser
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config
from tests.test_browser_tool import make_session

ARTICLE = ("The city council approved the new tram line on Tuesday after two years of debate about its route. "
           "Construction starts in spring and the first stations should open within three years.")
MENU = "Home\nNews\nSports\nSign in\nSubscribe now\n"


def long_page(article: str = ARTICLE) -> str:
    filler = "\n".join(f"Paragraph {i} of the story goes on with more details about the plan." for i in range(60))
    return f"{MENU}City approves tram line\n{article}\n{filler}"


@pytest.fixture
def hud(monkeypatch):
    sent = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: sent.append(msg) or True)
    return sent


def cards(sent):
    return [m for m in sent if m.get("kind") == "card"]


# -- views.page_summary --------------------------------------------------------------------------------------------


def test_long_page_shows_one_card_with_title_and_summary(hud):
    text = long_page()
    assert len(text) >= views.PAGE_LONG
    assert views.page_summary("Tram line approved | City News", text, "The council approved the tram line; "
                              "building starts in spring.")
    (card,) = cards(hud)
    assert card["title"] == "Tram line approved | City News"
    assert card["text"] == "The council approved the tram line; building starts in spring."
    assert card["severity"] == "info" and card["id"] == "page" and card["ttl"] == views.PAGE_CARD_TTL


def test_without_a_description_the_card_shows_the_opening_sentences(hud):
    assert views.page_summary("City News", long_page())
    (card,) = cards(hud)
    assert card["text"].startswith("The city council approved the new tram line")
    assert "Sign in" not in card["text"] and "Subscribe" not in card["text"]  # menu lines are skipped
    assert len(card["text"]) <= views.PAGE_SUMMARY


def test_a_one_word_description_is_not_a_summary(hud):
    views.page_summary("City News", long_page(), "News")
    assert cards(hud)[0]["text"].startswith("The city council")


def test_short_page_shows_no_card(hud):
    assert not views.page_summary("Short", ARTICLE, "A short page about a tram.")
    assert hud == []


def test_inactive_hud_shows_no_card(monkeypatch):
    monkeypatch.setattr(client, "active", False)
    monkeypatch.setattr(client, "send", lambda msg: pytest.fail("nothing is sent while the HUD is off"))
    assert not views.page_summary("City News", long_page(), "A long description of the page.")


def test_long_page_with_nothing_that_reads_as_a_sentence_shows_no_card(hud):
    text = "\n".join(["Menu", "Login", "Item"] * 600)
    assert len(text) >= views.PAGE_LONG
    assert not views.page_summary("Shop", text)
    assert hud == []


def test_long_summary_and_title_are_cut_to_fit_the_card(hud):
    views.page_summary("T" * 100, long_page(), "word " * 100)
    (card,) = cards(hud)
    assert len(card["title"]) == 60
    assert len(card["text"]) == views.PAGE_SUMMARY and card["text"].endswith("…")


def test_missing_title_falls_back_to_alice(hud):
    views.page_summary("  ", long_page(), "A description that is long enough to be a summary.")
    assert cards(hud)[0]["title"] == "ALICE"


def test_page_lead_keeps_sentences_only():
    text = ("Top stories\nThis is a full sentence that is clearly long enough to be part of the article.\n"
            "Share on social media and follow us everywhere you go online today\n"
            "Another long sentence explains the second point of the article in plain words!")
    assert views.page_lead(text) == ("This is a full sentence that is clearly long enough to be part of the article. "
                                     "Another long sentence explains the second point of the article in plain words!")
    assert views.page_lead("") == ""
    assert views.page_lead(None) == ""
    assert len(views.page_lead(long_page(), limit=100)) == 100


# -- the browser tool ----------------------------------------------------------------------------------------------


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}, tool_output_chars=4000))


def reader(ctx, text, desc="", title="Tram line approved", url="https://news.example/tram"):
    s = make_session()
    s.page.url, s.page._title = url, title
    seen = []

    def evaluate(js, *a, **k):
        seen.append(js)
        if desc is ToolError:
            if browser.DESC_JS in js:
                raise ToolError("the page did not answer within 2 s")
        elif browser.DESC_JS in js:
            return desc
        return text

    s.page.eval_result = evaluate
    ctx.state["browser"] = s
    return s, seen


def test_text_action_on_a_long_page_shows_the_card(ctx, hud):
    _s, seen = reader(ctx, long_page(), desc="The council approved the tram line; building starts in spring.")
    r = browser.Browser().run(ctx, "text")
    assert r.text.startswith("Tram line approved\nhttps://news.example/tram\n\n")  # the tool's answer is unchanged
    (card,) = cards(hud)
    assert card["title"] == "Tram line approved"
    assert card["text"] == "The council approved the tram line; building starts in spring."
    assert any(browser.DESC_JS in js for js in seen)


def test_text_action_on_a_short_page_shows_nothing_and_skips_the_extra_read(ctx, hud):
    _s, seen = reader(ctx, ARTICLE, desc="unused")
    browser.Browser().run(ctx, "text")
    assert hud == []
    assert not any(browser.DESC_JS in js for js in seen)


def test_text_action_with_the_hud_off_does_not_read_the_description(ctx, monkeypatch):
    monkeypatch.setattr(client, "active", False)
    monkeypatch.setattr(client, "send", lambda msg: pytest.fail("nothing is sent while the HUD is off"))
    _s, seen = reader(ctx, long_page(), desc="unused")
    assert "City approves tram line" in browser.Browser().run(ctx, "text").text
    assert not any(browser.DESC_JS in js for js in seen)


def test_a_page_that_does_not_answer_still_gets_a_card_from_its_text(ctx, hud):
    reader(ctx, long_page(), desc=ToolError)
    r = browser.Browser().run(ctx, "text")
    assert "Tram line approved" in r.text
    assert cards(hud)[0]["text"].startswith("The city council approved")


def test_untitled_page_uses_the_site_name(ctx, hud):
    reader(ctx, long_page(), title="", url="https://www.news.example/tram")
    browser.Browser().run(ctx, "text")
    assert cards(hud)[0]["title"] == "news.example"


def test_a_broken_hud_never_breaks_reading_the_page(ctx, monkeypatch):
    def boom(msg):
        raise RuntimeError("hud exploded")

    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", boom)
    reader(ctx, long_page())
    assert "City approves tram line" in browser.Browser().run(ctx, "text").text


def test_a_non_text_description_is_ignored(ctx, hud):
    reader(ctx, long_page(), desc=None)
    browser.Browser().run(ctx, "text")
    assert cards(hud)[0]["text"].startswith("The city council approved")
