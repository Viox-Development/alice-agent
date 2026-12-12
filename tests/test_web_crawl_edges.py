"""web_crawl edges: robots.txt failures, fetch errors, cancelling, redirects (start page, off-site, duplicate) and
the stop reasons."""

from __future__ import annotations

import pytest

from alice.tools import crawl, web
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


def _doc(title, body, links=()):
    return (f"<html><title>{title}</title><body><nav>" + "".join(f"<a href='{u}'>{t}</a>" for u, t in links)
            + f"</nav><main><h1>{title}</h1><p>{body}</p></main></body></html>")


def _site(pages, redirects=None, robots=None, raise_on=()):
    """pages: url -> html. redirects: url -> final url. robots: host root -> text, or an Exception to raise."""
    redirects = redirects or {}
    robots = robots or {}
    calls: list[str] = []

    def fetch(url, allow_browser=True, timeout=30):
        calls.append(url)
        if url.endswith("/robots.txt"):
            body = robots.get(url[: -len("/robots.txt")], "")
            if isinstance(body, Exception):
                raise body
            return web.Fetched(200 if body else 404, url, "text/plain", body.encode(), body)
        if url in raise_on:
            raise ToolError("connection refused")
        final = redirects.get(url, url)
        html = pages.get(final)
        if html is None:
            return web.Fetched(404, final, "text/html", b"", "")
        return web.Fetched(200, final, "text/html", html.encode(), html)

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


def _ctx(workdir, **state):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}), state=state)


# ------------------------------------------------------------------------------------------------ robots.txt
def test_robots_txt_that_cannot_be_fetched_allows_everything():
    pages = {"https://r.test/": _doc("Home", "cancel docs", [("/cancel", "cancel")]),
             "https://r.test/cancel": _doc("Cancel", "cancel a task " * 5)}
    fetch = _site(pages, robots={"https://r.test": OSError("timed out")})
    out = crawl.crawl("https://r.test/", "cancel", max_pages=5, fetch_page=fetch)
    assert [p.url for p in out["pages"]] == ["https://r.test/", "https://r.test/cancel"]
    assert out["robots_skipped"] == 0


def test_robots_txt_is_fetched_once_per_host():
    pages = {"https://r.test/": _doc("Home", "cancel docs", [("/cancel", "cancel"), ("/cancel/more", "cancel more")]),
             "https://r.test/cancel": _doc("Cancel", "cancel a task " * 5),
             "https://r.test/cancel/more": _doc("More", "cancel more " * 5)}
    fetch = _site(pages)
    crawl.crawl("https://r.test/", "cancel", max_pages=5, fetch_page=fetch)
    assert fetch.calls.count("https://r.test/robots.txt") == 1


def test_queue_left_only_with_robots_blocked_links_says_nothing_left():
    # Before, an empty batch broke out of the loop with the default reason "page limit", though only 1 of 5 pages
    # had been read and nothing was left to visit.
    pages = {"https://r.test/": _doc("Home", "cancel docs", [("/private/cancel", "cancel")])}
    fetch = _site(pages, robots={"https://r.test": "User-agent: *\nDisallow: /private/\n"})
    out = crawl.crawl("https://r.test/", "cancel", max_pages=5, fetch_page=fetch)
    assert out["robots_skipped"] == 1 and len(out["pages"]) == 1
    assert out["reason"] == "no links left to visit"


# ------------------------------------------------------------------------------------------------ errors and stop
def test_a_page_whose_fetch_raises_becomes_an_error_entry():
    pages = {"https://e.test/": _doc("Home", "cancel docs", [("/cancel", "cancel")])}
    fetch = _site(pages, raise_on={"https://e.test/cancel"})
    out = crawl.crawl("https://e.test/", "cancel", max_pages=5, fetch_page=fetch)
    bad = [p for p in out["pages"] if p.error]
    assert [p.url for p in bad] == ["https://e.test/cancel"] and "connection refused" in bad[0].error


def test_non_html_page_is_an_error_entry():
    def fetch(url, allow_browser=True, timeout=30):
        return web.Fetched(200, url, "application/pdf", b"%PDF", "")

    out = crawl.crawl("https://e.test/doc", "x", fetch_page=fetch)
    assert out["pages"][0].error == "HTTP 200 application/pdf"


def test_cancelled_crawl_stops_before_any_page():
    out = crawl.crawl("https://e.test/", "cancel", fetch_page=_site({}), cancelled=lambda: True)
    assert out["pages"] == [] and out["reason"] == "stopped"


def test_default_fetcher_is_web_fetch_page(monkeypatch):
    seen = []

    def fake(url, allow_browser=True, timeout=30):
        seen.append(url)
        return web.Fetched(404, url, "text/html", b"", "")

    monkeypatch.setattr(web, "fetch_page", fake)
    out = crawl.crawl("https://d.test/", "x")
    assert seen == ["https://d.test/"] and out["pages"][0].error.startswith("HTTP 404")


def test_without_a_query_pages_are_taken_in_order_of_depth():
    pages = {"https://n.test/": _doc("Home", "welcome", [("/a", "A"), ("/b", "B")]),
             "https://n.test/a": _doc("A", "first page", [("/a/deep", "Deep")]),
             "https://n.test/b": _doc("B", "second page"),
             "https://n.test/a/deep": _doc("Deep", "deep page")}
    out = crawl.crawl("https://n.test/", "", max_pages=10, fetch_page=_site(pages))
    urls = [p.url for p in out["pages"]]
    assert urls[0] == "https://n.test/" and urls[-1] == "https://n.test/a/deep" and len(urls) == 4
    assert out["coverage"] == 1.0 and out["reason"] == "no links left to visit"


def test_stops_once_the_question_is_covered_and_pages_add_nothing():
    links = [(f"/cancel{i}", f"cancel task {i}") for i in range(12)]
    pages = {"https://s.test/": _doc("Home", "cancel task", links)}
    pages |= {f"https://s.test/cancel{i}": _doc(f"Cancel {i}", "cancel task again " * 3) for i in range(12)}
    out = crawl.crawl("https://s.test/", "cancel task", max_pages=30, fetch_page=_site(pages))
    assert out["reason"] in ("no new information (the question is covered)",
                             "the remaining links are weak (the question is covered)")
    assert len(out["pages"]) < 13 and out["coverage"] == 1.0


def test_stops_when_terms_are_covered_but_pages_stay_weak(monkeypatch):
    # Pages never score as strong, so only the coverage rule can end the crawl.
    monkeypatch.setattr(crawl.reader, "relevance", lambda text, query: 0.5)
    links = [(f"/p{i}", f"cancel task {i}") for i in range(12)]
    pages = {"https://s.test/": _doc("Home", "cancel task", links)}
    pages |= {f"https://s.test/p{i}": _doc(f"P {i}", "cancel task") for i in range(12)}
    out = crawl.crawl("https://s.test/", "cancel task", max_pages=30, fetch_page=_site(pages))
    assert out["reason"] == "no new information (the question is covered)"


def test_stops_when_strong_pages_are_in_and_the_rest_is_weak(monkeypatch):
    scores = iter([1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    monkeypatch.setattr(crawl.reader, "relevance", lambda text, query: next(scores, 0.0))
    links = [(f"/p{i}", "x") for i in range(8)]
    pages = {"https://w.test/": _doc("Home", "alpha", links)}
    pages |= {f"https://w.test/p{i}": _doc(f"P {i}", "alpha") for i in range(8)}
    monkeypatch.setattr(crawl, "_link_score", lambda *a: 0.2)
    out = crawl.crawl("https://w.test/", "alpha beta", max_pages=30, fetch_page=_site(pages))
    assert out["reason"] == "the remaining links are weak (the question is covered)"


# ------------------------------------------------------------------------------------------------ redirects
def test_start_page_that_redirects_to_another_host_is_crawled_there():
    # docs.test -> www.docs-site.test: every link on the real page used to be dropped as "another site".
    pages = {"https://docs-site.test/": _doc("Home", "cancel docs", [("/cancel", "cancel a task")]),
             "https://docs-site.test/cancel": _doc("Cancel", "cancel a task " * 5)}
    fetch = _site(pages, redirects={"https://docs.test/": "https://docs-site.test/"})
    out = crawl.crawl("https://docs.test/", "cancel task", max_pages=5, fetch_page=fetch)
    assert [p.url for p in out["pages"]] == ["https://docs-site.test/", "https://docs-site.test/cancel"]


def test_link_that_redirects_off_the_site_is_not_returned_as_a_page():
    pages = {"https://a.test/": _doc("Home", "cancel docs", [("/go/cancel", "cancel guide")]),
             "https://elsewhere.test/cancel": _doc("Other", "cancel a task on another site " * 5,
                                                   [("https://elsewhere.test/more", "cancel more")])}
    fetch = _site(pages, redirects={"https://a.test/go/cancel": "https://elsewhere.test/cancel"})
    out = crawl.crawl("https://a.test/", "cancel", max_pages=5, fetch_page=fetch)
    off = [p for p in out["pages"] if p.url == "https://elsewhere.test/cancel"]
    assert len(off) == 1 and off[0].error == "redirected off the site to elsewhere.test" and not off[0].excerpt
    assert fetch.calls.count("https://elsewhere.test/more") == 0


def test_two_links_redirecting_to_the_same_page_read_it_once():
    pages = {"https://a.test/": _doc("Home", "cancel docs", [("/old-cancel", "cancel old"), ("/cancel?ref=x", "cancel")]),
             "https://a.test/cancel": _doc("Cancel", "cancel a task " * 5)}
    fetch = _site(pages, redirects={"https://a.test/old-cancel": "https://a.test/cancel",
                                    "https://a.test/cancel?ref=x": "https://a.test/cancel"})
    out = crawl.crawl("https://a.test/", "cancel", max_pages=5, fetch_page=fetch)
    assert [p.url for p in out["pages"]].count("https://a.test/cancel") == 1


# ------------------------------------------------------------------------------------------------ the tool
def _patched(monkeypatch, fetch):
    real = crawl.crawl
    monkeypatch.setattr(crawl, "crawl", lambda *a, **k: real(*a, **{**k, "fetch_page": fetch}))


def test_tool_output_is_english_and_names_errors(monkeypatch, workdir):
    pages = {"https://t.test/": _doc("Home", "cancel docs", [("/cancel", "cancel"), ("/gone", "cancel gone")]),
             "https://t.test/cancel": _doc("Cancel", "cancel a task " * 5)}
    _patched(monkeypatch, _site(pages))
    out = crawl.WebCrawl().run(_ctx(workdir), url="https://t.test/", query="cancel", max_pages=None,
                               max_depth=None).text
    assert "relevance " in out and "alaka" not in out
    assert "1 pages could not be opened" in out


def test_tool_marks_pages_read_with_the_browser(monkeypatch, workdir):
    def fetch(url, allow_browser=True, timeout=30):
        html = _doc("Home", "cancel docs")
        return web.Fetched(200, url, "text/html", html.encode(), html, via="browser")

    _patched(monkeypatch, fetch)
    out = crawl.WebCrawl().run(_ctx(workdir), url="https://t.test/", query="cancel").text
    assert "· with the browser" in out


def test_tool_reports_robots_skips(monkeypatch, workdir):
    pages = {"https://t.test/": _doc("Home", "cancel docs", [("/private/x", "cancel")])}
    _patched(monkeypatch, _site(pages, robots={"https://t.test": "User-agent: *\nDisallow: /private/\n"}))
    out = crawl.WebCrawl().run(_ctx(workdir), url="https://t.test/", query="cancel").text
    assert "1 links skipped because of robots.txt" in out


def test_tool_clamps_page_and_depth_limits(monkeypatch, workdir):
    got = {}

    def fake(url, query, max_pages, max_depth, cancelled):
        got.update(max_pages=max_pages, max_depth=max_depth)
        raise ToolError("stop here")

    monkeypatch.setattr(crawl, "crawl", fake)
    with pytest.raises(ToolError):
        crawl.WebCrawl().run(_ctx(workdir), url="t.test", query="q", max_pages=500, max_depth=50)
    assert got == {"max_pages": 40, "max_depth": 6}
    with pytest.raises(ToolError):
        crawl.WebCrawl().run(_ctx(workdir), url="t.test", query="q", max_pages=0, max_depth=-3)
    assert got == {"max_pages": 1, "max_depth": 0}


def test_summary_shows_url_and_short_query():
    s = crawl.WebCrawl().summary({"url": "https://t.test/", "query": "q" * 100})
    assert s == "https://t.test/ (" + "q" * 60 + ")"
