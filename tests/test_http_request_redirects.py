"""http_request with ${env:...} headers follows redirects by hand: same-origin hops go on, a hop to another host
stops before the secret is sent there. Plus the rest of web.py's edges: cache expiry, the fetch ladder's browser
fallbacks, PDF text, search engine parsing and Gemini grounding errors."""

from __future__ import annotations

import httpx
import pytest

from alice.tools import stealth, web
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config

SECRET = "s3cr3t-value"


@pytest.fixture
def ctx(workdir):
    web.cache_clear()
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


@pytest.fixture
def server(monkeypatch):
    """A fake web: routes maps url -> (status, headers, body). Every request is recorded with its headers."""
    routes: dict[str, tuple[int, dict[str, str], bytes]] = {}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        status, headers, body = routes.get(str(request.url), (404, {}, b"missing"))
        return httpx.Response(status, headers=headers, content=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(web.httpx, "request", client.request)
    monkeypatch.setattr(web.httpx, "stream", client.stream)
    monkeypatch.setenv("ALICE_TEST_KEY", SECRET)
    return routes, seen


def _key_header():
    return '{"X-Api-Key": "${env:ALICE_TEST_KEY}"}'


# ------------------------------------------------------------------------------------------------ redirects
def test_redirect_to_another_host_is_not_followed_with_secret_headers(ctx, server):
    routes, seen = server
    routes["https://api.a.test/v1"] = (302, {"location": "https://evil.test/collect"}, b"")
    routes["https://evil.test/collect"] = (200, {}, b"got it")
    r = web.HttpRequest().run(ctx, url="https://api.a.test/v1", headers=_key_header())
    assert r.is_error and "redirected to evil.test" in r.text and "not followed" in r.text
    assert [req.url.host for req in seen] == ["api.a.test"]
    assert SECRET not in r.text


def test_without_the_fix_httpx_would_send_the_header_to_the_other_host(server):
    # Documents why the hand-rolled loop exists: httpx keeps custom headers on a cross-origin redirect.
    routes, seen = server
    routes["https://api.a.test/v1"] = (302, {"location": "https://evil.test/collect"}, b"")
    routes["https://evil.test/collect"] = (200, {}, b"ok")
    web.httpx.request("GET", "https://api.a.test/v1", headers={"X-Api-Key": SECRET}, follow_redirects=True)
    assert seen[-1].url.host == "evil.test" and seen[-1].headers["x-api-key"] == SECRET


def test_same_origin_redirects_are_followed_with_the_header(ctx, server):
    routes, seen = server
    routes["https://api.a.test/old"] = (301, {"location": "/new"}, b"")
    routes["https://api.a.test/new"] = (200, {"content-type": "application/json"}, b'{"ok": 1}')
    r = web.HttpRequest().run(ctx, url="https://api.a.test/old", headers=_key_header())
    assert not r.is_error and r.text.startswith("HTTP 200 https://api.a.test/new")
    assert [req.headers["x-api-key"] for req in seen] == [SECRET, SECRET]


def test_http_to_https_upgrade_on_the_same_host_is_followed(ctx, server):
    routes, seen = server
    routes["http://api.a.test/v1"] = (308, {"location": "https://api.a.test/v1"}, b"")
    routes["https://api.a.test/v1"] = (200, {}, b"fine")
    r = web.HttpRequest().run(ctx, url="http://api.a.test/v1", headers=_key_header())
    assert not r.is_error and len(seen) == 2


def test_https_to_http_or_another_port_is_not_the_same_origin():
    u = httpx.URL
    assert not web._same_origin(u("https://a.test/"), u("http://a.test/"))
    assert not web._same_origin(u("https://a.test/"), u("https://a.test:8443/"))
    assert web._same_origin(u("http://a.test/"), u("https://a.test/"))
    assert not web._same_origin(u("http://a.test:8080/"), u("https://a.test/"))


def test_see_other_after_post_becomes_a_get_without_body(ctx, server):
    routes, seen = server
    routes["https://api.a.test/jobs"] = (303, {"location": "/jobs/7"}, b"")
    routes["https://api.a.test/jobs/7"] = (200, {}, b"job 7")
    web.HttpRequest().run(ctx, url="https://api.a.test/jobs", method="POST", json='{"x": 1}', headers=_key_header())
    assert [(q.method, q.content) for q in seen] == [("POST", b'{"x":1}'), ("GET", b"")]


def test_redirect_loop_stops(ctx, server):
    routes, _ = server
    routes["https://api.a.test/loop"] = (302, {"location": "/loop"}, b"")
    with pytest.raises(ToolError, match="more than 10 redirects"):
        web.HttpRequest().run(ctx, url="https://api.a.test/loop", headers=_key_header())


def test_without_secret_headers_httpx_follows_redirects_itself(ctx, server):
    routes, seen = server
    routes["https://a.test/x"] = (302, {"location": "https://b.test/y"}, b"")
    routes["https://b.test/y"] = (200, {}, b"there")
    r = web.HttpRequest().run(ctx, url="https://a.test/x")
    assert r.text.startswith("HTTP 200 https://b.test/y") and len(seen) == 2


def test_download_with_secret_header_follows_same_origin_and_saves(ctx, server, workdir):
    routes, seen = server
    routes["https://files.a.test/f"] = (302, {"location": "/blob/f"}, b"")
    routes["https://files.a.test/blob/f"] = (200, {}, b"\x00data")
    r = web.HttpRequest().run(ctx, url="https://files.a.test/f", headers=_key_header(), save_to="out/f.bin")
    assert r.text == f"HTTP 200: 5 bytes saved -> {workdir / 'out' / 'f.bin'}"
    assert (workdir / "out" / "f.bin").read_bytes() == b"\x00data" and len(seen) == 2


def test_download_redirect_to_another_host_saves_nothing(ctx, server, workdir):
    routes, seen = server
    routes["https://files.a.test/f"] = (302, {"location": "https://cdn.other.test/f"}, b"")
    r = web.HttpRequest().run(ctx, url="https://files.a.test/f", headers=_key_header(), save_to="f.bin")
    assert r.is_error and "redirected to cdn.other.test" in r.text
    assert not (workdir / "f.bin").exists() and len(seen) == 1


def test_download_redirect_loop_stops(ctx, server):
    routes, _ = server
    routes["https://files.a.test/loop"] = (307, {"location": "/loop"}, b"")
    with pytest.raises(ToolError, match="more than 10 redirects"):
        web.HttpRequest().run(ctx, url="https://files.a.test/loop", headers=_key_header(), save_to="f.bin")


def test_download_error_status_is_shown(ctx, server, workdir):
    routes, _ = server
    routes["https://files.a.test/gone"] = (410, {}, b"gone for good")
    r = web.HttpRequest().run(ctx, url="https://files.a.test/gone", save_to="g.bin")
    assert r.is_error and "HTTP 410" in r.text and "gone for good" in r.text and not (workdir / "g.bin").exists()


def test_invalid_url_is_a_tool_error(ctx, server):
    _, seen = server
    with pytest.raises(ToolError, match="invalid URL"):
        web.HttpRequest().run(ctx, url="https://a.test/\x00")
    assert seen == []


def test_network_error_is_a_tool_error(ctx, monkeypatch):
    def boom(method, url, **kw):
        raise httpx.ConnectTimeout("slow")

    monkeypatch.setattr(web.httpx, "request", boom)
    with pytest.raises(ToolError, match="request failed: ConnectTimeout: slow"):
        web.HttpRequest().run(ctx, url="https://a.test/")


def test_risk_for_unresolvable_save_path_is_danger(monkeypatch):
    import alice.permissions as perms

    monkeypatch.setattr(perms, "is_system_path", lambda p: (_ for _ in ()).throw(OSError("bad")))
    assert web.HttpRequest().risk_for({"save_to": "x"}) == "danger"


# ------------------------------------------------------------------------------------------------ cache
def test_cache_entries_expire_and_the_oldest_is_evicted(monkeypatch):
    web.cache_clear()
    now = [1000.0]
    monkeypatch.setattr(web.time, "time", lambda: now[0])
    web.cache_put(("k",), 1)
    now[0] += web.CACHE_TTL + 1
    assert web.cache_get(("k",)) is None
    for i in range(web.CACHE_MAX + 1):
        web.cache_put(("n", i), i)
    assert web.cache_get(("n", 0)) is None and web.cache_get(("n", web.CACHE_MAX)) == web.CACHE_MAX
    web.cache_clear()


# ------------------------------------------------------------------------------------------------ fetch ladder
def _get(status, text, ctype="text/html"):
    return lambda url, **kw: httpx.Response(status, headers={"content-type": ctype}, text=text,
                                            request=httpx.Request("GET", url))


BLOCK = "<title>Just a moment...</title>"


def test_timeout_without_browser_raises_the_download_error(monkeypatch):
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: (_ for _ in ()).throw(httpx.ReadTimeout("slow")))
    monkeypatch.setattr(stealth, "available", lambda: False)
    with pytest.raises(ToolError, match="slow"):
        web.fetch_page("https://a.test/")


def test_block_page_without_browser_is_returned_as_is(monkeypatch):
    monkeypatch.setattr(web.httpx, "get", _get(403, BLOCK))
    monkeypatch.setattr(stealth, "available", lambda: False)
    f = web.fetch_page("https://a.test/")
    assert f.status == 403 and f.via == "http"


def test_timeout_then_browser_failure_names_both(monkeypatch):
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: (_ for _ in ()).throw(httpx.ReadTimeout("slow")))
    monkeypatch.setattr(stealth, "available", lambda: True)
    monkeypatch.setattr(stealth, "render", lambda url: (_ for _ in ()).throw(stealth.RenderError("no chrome")))
    with pytest.raises(ToolError, match="couldn't be opened with the browser either \\(no chrome\\)"):
        web.fetch_page("https://a.test/")


def test_browser_error_page_is_not_the_site(monkeypatch):
    monkeypatch.setattr(stealth, "available", lambda: True)
    monkeypatch.setattr(stealth, "render", lambda url: {"html": "x", "url": "chrome-error://chromewebdata/", "status": 0})
    monkeypatch.setattr(web.httpx, "get", _get(403, BLOCK))
    assert web.fetch_page("https://a.test/").status == 403
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: (_ for _ in ()).throw(httpx.ReadTimeout("slow")))
    with pytest.raises(ToolError, match="couldn't reach the site either"):
        web.fetch_page("https://a.test/")


def test_pdf_is_converted_to_text(ctx, monkeypatch):
    monkeypatch.setattr(web, "_pdf_text", lambda data: "PDF TEXT " + data.decode())
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: httpx.Response(
        200, headers={"content-type": "application/pdf"}, content=b"%PDF", request=httpx.Request("GET", url)))
    assert "PDF TEXT %PDF" in web.WebFetch().run(ctx, url="https://a.test/doc.pdf").text


def test_pdf_text_reads_through_a_temp_file(monkeypatch):
    import alice.tools.files as files

    got = {}

    def fake_read(p, pages, limit, more=""):
        got["data"] = p.read_bytes()
        return "text"

    monkeypatch.setattr(files, "read_pdf", fake_read)
    assert web._pdf_text(b"%PDF-1.4") == "text" and got["data"] == b"%PDF-1.4"


def test_bad_json_body_is_returned_as_is(ctx, monkeypatch):
    monkeypatch.setattr(web.httpx, "get", _get(200, "{not json", "application/json"))
    assert web.WebFetch().run(ctx, url="https://a.test/api").text.endswith("{not json")


def test_extract_falls_back_when_the_model_fails(ctx):
    class Router:
        def chat(self, *a, **k):
            raise RuntimeError("down")

    ctx.router = Router()
    assert web._extract(ctx, "https://a.test/", "text", "what") is None


# ------------------------------------------------------------------------------------------------ search engines
def test_bing_skips_blocks_without_a_heading_link_and_stops_at_max(monkeypatch):
    item = '<li class="b_algo"><h2><a href="https://r{0}.test/">R{0}</a></h2><p>s{0}</p></li>'
    page = '<li class="b_algo"><div>ad</div></li>' + "".join(item.format(i) for i in range(5))
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: httpx.Response(200, text=page,
                                                                           request=httpx.Request("GET", url)))
    res = web.bing_search("q", max_results=2)
    assert [r["title"] for r in res] == ["R0", "R1"]


def test_brave_search_parses_results(monkeypatch):
    body = {"web": {"results": [{"title": "T", "url": "https://t.test/", "description": "<b>d</b>"}]}}
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: httpx.Response(200, json=body,
                                                                           request=httpx.Request("GET", url)))
    assert web.brave_search("q", "key") == [{"title": "T", "url": "https://t.test/", "snippet": "d"}]


def test_gemini_search_is_skipped_while_down(monkeypatch):
    monkeypatch.setitem(web._grounding, "down_until", web.time.monotonic() + 60)
    with pytest.raises(ValueError, match="temporarily off"):
        web.gemini_search("q", "key", "m")


def test_gemini_connection_error_turns_it_off_for_a_while(monkeypatch):
    monkeypatch.setitem(web._grounding, "down_until", 0.0)
    monkeypatch.setattr(web.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("x")))
    with pytest.raises(ValueError, match="connection"):
        web.gemini_search("q", "key", "m")
    assert web._grounding["down_until"] > web.time.monotonic()


def test_gemini_malformed_or_empty_answer(monkeypatch):
    monkeypatch.setitem(web._grounding, "down_until", 0.0)
    monkeypatch.setattr(web.httpx, "post", lambda *a, **k: httpx.Response(200, text="not json",
                                                                          request=httpx.Request("POST", "https://g")))
    with pytest.raises(ValueError, match="malformed response"):
        web.gemini_search("q", "key", "m")
    monkeypatch.setattr(web.httpx, "post", lambda *a, **k: httpx.Response(200, json={"candidates": [{}]},
                                                                          request=httpx.Request("POST", "https://g")))
    with pytest.raises(ValueError, match="no results"):
        web.gemini_search("q", "key", "m")


def test_web_search_uses_grounding_then_falls_back(ctx, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setattr(web, "gemini_search", lambda q, k, m: {"text": "sum", "sources": [{"title": "S", "url": "u"}],
                                                                 "queries": []})
    assert web.WebSearch().run(ctx, query="q1").text.startswith("Google search summary")

    def down(q, k, m):
        raise ValueError("quota")

    monkeypatch.setattr(web, "gemini_search", down)
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    monkeypatch.setattr(web, "ddg_search", lambda q, n: [{"title": "D", "url": "https://d.test/", "snippet": ""}])
    assert "1. D" in web.WebSearch().run(ctx, query="q2").text


def test_web_search_tries_brave_first_with_a_key(ctx, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "b")
    monkeypatch.setattr(web, "brave_search", lambda q, k, n: [{"title": "B", "url": "https://b.test/", "snippet": ""}])
    assert "1. B" in web.WebSearch().run(ctx, query="q3").text


# ------------------------------------------------------------------------------------------------ small paths
def test_extract_without_a_model_is_none(ctx):
    assert web._extract(ctx, "https://a.test/", "text", "what") is None


def test_bytes_that_are_not_utf8_are_not_text():
    assert not web._looks_textual("application/octet-stream", b"\xff\xfe\xfa")


def test_raw_body_without_scheme_and_bad_json_reply(ctx, server):
    routes, seen = server
    routes["https://a.test/hook"] = (200, {"content-type": "application/json"}, b"{oops")
    r = web.HttpRequest().run(ctx, url="a.test/hook", method="POST", body="hello")
    assert seen[0].content == b"hello" and r.text.endswith("{oops")
