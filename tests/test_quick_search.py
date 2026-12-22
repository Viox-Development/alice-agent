"""web_search for somebody who waits for the answer in a live conversation (alice/tools/web.py quick_search). No network."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from alice.tools import web
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config

PLAIN = [{"title": "Sürümler", "url": "https://a.test/x", "snippet": "2.9.10 yayınlandı"}]
SUMMARY = {"text": "Son sürüm 2.9.10.", "sources": [{"title": "eagle.ru", "url": "https://long.test/redirect"}], "queries": []}


@pytest.fixture
def ctx(workdir, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    monkeypatch.setitem(web._grounding, "down_until", 0.0)
    monkeypatch.setattr(web, "QUICK", 0.4)
    monkeypatch.setattr(web, "QUICK_MOST", 1.2)
    monkeypatch.setattr(web, "_missing", set())
    monkeypatch.setattr(web, "_no_level", set())
    monkeypatch.setattr(web, "_asked", {})
    web.cache_clear()
    yield ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    web.cache_clear()


def engines(monkeypatch, google=None, after=0.0, plain=PLAIN, plain_after=0.05):
    """google: what it answers after so many seconds, or what it raises."""
    asked = []

    def g(q, key, model, **kw):
        asked.append(model)
        time.sleep(after)
        if isinstance(google, Exception):
            raise google
        return google

    def p(q, n):
        time.sleep(plain_after)
        if isinstance(plain, Exception):
            raise plain
        return plain

    monkeypatch.setattr(web, "gemini_search", g)
    monkeypatch.setattr(web, "ddg_search", p)
    monkeypatch.setattr(web, "bing_search", p)
    return asked


def search(ctx, q="DCS son sürüm"):
    t0 = time.monotonic()
    text = web.WebSearch().run(ctx, query=q, quick=True).text
    return text, time.monotonic() - t0


def test_googles_summary_is_taken_as_soon_as_it_is_there_and_without_addresses(ctx, monkeypatch):
    engines(monkeypatch, SUMMARY, after=0.15)
    text, took = search(ctx)
    assert "2.9.10" in text and "eagle.ru" in text and "http" not in text and took < 0.4


def test_a_slow_summary_gives_way_to_the_plain_results_and_is_there_when_asked_again(ctx, monkeypatch):
    asked = engines(monkeypatch, SUMMARY, after=0.8)
    text, took = search(ctx)
    assert "yayınlandı" in text and web.LATE in text and 0.35 < took < 0.7
    text, took = search(ctx)
    assert text.startswith("Google search summary") and took < 0.7
    assert len(asked) == 1  # it was waited for, not asked again
    assert search(ctx)[1] < 0.05


def test_without_google_nobody_waits_for_it(ctx, monkeypatch):
    engines(monkeypatch, ValueError("quota"))
    text, took = search(ctx)
    assert "yayınlandı" in text and web.LATE not in text and took < 0.3
    monkeypatch.delenv("GEMINI_API_KEY")
    asked = engines(monkeypatch, SUMMARY)
    assert "yayınlandı" in search(ctx, "başka")[0] and not asked


def test_when_the_plain_engines_fail_googles_summary_has_longer(ctx, monkeypatch):
    engines(monkeypatch, SUMMARY, after=0.7, plain=httpx.ConnectError("x"))
    text, took = search(ctx)
    assert text.startswith("Google search summary") and took < 1.1


def test_nothing_in_time_is_said_and_not_made_up(ctx, monkeypatch):
    engines(monkeypatch, SUMMARY, after=3.0, plain=[])
    t0 = time.monotonic()
    with pytest.raises(ToolError, match="in time"):
        search(ctx)
    assert time.monotonic() - t0 < 1.6


def test_dur_ends_it_at_once(ctx, monkeypatch):
    engines(monkeypatch, SUMMARY, after=3.0, plain_after=3.0)
    cancel = threading.Event()
    ctx.state["agent"] = SimpleNamespace(cancel=cancel)
    threading.Timer(0.1, cancel.set).start()
    t0 = time.monotonic()
    with pytest.raises(ToolError, match="stopped"):
        search(ctx)
    assert time.monotonic() - t0 < 1.5  # and not after the 3 s; a busy computer may take a while to wake a thread


def test_a_light_model_that_is_not_there_is_asked_only_once(ctx, monkeypatch):
    seen = []

    def post(url, headers, json, timeout):
        seen.append((url, json.get("generationConfig")))
        if "lite" in url:
            return httpx.Response(404, text="no such model", request=httpx.Request("POST", url))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"candidates": [{
            "content": {"parts": [{"text": "2.9.10"}]}, "groundingMetadata": {"groundingChunks": [{"web": {"uri": "u", "title": "s"}}]}}]})

    monkeypatch.setattr(web.httpx, "post", post)
    monkeypatch.setattr(web, "ddg_search", lambda q, n: [])
    monkeypatch.setattr(web, "bing_search", lambda q, n: [])
    assert "2.9.10" in search(ctx, "bir")[0] and "2.9.10" in search(ctx, "iki")[0]
    assert ["lite" in u for u, _ in seen] == [True, False, False]
    assert seen[0][1] is None and seen[1][1] == {"thinkingConfig": {"thinkingLevel": "low"}}  # a search needs no long thought
    assert web._grounding["down_until"] == 0.0


def test_a_model_without_thinking_levels_is_asked_without_one(ctx, monkeypatch):
    seen = []

    def post(url, headers, json, timeout):
        seen.append("generationConfig" in json)
        ok = {"candidates": [{"content": {"parts": [{"text": "x"}]}, "groundingMetadata": {"groundingChunks": [{"web": {"uri": "u", "title": "s"}}]}}]}
        return httpx.Response(400 if seen[-1] else 200, json=ok, request=httpx.Request("POST", url))

    monkeypatch.setattr(web.httpx, "post", post)
    for _ in range(2):
        assert web.gemini_search("q", "k", "gemini-old")["text"] == "x"
    assert seen == [True, False, False]


def test_a_live_model_gets_the_quick_search_and_may_ask_for_the_late_summary():
    from alice.voice import live, one_model

    args = one_model.seen_args("web_search", {"query": "x"})
    assert args == {"query": "x", "quick": True}
    s = SimpleNamespace(_turn=None, log=lambda t: None)
    call = {"name": "web_search", "args": args}
    assert live.LiveSession._guard(s, call) is None
    live.LiveSession._remember(s, call, f"1. a ... {web.LATE}.")
    assert live.LiveSession._guard(s, call) is None  # not a repeat: there is something new to get
    live.LiveSession._remember(s, call, "Google search summary: a")
    assert "already did" in live.LiveSession._guard(s, call) or "a moment ago" in live.LiveSession._guard(s, call)
