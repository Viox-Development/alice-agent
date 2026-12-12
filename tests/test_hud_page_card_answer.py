"""Follow-up to #578: the HUD page card takes ALICE's own summary when there is one, and a long page read with the
web reader tool (web_fetch) gets the same card as one read in the browser. The HUD client and the network are faked."""

from __future__ import annotations

import time

import httpx
import pytest

from alice.hud import client, views
from alice.tools import web
from alice.tools.base import ToolContext
from tests.conftest import make_config
from tests.test_agent import make_agent

ANSWER = ("The council approved the tram line on Tuesday. Building starts in spring and the first stations open "
          "within three years.")


def article_html(description: str = "") -> str:
    meta = f'<meta name="description" content="{description}">' if description else ""
    paras = "".join(f"<p>Paragraph {i} of the story goes on with more details about the new tram plan.</p>"
                    for i in range(80))
    return (f"<html><head><title>Tram line approved</title>{meta}</head><body><article><h1>Tram line approved</h1>"
            f"<p>The city council approved the new tram line on Tuesday after two years of debate.</p>{paras}"
            "</article></body></html>")


@pytest.fixture
def hud(monkeypatch):
    sent = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: sent.append(msg) or True)
    views._page_card.clear()
    web.cache_clear()
    yield sent
    views._page_card.clear()


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def cards(sent):
    return [m for m in sent if m.get("kind") == "card"]


def serve(monkeypatch, body: str):
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: httpx.Response(
        200, headers={"content-type": "text/html; charset=utf-8"}, text=body, request=httpx.Request("GET", url)))


# -- web_fetch shows the page card ------------------------------------------------------------------------------------


def test_web_fetch_of_a_long_page_shows_one_card_with_title_and_description(hud, ctx, monkeypatch):
    serve(monkeypatch, article_html("The council approved the tram line; building starts in spring."))
    r = web.WebFetch().run(ctx, url="https://news.example/tram")
    assert not r.is_error
    (card,) = cards(hud)
    assert card["title"] == "Tram line approved" and card["id"] == "page"
    assert card["text"] == "The council approved the tram line; building starts in spring."


def test_web_fetch_with_a_prompt_uses_the_small_models_answer_as_the_summary(hud, ctx, monkeypatch):
    serve(monkeypatch, article_html("A short page description that is long enough to count."))
    monkeypatch.setattr(web, "_extract", lambda ctx, url, body, prompt: ANSWER)
    r = web.WebFetch().run(ctx, url="https://news.example/tram-q", prompt="when does building start?")
    assert r.text.endswith(ANSWER)
    (card,) = cards(hud)
    assert card["text"] == ANSWER


def test_web_fetch_shows_no_card_for_a_short_page_a_later_slice_or_an_inactive_hud(hud, ctx, monkeypatch):
    serve(monkeypatch, "<html><head><title>Tiny</title></head><body><p>Just a line.</p></body></html>")
    web.WebFetch().run(ctx, url="https://news.example/tiny")
    serve(monkeypatch, article_html())
    web.WebFetch().run(ctx, url="https://news.example/more", start=500)  # reading on: the card already went up
    assert cards(hud) == []
    monkeypatch.setattr(client, "active", False)
    web.WebFetch().run(ctx, url="https://news.example/off")
    assert cards(hud) == []


def test_a_broken_hud_never_breaks_web_fetch(hud, ctx, monkeypatch):
    serve(monkeypatch, article_html())

    def boom(*a, **kw):
        raise RuntimeError("HUD gone")

    monkeypatch.setattr(views, "page_summary", boom)
    r = web.WebFetch().run(ctx, url="https://news.example/boom")
    assert "Tram line approved" in r.text and not r.is_error


# -- views.page_answer: ALICE's own summary replaces the description ------------------------------------------------


def test_the_answer_replaces_the_card_shown_in_this_turn(hud):
    started = time.monotonic()
    serve_text = "\n".join(f"Paragraph {i} with enough words to make the page count as long." for i in range(80))
    assert views.page_summary("Tram line approved", serve_text, "The page's own description, long enough to show.")
    assert views.page_answer(f"**Summary:** {ANSWER}", started)
    first, second = cards(hud)
    assert second["id"] == first["id"] == "page" and second["title"] == "Tram line approved"
    assert second["text"] == f"Summary: {ANSWER}"  # markdown marks are dropped
    assert not views.page_answer(ANSWER, started)  # once per card


def test_no_card_in_this_turn_or_a_one_line_answer_changes_nothing(hud):
    text = "\n".join(f"Paragraph {i} with enough words to make the page count as long." for i in range(80))
    views.page_summary("Old page", text, "A description from a page read in an earlier turn.")
    assert not views.page_answer(ANSWER, since=time.monotonic() + 1)  # the card is from before this turn
    views.page_summary("Page", text, "A description long enough to be shown on the card.")
    assert not views.page_answer("Done.", since=0.0)
    assert len(cards(hud)) == 2


def test_a_long_answer_is_cut_to_the_card_size(hud):
    text = "\n".join(f"Paragraph {i} with enough words to make the page count as long." for i in range(80))
    views.page_summary("Page", text, "A description long enough to be shown on the card.")
    assert views.page_answer("word " * 200, since=0.0)
    assert len(cards(hud)[-1]["text"]) <= views.PAGE_SUMMARY


# -- the agent hands its final answer to the card ---------------------------------------------------------------------


def test_run_turn_gives_its_final_answer_to_the_page_card(workdir, monkeypatch):
    seen = []
    monkeypatch.setattr(views, "page_answer", lambda text, since: seen.append((text, since)) or True)
    agent, _, _ = make_agent([ANSWER], workdir)
    before = time.monotonic()
    assert agent.run_turn("summarize the tram article") == ANSWER
    ((text, since),) = seen
    assert text == ANSWER and since >= before


def test_a_broken_card_never_breaks_the_turn(workdir, monkeypatch):
    def boom(text, since):
        raise RuntimeError("HUD gone")

    monkeypatch.setattr(views, "page_answer", boom)
    agent, _, _ = make_agent(["fine"], workdir)
    assert agent.run_turn("hi") == "fine"
