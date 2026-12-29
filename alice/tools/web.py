"""Web search and page reading that need no API key."""

from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

from typing import Any

import httpx

from alice.tools import reader, stealth
from alice.tools.base import NETWORK, Tool, ToolContext, ToolError, ToolResult, obj, truncate

log = logging.getLogger("alice.web")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"

# Fetching the same page/search repeatedly in a session is common (the agent keeps revisiting the same doc).
# A short-lived in-memory cache cuts this from seconds to ms; the TTL is short, so content never goes stale.
CACHE_TTL = 180.0
CACHE_MAX = 48
_cache: "OrderedDict[tuple, tuple[float, Any]]" = OrderedDict()
_cache_lock = threading.Lock()


def cache_get(key: tuple) -> Any:
    with _cache_lock:
        hit = _cache.get(key)
        if hit is None:
            return None
        ts, value = hit
        if time.time() - ts > CACHE_TTL:
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return value


def cache_put(key: tuple, value: Any) -> None:
    with _cache_lock:
        _cache[key] = (time.time(), value)
        _cache.move_to_end(key)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)


def cache_clear() -> None:
    with _cache_lock:
        _cache.clear()


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "iframe"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre", "table"}
    MAIN = {"main", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.main_parts: list[str] = []  # Inside <main>/<article>: the actual content, without menus and sidebars
        self._skip = 0
        self._main = 0
        self._href: str | None = None

    def _add(self, s: str) -> None:
        self.parts.append(s)
        if self._main:
            self.main_parts.append(s)

    def handle_starttag(self, tag, attrs):
        if tag in self.MAIN:
            self._main += 1
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self._add("\n")
        if tag in ("h1", "h2", "h3"):
            self._add("#" * int(tag[1]) + " ")
        if tag == "li":
            self._add("* ")
        if tag == "a":
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self._add("\n")
        if tag == "a" and self._href and self._href.startswith("http"):
            self._add(f" ({self._href})")
            self._href = None
        if tag in self.MAIN and self._main:
            self._main -= 1

    def handle_data(self, data):
        if not self._skip:
            self._add(data)


def _clean(text: str) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def html_to_text(raw: str, main_only: bool = False) -> str:
    """Convert HTML to readable text. main_only: if the page has a long enough <main>/<article>, return only that."""
    p = _TextExtractor()
    p.feed(raw)
    if main_only:
        main = _clean("".join(p.main_parts))
        if len(main) >= 200:
            return main
    return _clean("".join(p.parts))


def _paginate(body: str, start: int, limit: int) -> str:
    start = max(0, int(start or 0))
    if start >= len(body) > 0:
        return f"[start={start} is past the end of the text; the text is {len(body)} characters]"
    chunk = body[start:start + limit]
    rest = len(body) - start - len(chunk)
    head = f"[karakter {start}-{start + len(chunk)} / {len(body)}]\n" if start else ""
    tail = f"\n\n... [{rest} characters cut; for the rest start={start + len(chunk)}]" if rest > 0 else ""
    return head + chunk + tail


def _extract(ctx: ToolContext, url: str, text: str, prompt: str) -> str | None:
    """Like Claude Code's WebFetch: pass the page to a small model and extract only the requested info. None if no model.
    The model gets the BM25-selected parts of the page (crawl4ai's BM25 filter), not its first 60k characters: on a
    long page the answer used to sit past the cut."""
    if ctx.router is None:
        return None
    focus = reader.bm25_select(text, prompt, budget=24000) if len(text) > 24000 else text
    msgs = [{"role": "system", "content": "You extract information from a web page. Answer only from the page content "
             "below, concisely, in the language of the request. Quote exact numbers, names and code. Links appear as "
             "text⟨n⟩ with the URLs listed at the end; cite a URL when it helps. If the page does not contain the "
             "answer, say so."},
            {"role": "user", "content": f"Request: {prompt}\n\nURL: {url}\n\nPage content:\n{focus}"}]
    try:
        answer = ctx.router.chat("fast", msgs, temperature=0, max_tokens=1500).text.strip()
        if answer and focus != text:
            answer += (f"\n\n[the page is long ({len(text)} characters): answered from only the parts that match the request. "
                       "For all of it, call without prompt and go on with start.]")
        return answer or None
    except Exception:  # noqa: BLE001 - if there is no model or it crashes, fall back to the selected text
        return None


# ------------------------------------------------------------------------------------- fetch ladder
# crawl4ai's escalation: a plain request first (fast, no browser), then a real stealth browser when the answer is a
# block page, a challenge or an empty JavaScript shell. Only an explicit raw=True skips the browser.
BOT_UA = ("ALICE/1.0 (+https://github.com/Viox-Development/alice-agent; "
          "personal assistant fetching a page for its user)")
# Sites that refuse a faked browser UA but welcome an honest client (Wikimedia's robot policy asks for exactly this).
HONEST_UA_HOSTS = ("wikipedia.org", "wikimedia.org", "wiktionary.org", "wikidata.org", "mediawiki.org")


@dataclass
class Fetched:
    status: int
    url: str
    ctype: str
    body: bytes
    text: str
    via: str = "http"  # http | browser
    note: str = ""     # why the browser was used, shown to the model


def _headers(url: str) -> dict[str, str]:
    host = (urlparse(url).hostname or "").lower()
    ua = BOT_UA if host.endswith(HONEST_UA_HOSTS) else UA
    return {"User-Agent": ua, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": accept_language()}


def accept_language() -> str:
    """The user's language first, then English: every site used to be asked for its Turkish page."""
    from alice.i18n import locale

    tag = locale()
    short = tag.split("-")[0]
    return "en-US,en;q=0.9" if short == "en" else f"{tag},{short};q=0.9,en-US;q=0.8,en;q=0.7"


_META_CHARSET = re.compile(rb"<meta[^>]+?charset\s*=\s*[\"']?\s*([\w.:-]+)", re.I)


def _page_text(r: httpx.Response, ctype: str) -> str:
    """r.text, but a page that names its character set only inside the HTML is read with that one: httpx takes it for
    UTF-8, and the Turkish letters of a windows-1254 page were lost."""
    if "html" in ctype and not r.charset_encoding:
        m = _META_CHARSET.search(r.content[:8192])
        name = m[1].decode("ascii", "replace").lower() if m else ""
        if name and not name.startswith("utf"):
            try:  # browsers read iso-8859-9 as windows-1254, which has all of it and more
                return r.content.decode("cp1254" if name in ("iso-8859-9", "latin5") else name, errors="replace")
            except LookupError:
                pass
    return r.text


def fetch_page(url: str, allow_browser: bool = True, timeout: float = 30) -> Fetched:
    """Plain HTTP; if the response is a block/challenge/empty JS shell, render it in the stealth browser."""
    try:
        r = httpx.get(url, headers=_headers(url), follow_redirects=True, timeout=timeout)
    except httpx.HTTPError as e:
        # A dead host or refused connection will not work in a browser either; only a reset/timeout (often a WAF
        # dropping non-browser clients) is worth a browser attempt.
        if not allow_browser or isinstance(e, (httpx.ConnectError, httpx.InvalidURL, httpx.UnsupportedProtocol)):
            raise ToolError(f"indirilemedi: {e}") from e
        r = None
        why = f"indirilemedi: {e}"
    if r is not None:
        ctype = r.headers.get("content-type", "").lower()
        f = Fetched(r.status_code, str(r.url), ctype, r.content, _page_text(r, ctype) if _looks_textual(ctype, r.content) else "")
        if "html" not in ctype or not allow_browser:
            return f
        why = reader.detect_block(r.status_code, f.text)
        if not why:
            return f
    if not stealth.available():
        if r is None:
            raise ToolError(why)
        return f
    try:
        out = stealth.render(url)
    except stealth.RenderError as e:
        if r is None:
            raise ToolError(f"{why}; it couldn't be opened with the browser either ({e})") from e
        f.note = f"[plain request: {why}; opening with the browser failed too: {e}]"
        return f
    html_text = out["html"]
    # The browser's own error page ("can't reach this page") is not the site.
    if out["url"].startswith(("chrome-error:", "edge-error:", "about:")):
        if r is None:
            raise ToolError(f"{why}; the browser couldn't reach the site either")
        return f
    return Fetched(out["status"], out["url"], "text/html; charset=utf-8", html_text.encode("utf-8", "replace"),
                   html_text, via="browser", note=f"[the page was opened with a real browser: {why}]")


class WebFetch(Tool):
    name = "web_fetch"
    untrusted = True
    parallel_safe = True
    description = (
        "Fetches a URL and returns the page as Markdown (links numbered, listed at the end); JSON is "
        "formatted, a PDF becomes text. Nothing opens on screen; a page that blocks plain requests is"
        " read with a hidden browser.\n"
        "- With prompt, a small fast model answers it from the page: far fewer tokens on long pages.\n"
        "- Use URLs the user gave or a search or page returned; don't build one from memory, search "
        "instead.\n"
        "- A page too long for one call: go on with start. Several pages of a site: web_crawl.\n"
        "- Fails on pages behind a login: use browser, or the service's own tool. API calls (POST, "
        "headers): http_request."
    )
    parameters = obj({
        "url": {"type": "string", "description": "Full URL, e.g. 'https://tr.wikipedia.org/wiki/Ankara'."},
        "prompt": {"type": "string", "description": "What you want to learn from the page, e.g. 'installation steps' or "
                   "'price and availability'. If omitted, returns the page text."},
        "start": {"type": "integer", "description": "Character offset to start reading from (to continue a truncated page). "
                  "Default 0."},
        "raw": {"type": "boolean", "description": "true: return raw HTML without converting to text. Default false."},
    }, ["url"])

    risk = NETWORK

    def summary(self, args: dict[str, Any]) -> str:
        q = f" ({args['prompt'][:60]})" if args.get("prompt") else ""
        return f"{args.get('url', '')}{q}"

    def run(self, ctx: ToolContext, url: str, raw: bool = False, prompt: str | None = None,
            start: int = 0) -> ToolResult:
        if "://" not in url:
            url = "https://" + url
        key = ("fetch", url, raw)
        hit = cache_get(key)
        if hit is None:
            f = fetch_page(url, allow_browser=not raw)
            ctype = f.ctype
            refs = ""
            card: tuple[str, str] | None = None  # (title, description) of an HTML page, for the HUD page card
            if "pdf" in ctype or (not ctype and f.url.lower().endswith(".pdf")):
                body = _pdf_text(f.body)
            elif not f.text and not _looks_textual(ctype, f.body):
                # Images, zip, exe...: r.text used to return a pile of meaningless characters and flood the context.
                body = (f"[binary content: {ctype or 'type not given'}, {len(f.body)} bytes - can't be shown "
                        "as text. To download it use http_request with save_to.]")
            else:
                body = f.text
                if not raw and "html" in ctype:
                    page = reader.to_markdown(body, f.url)
                    title = f"# {page.title}\n\n" if page.title and not page.markdown.lstrip().startswith("# ") else ""
                    body = title + (page.markdown or html_to_text(f.text, main_only=True))
                    refs = reader.references(page.links)
                    card = (page.title or "", page.description or "")
                    if f.note:
                        body = f.note + "\n\n" + body
                elif not raw and "json" in ctype:
                    try:
                        body = json.dumps(json.loads(body), ensure_ascii=False, indent=1)
                    except ValueError:
                        pass  # not valid JSON: return the body as is
            hit = (f.status, f.url, body, refs, card)
            if f.status < 400:
                cache_put(key, hit)  # only successful downloads; failed pages may be retried
        status, final_url, body, refs, card = hit
        head = f"HTTP {status} {final_url}\n\n"
        start = max(0, int(start or 0))
        if prompt and status < 400 and (not start or start < len(body)):
            answer = _extract(ctx, final_url, body[start:] + refs, prompt)
            if answer:
                if start:
                    answer += f"\n\n[answered from character {start} of {len(body)} on]"
                if card and not start:
                    _page_card(card[0], final_url, body, answer)  # the small model's answer is already a summary
                return ToolResult(head + answer)
        if card and status < 400 and not start:
            _page_card(card[0], final_url, body, card[1])
        limit = int(ctx.config.agent.get("tool_output_chars", 12000))
        shown = _paginate(body, start, limit)
        # The link list belongs to what is shown: only the numbers that appear in this slice of the page.
        tail = reader.references([(u, t) if i in reader.used_links(shown) else ("", "")
                                  for i, (u, t) in enumerate(_links_of(refs), 1)], reader.used_links(shown)) if refs else ""
        return ToolResult(head + shown + tail, is_error=status >= 400)


def _page_card(title: str, url: str, text: str, summary: str) -> None:
    """A long HTML page read with web_fetch gets the same HUD card as a page read in the browser (alice/hud/views.py
    page_summary). Best effort: never slows or breaks the fetch."""
    try:
        from alice.hud import client, views

        if client.active:
            views.page_summary(title or (urlparse(url).hostname or ""), text, summary)
    except Exception:  # noqa: BLE001
        pass


def _links_of(refs: str) -> list[tuple[str, str]]:
    """Parse a references() block back into (url, text) by number (the cache stores the rendered block)."""
    out: dict[int, tuple[str, str]] = {}
    for m in re.finditer(r"^⟨(\d+)⟩ (\S+)(?: — (.*))?$", refs, re.M):
        out[int(m.group(1))] = (m.group(2), m.group(3) or "")
    return [out.get(i, ("", "")) for i in range(1, max(out, default=0) + 1)]


_TEXT_CTYPE = ("text/", "json", "xml", "javascript", "ecmascript", "html", "yaml", "toml", "csv",
               "x-www-form-urlencoded", "graphql", "sql")


def _looks_textual(ctype: str, data: bytes) -> bool:
    """If a text type is declared it is text. Otherwise (octet-stream, empty type) check the first bytes:
    if there is no NUL and they decode as UTF-8, call it text."""
    if any(t in ctype for t in _TEXT_CTYPE):
        return True
    head = data[:4096]
    if b"\0" in head:
        return False
    import codecs

    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except UnicodeDecodeError:
        return False
    return True


def _pdf_text(data: bytes) -> str:
    import tempfile
    from pathlib import Path

    from alice.tools.files import read_pdf

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "sayfa.pdf"
        p.write_bytes(data)
        return read_pdf(p, None, 400_000, "web_fetch goes no further: save the file with http_request save_to, "
                                          "then read it with read_file and pages")


def ddg_search(query: str, max_results: int = 8) -> list[dict[str, str]]:
    r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query}, headers={"User-Agent": UA},
                   timeout=20, follow_redirects=True)
    r.raise_for_status()
    results = []
    blocks = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)',
                        r.text, re.S)
    for href, title, rest in blocks:
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        if "duckduckgo.com/y.js" in href:
            continue  # ad
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        results.append({"title": _strip_tags(title), "url": href, "snippet": _strip_tags(snip.group(1)) if snip else ""})
        if len(results) >= max_results:
            break
    _check_bot_page(r, results)
    return results


# What a page that asks "are you a robot?" holds in place of results
_BOT_PAGE = ('anomaly-modal', 'id="challenge-form"', 'class="b_captcha', 'class="captcha', '/challenge/verify')


class BotPage(ValueError):
    """The engine didn't search: it showed a check for robots. Not the same as finding nothing, and not to be cached."""


def _check_bot_page(r: httpx.Response, results: list) -> None:
    if not results and (r.status_code == 202 or any(m in r.text for m in _BOT_PAGE)):
        raise BotPage("blocked: it showed a robot check instead of results")


def _strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def bing_search(query: str, max_results: int = 8) -> list[dict[str, str]]:
    """Fallback when DuckDuckGo shows a bot page or fails: Bing's HTML results page."""
    from alice.i18n import language

    r = httpx.get("https://www.bing.com/search", params={"q": query, "setlang": language()}, headers={"User-Agent": UA},
                  timeout=20, follow_redirects=True)
    r.raise_for_status()
    results = []
    for block in re.findall(r'<li class="b_algo"(.*?)</li>', r.text, re.S):
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not a:
            continue
        snip = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        results.append({"title": _strip_tags(a.group(2)), "url": html.unescape(a.group(1)),
                        "snippet": _strip_tags(snip.group(1)) if snip else ""})
        if len(results) >= max_results:
            break
    _check_bot_page(r, results)
    return results


def brave_search(query: str, key: str, max_results: int = 8) -> list[dict[str, str]]:
    r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": max_results},
                  headers={"Accept": "application/json", "X-Subscription-Token": key}, timeout=20)
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": _strip_tags(x.get("description", ""))}
            for x in (r.json().get("web") or {}).get("results", [])[:max_results]]


def _domain_ok(url: str, allowed: list[str], blocked: list[str]) -> bool:
    host = (urlparse(url).hostname or "").lower()
    match = lambda d: host == d.lower().lstrip(".") or host.endswith("." + d.lower().lstrip("."))  # noqa: E731
    if allowed and not any(match(d) for d in allowed):
        return False
    return not any(match(d) for d in blocked)


class WebSearch(Tool):
    name = "web_search"
    untrusted = True
    parallel_safe = True
    description = (
        "Searches the web and returns titles, URLs and snippets; nothing opens on screen. For current"
        " information, news, prices and what you don't know for sure; read a result with web_fetch.\n"
        "- When searching for recent information, use the current month and year.\n"
        "- allowed_domains / blocked_domains filter the results.\n"
        "- After answering from results, end with the links you used, as markdown links.\n"
        "- To show the search in the user's browser: windows action=navigate."
    )
    parameters = obj({
        "query": {"type": "string", "description": "Search query, e.g. 'Ankara weather tomorrow'."},
        "max_results": {"type": "integer", "description": "Maximum number of results to return. Default 8."},
        "allowed_domains": {"type": "array", "items": {"type": "string", "description": "Domain name."},
                            "description": "Only include results from these sites, e.g. [\"docs.python.org\"]."},
        "blocked_domains": {"type": "array", "items": {"type": "string", "description": "Domain name."},
                            "description": "Exclude results from these sites."},
    }, ["query"])

    risk = NETWORK

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("query", ""))

    def run(self, ctx: ToolContext, query: str, max_results: int = 8, allowed_domains: list[str] | None = None,
            blocked_domains: list[str] | None = None, quick: bool = False) -> ToolResult:
        """quick: somebody waits for the answer in a live conversation (alice/voice/one_model.py seen_args), see quick_search."""
        allowed = [d for d in (allowed_domains or []) if d]
        blocked = [d for d in (blocked_domains or []) if d]
        if quick and not allowed and not blocked:
            return ToolResult(quick_search(ctx, query, max_results))
        gkey = os.environ.get("GEMINI_API_KEY", "").strip()
        if gkey and not allowed and not blocked and ctx.config.agent.get("search_grounding", True):
            ckey = ("search", "gemini", query)
            try:
                res_g = cache_get(ckey)
                if res_g is None:
                    res_g = gemini_search(query, gkey, grounding_model(ctx))
                    cache_put(ckey, res_g)
                return ToolResult(format_grounded(res_g))
            except ValueError:
                pass  # quota/error: classic engines
        q = query + (f" site:{allowed[0]}" if len(allowed) == 1 and "site:" not in query else "")
        want = max_results * 3 if allowed or blocked else max_results
        key = os.environ.get("BRAVE_SEARCH_API_KEY") or ctx.config.agent.get("brave_api_key")
        engines = ([("brave", lambda: brave_search(q, key, want))] if key else []) + [
            ("duckduckgo", lambda: ddg_search(q, want)), ("bing", lambda: bing_search(q, want))]
        res: list[dict[str, str]] = []
        errors = []
        dropped: set[str] = set()  # found, but outside the domains asked for
        for name, fn in engines:
            ckey = ("search", name, q, want)  # note: `key` above is the Brave key
            try:
                raw_res = cache_get(ckey)
                if raw_res is None:
                    raw_res = fn()
                    cache_put(ckey, raw_res)
                res = [x for x in raw_res if _domain_ok(x["url"], allowed, blocked)][:max_results]
                dropped.update(x["url"] for x in raw_res if not _domain_ok(x["url"], allowed, blocked))
            except (httpx.HTTPError, ValueError) as e:
                errors.append(f"{name}: {e}")
                continue
            if res:
                break
        if not res:
            if len(errors) == len(engines):
                raise ToolError("search failed: " + "; ".join(errors))
            said = "no results"
            if dropped:
                said = (f"no results left: all {len(dropped)} found were removed by allowed_domains / blocked_domains; "
                        "search again without the filter or with other words")
            if errors:  # an engine that didn't answer may have had it
                said += " (not every engine answered: " + "; ".join(errors) + ")"
            return ToolResult(said)
        return ToolResult("\n\n".join(f"{i}. {r['title']}\n{r['url']}\n{r['snippet']}" for i, r in enumerate(res, 1)))


# Google search (Gemini grounding): the model searches Google, reads the results and writes a sourced summary.
# It is much more current and complete than scraping DuckDuckGo/Bing pages. If the quota runs out or it errors,
# it is not tried for a while and classic engines are used instead.
GROUNDING_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROUNDING_PROMPT = ("Search Google for this question and write what you find as a short, factual summary: at most 8 points, "
                    "keep dates, numbers, versions and names exactly; say when you're unsure; add no commentary.\n"
                    "Search: {query}")
_grounding = {"down_until": 0.0}
_no_level: set[str] = set()  # models that refused a thinking level


def grounding_model(ctx: ToolContext) -> str:
    return str(ctx.config.agent.get("grounding_model", "gemini-flash-latest"))


class NoSuchModel(ValueError):
    """The model isn't there, or doesn't take this request. It says nothing about Google search itself."""


def gemini_search(query: str, key: str, model: str, timeout: float = 25.0, prompt: str = GROUNDING_PROMPT,
                  optional: bool = False) -> dict[str, Any]:
    """{'text': summary, 'sources': [{'title', 'url'}], 'queries': [...]}; quota/error raises ValueError. optional: there is
    another model to ask, so one that isn't there raises NoSuchModel and doesn't turn Google search off."""
    if time.monotonic() < _grounding["down_until"]:
        raise ValueError("Google search is temporarily off (quota/error)")
    body: dict[str, Any] = {"contents": [{"role": "user", "parts": [{"text": prompt.format(query=query)}]}],
                            "tools": [{"google_search": {}}]}
    # Left alone, Flash thinks at "medium" before it writes, and a search is only read and summed up. Flash-Lite hardly
    # thinks and refuses the setting.
    if "lite" not in model and model not in _no_level:
        body["generationConfig"] = {"thinkingConfig": {"thinkingLevel": "low"}}
    try:
        r = httpx.post(GROUNDING_URL.format(model=model), headers={"x-goog-api-key": key}, json=body, timeout=timeout)
        if r.status_code == 400 and body.pop("generationConfig", None):  # an older model: it has no levels
            r = httpx.post(GROUNDING_URL.format(model=model), headers={"x-goog-api-key": key}, json=body, timeout=timeout)
            if r.status_code < 400:
                _no_level.add(model)
    except httpx.HTTPError as e:
        _grounding["down_until"] = time.monotonic() + 300
        raise ValueError(f"connection: {e}") from e
    if optional and r.status_code in (400, 404):
        raise NoSuchModel(f"HTTP {r.status_code}: {r.text[:160]}")
    if r.status_code >= 400:
        _grounding["down_until"] = time.monotonic() + (3600 if r.status_code == 429 else 900)
        raise ValueError(f"HTTP {r.status_code}: {r.text[:160]}")
    try:
        cand = (r.json().get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])).strip()
        meta = cand.get("groundingMetadata") or {}
    except (ValueError, AttributeError) as e:
        raise ValueError(f"malformed response: {e}") from e
    sources = [{"title": (c.get("web") or {}).get("title", ""), "url": (c.get("web") or {}).get("uri", "")}
               for c in meta.get("groundingChunks") or [] if c.get("web")]
    if not text or not sources:
        raise ValueError("Google search returned no results")
    return {"text": text, "sources": sources[:8], "queries": meta.get("webSearchQueries") or []}


def format_grounded(res: dict[str, Any]) -> str:
    src = "\n".join(f"{i}. {s['title']}\n{s['url']}" for i, s in enumerate(res["sources"], 1))
    return (f"Google search summary (Gemini, with sources):\n{res['text']}\n\nSources (web_fetch for details; "
            f"the title is the site's name):\n{src}")


# ------------------------------------------------------------------ for somebody who is waiting
# In a live conversation a question to the web took as long as Google's summary did, 10 s and more, and up to its timeout of
# 25 s, before the plain results were even asked for. Here everything is asked at once, and no one is waited for long.
QUICK_PROMPT = ("Search Google for this question and answer it in at most 3 short sentences: the facts asked for, with dates, numbers, "
                "versions and names exactly, and the date they are from when it matters. Say so when you're unsure; no commentary.\n"
                "Search: {query}")
QUICK = 4.0  # s for Google's summary; after that the plain results do, if there are any
QUICK_MOST = 10.0  # s for anything at all
LATE = "Google's summary is on its way"  # in a result: the same call again is no repeat (alice/voice/live.py _guard)
_asked: dict[tuple, "_Answers"] = {}  # searches under way: the same question again waits for the same answer


class _Answers:
    """What came of one question, from Google's summary and from the plain engines, each as it comes."""

    def __init__(self) -> None:
        self.changed = threading.Condition()
        self.google: dict[str, Any] | None = None
        self.plain: list[dict[str, str]] = []
        self.waiting = {"google": 1, "plain": 0}  # who has still to answer
        self.given = False  # the plain results were given already

    def came(self, who: str, got: Any) -> None:
        with self.changed:
            self.waiting[who] -= 1
            if got and who == "google":
                self.google = got
            elif got and not self.plain:
                self.plain = got
            self.changed.notify_all()

    def best(self, waited: float) -> str:
        """What there is to give after so many seconds: "google", "plain", "nothing", or "" to wait on."""
        if self.google:
            return "google"
        if self.plain and not self.given and (waited >= QUICK or not self.waiting["google"]):
            return "plain"
        return "nothing" if waited >= QUICK_MOST or not any(self.waiting.values()) else ""


def _ask(ctx: ToolContext, query: str, want: int, ckey: tuple) -> _Answers:
    out = _Answers()
    cfg = ctx.config.agent
    gkey = os.environ.get("GEMINI_API_KEY", "").strip()
    brave = os.environ.get("BRAVE_SEARCH_API_KEY") or cfg.get("brave_api_key")

    def google() -> dict[str, Any] | None:
        if not gkey or not cfg.get("search_grounding", True):
            return None
        model, light = grounding_model(ctx), str(cfg.get("grounding_quick_model", "gemini-flash-lite-latest") or "")
        got = None
        if light and light != model and light not in _missing:
            try:
                got = gemini_search(query, gkey, light, prompt=QUICK_PROMPT, optional=True)
            except NoSuchModel:
                _missing.add(light)
        if got is None:
            got = gemini_search(query, gkey, model, prompt=QUICK_PROMPT)
        cache_put(ckey, got)
        return got

    plain = ([lambda: brave_search(query, brave, want)] if brave else []) + [
        lambda: ddg_search(query, want), lambda: bing_search(query, want)]
    out.waiting["plain"] = len(plain)

    def run(who: str, fn: Any) -> None:
        got = None
        try:
            got = fn()
        except Exception as e:  # noqa: BLE001 - the others may still have it
            log.info("quick web search, %s: %s", who, str(e)[:200])
        finally:
            out.came(who, got)
            if who == "google":
                _asked.pop(ckey, None)

    _asked[ckey] = out
    for who, fn in [("google", google), *(("plain", f) for f in plain)]:
        threading.Thread(target=run, args=(who, fn), daemon=True, name=f"alice-search-{who}").start()
    return out


_missing: set[str] = set()  # light models that this key doesn't have


def quick_search(ctx: ToolContext, query: str, want: int = 8) -> str:
    """The first answer that will do. Google's summary has QUICK seconds; then the plain results are given, and the summary
    goes on: asked the same again, it is there."""
    ckey = ("search", "gemini-quick", " ".join(query.lower().split()))
    hit = cache_get(ckey)
    if hit is not None:
        return _quick_text(hit)
    t0 = time.monotonic()
    asked = _asked.get(ckey) or _ask(ctx, query, min(want, 5), ckey)
    with asked.changed:
        while not (what := asked.best(time.monotonic() - t0)):
            if ctx.cancelled():
                raise ToolError("stopped")
            asked.changed.wait(0.05)
        google, plain, late = asked.google, asked.plain, asked.waiting["google"] > 0
        asked.given = asked.given or what == "plain"
    log.info("quick web search: %s after %.1f s", what, time.monotonic() - t0)
    if what == "google" and google is not None:
        return _quick_text(google)
    if what == "plain":
        return ("Search results (titles and snippets, not checked):\n" + "\n".join(
            f"{i}. {r['title']} ({urlparse(r['url']).hostname or ''}): {r['snippet'][:300]}" for i, r in enumerate(plain, 1))
            + "\n\nAnswer from these only what they say plainly." + (
                f" If they don't answer it, say in a word that you are still looking and call web_search with exactly the same query again: {LATE}." if late else " If they don't answer it, say so."))
    raise ToolError("the search brought nothing" + (" in time" if any(asked.waiting.values()) else "") + "; tell the user so, don't answer from memory as if you had looked")


def _quick_text(res: dict[str, Any]) -> str:
    """Without the addresses: a live model has no use for eight long links, and each result stays in its short memory."""
    sites = list(dict.fromkeys(s["title"] for s in res["sources"] if s["title"]))[:5]
    return f"Google search summary:\n{res['text']}\n\nFrom: {', '.join(sites)}"


_ENV_RX = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env(s: str) -> str:
    """'${env:GITHUB_TOKEN}' -> environment variable; the key goes into the header without the model ever seeing it."""
    def sub(m: re.Match) -> str:
        if m.group(1) not in os.environ:
            raise ToolError(f"no such environment variable: {m.group(1)}")
        return os.environ[m.group(1)]
    return _ENV_RX.sub(sub, s)


def _json_arg(name: str, v: Any) -> Any:
    """Object parameters are JSON text in the schema (Gemini and some providers reject free-form objects); if
    the model still sends an object, accept it too."""
    if v is None or v == "" or not isinstance(v, str):
        return v if v != "" else None
    try:
        return json.loads(v)
    except ValueError as e:
        raise ToolError(f"{name} is not valid JSON: {e}") from e


MAX_REDIRECTS = 10
_REDIRECT_CODES = (301, 302, 303, 307, 308)


def _same_origin(a: httpx.URL, b: httpx.URL) -> bool:
    """Same scheme, host and port; an http -> https upgrade on the same host counts too (httpx keeps Authorization
    across that one as well)."""
    if a.host != b.host:
        return False
    if a.scheme == b.scheme:
        return a.port == b.port
    return a.scheme == "http" and b.scheme == "https" and a.port in (None, 80) and b.port in (None, 443)


def _redirect_to(r: httpx.Response) -> httpx.URL | None:
    if r.status_code not in _REDIRECT_CODES or not r.headers.get("location"):
        return None
    return r.url.join(r.headers["location"])


def _next_hop(r: httpx.Response, origin: httpx.URL, method: str, kw: dict[str, Any]) -> tuple[str, str] | str | None:
    """Requests that carry ${env:...} headers follow redirects here, one hop at a time. httpx drops only
    Authorization (and Cookie) when a redirect leaves the origin: an X-Api-Key style header with the user's secret
    went on to whatever host the server named. Returns None (not a redirect), the next (method, url) on the same
    origin, or the reason to stop when the redirect leaves it."""
    nxt = _redirect_to(r)
    if nxt is None:
        return None
    if not _same_origin(origin, nxt):
        return (f"the server redirected to {nxt.host}; not followed, because the request carries secret headers "
                f"(${{env:...}}) meant for {origin.host}. If that address is expected, call it directly.")
    if r.status_code == 303 or (r.status_code in (301, 302) and method == "POST"):
        method = "GET"
        kw.pop("json", None)
        kw.pop("content", None)
    return method, str(nxt)


class HttpRequest(Tool):
    name = "http_request"
    untrusted = True
    description = ("Makes an HTTP request (GET/POST/PUT/PATCH/DELETE) for calling REST APIs, triggering webhooks, sending JSON, "
                   "or downloading files. Use web_fetch instead when you only need to read a web page.\n"
                   "- Do not hardcode secrets; use '${env:NAME}' in headers or the URL and ALICE will expand it from environment variables.\n"
                   "- Pass save_to to save the response body directly to a file (file download).")
    parameters = obj({
        "url": {"type": "string", "description": "Full URL, e.g. 'https://api.github.com/repos/a/b'."},
        "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
                   "description": "HTTP method. Default GET."},
        "headers": {"type": "string", "description": "Request headers as a JSON object string, e.g. "
                    "'{\"Authorization\": \"Bearer ${env:TOKEN}\"}'."},
        "params": {"type": "string", "description": "URL query parameters as a JSON object string, e.g. '{\"q\": \"ankara\"}'."},
        "json": {"type": "string", "description": "JSON request body string, e.g. '{\"name\": \"x\"}' (sets Content-Type to "
                 "application/json automatically)."},
        "body": {"type": "string", "description": "Raw text request body (used instead of json)."},
        "save_to": {"type": "string", "description": "Save the response body to this file path (absolute or relative to the "
                    "working directory), e.g. 'downloads/setup.exe'."},
        "overwrite": {"type": "boolean", "description": "save_to: replace an existing file"},
        "timeout": {"type": "integer", "description": "Timeout in seconds. Default 30."},
    }, ["url"])

    risk = NETWORK

    def risk_for(self, args: dict[str, Any]) -> str:
        from alice.tools.base import DANGER, EXEC, WRITE

        if args.get("save_to"):
            from pathlib import Path

            from alice.permissions import is_system_path

            try:
                if is_system_path(Path(str(args["save_to"])).expanduser().resolve()):
                    return DANGER
            except (OSError, ValueError):
                return DANGER
            return WRITE
        # Requests that send data leave a trace outside: they are asked about in ask mode and disabled in plan mode.
        return NETWORK if str(args.get("method") or "GET").upper() in ("GET", "HEAD") else EXEC

    def summary(self, args: dict[str, Any]) -> str:
        to = f" -> {args['save_to']}" if args.get("save_to") else ""
        return f"{str(args.get('method') or 'GET').upper()} {args.get('url', '')}{to}"[:160]

    def run(self, ctx: ToolContext, url: str, method: str = "GET", headers: Any = None, params: Any = None,
            json: Any = None, body: str | None = None, save_to: str | None = None, timeout: int = 30,
            overwrite: bool = False) -> ToolResult:
        import json as jsonlib

        headers, params, json = (_json_arg(n, v) for n, v in (("headers", headers), ("params", params), ("json", json)))
        if "://" not in url:
            url = "https://" + url
        hdrs = {"User-Agent": "ALICE/1.0"}
        hdrs.update({str(k): _expand_env(str(v)) for k, v in (headers or {}).items()})
        kw: dict[str, Any] = {"headers": hdrs, "params": params or None, "timeout": max(1, min(int(timeout or 30), 600)),
                              "follow_redirects": True}
        if json is not None:
            kw["json"] = json
        elif body is not None:
            kw["content"] = body.encode("utf-8")
        method = method.upper()
        # If the URL has ${env:..}, show the template, not the expanded r.url, so the key does not reach the model.
        where = (lambda r: url) if _ENV_RX.search(url) else (lambda r: r.url)
        target = _expand_env(url)
        secret = any(_ENV_RX.search(str(v)) for v in (headers or {}).values())
        if secret:
            kw["follow_redirects"] = False  # followed by hand below, so the secret headers never leave the origin
        try:
            origin = httpx.URL(target)
        except httpx.InvalidURL as e:
            raise ToolError(f"invalid URL: {e}") from e
        try:
            if save_to:
                dest = ctx.resolve(save_to)
                if dest.exists() and not overwrite:
                    raise ToolError(f"{dest} is already there: save under another name, or pass overwrite=true if the user wants it replaced")
                dest.parent.mkdir(parents=True, exist_ok=True)
                for _ in range(MAX_REDIRECTS + 1):
                    with httpx.stream(method, target, **kw) as r:
                        hop = _next_hop(r, origin, method, kw) if secret else None
                        if hop is None:
                            return self._save(ctx, r, dest, where(r))
                    if isinstance(hop, str):
                        return ToolResult(f"HTTP {r.status_code} {where(r)}\n\n{hop}", is_error=True)
                    method, target = hop
                raise ToolError(f"more than {MAX_REDIRECTS} redirects")
            for _ in range(MAX_REDIRECTS + 1):
                r = httpx.request(method, target, **kw)
                hop = _next_hop(r, origin, method, kw) if secret else None
                if hop is None:
                    break
                if isinstance(hop, str):
                    return ToolResult(f"HTTP {r.status_code} {where(r)}\n\n{hop}", is_error=True)
                method, target = hop
            else:
                raise ToolError(f"more than {MAX_REDIRECTS} redirects")
        except httpx.HTTPError as e:
            raise ToolError(f"request failed: {type(e).__name__}: {e}") from e
        keep = ("content-type", "location", "retry-after", "x-ratelimit-remaining", "link", "etag")
        shown = "\n".join(f"{k}: {v}" for k, v in r.headers.items() if k.lower() in keep)
        text = r.text
        if "json" in r.headers.get("content-type", ""):
            try:
                text = jsonlib.dumps(r.json(), ensure_ascii=False, indent=1)
            except ValueError:
                pass  # not valid JSON: return the text as is
        limit = int(ctx.config.agent.get("tool_output_chars", 12000))
        return ToolResult(truncate(f"HTTP {r.status_code} {where(r)}\n{shown}\n\n{text}", limit),
                          is_error=r.status_code >= 400)

    @staticmethod
    def _save(ctx: ToolContext, r: httpx.Response, dest: Any, shown_url: Any) -> ToolResult:
        if r.status_code >= 400:
            r.read()
            return ToolResult(f"HTTP {r.status_code} {shown_url}\n\n{truncate(r.text, 2000)}", is_error=True)
        # Write to a side file first. Opening the target with "wb" up front deleted the existing file
        # if a download was cut off (network error, Durdur/Stop) it left a half-written file behind.
        tmp = dest.with_name(dest.name + ".part")
        size = 0
        try:
            with open(tmp, "wb") as f:
                for part in r.iter_bytes():
                    if ctx.cancelled():
                        raise ToolError("stopped by the user; the file was not saved")
                    f.write(part)
                    size += len(part)
            tmp.replace(dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return ToolResult(f"HTTP {r.status_code}: {size} bytes saved -> {dest}")


TOOLS = [WebFetch(), WebSearch(), HttpRequest()]
