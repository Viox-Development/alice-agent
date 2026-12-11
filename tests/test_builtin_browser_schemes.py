"""Built-in browser: addresses with schemes that run script or read local files are refused before they reach the
browser, from the panel's address bar, a new tab and the preview tool alike."""

from __future__ import annotations

import pytest

from alice.app import builtin_browser as bbm
from alice.tools.base import ToolContext, ToolError
from alice.tools.preview import Preview
from tests.conftest import make_config

BLOCKED = [
    "file:///etc/passwd", "FILE:///C:/Windows/win.ini", "file:C:/x.html", "javascript:alert(1)", "JavaScript:void(0)",
    "  javascript:alert(1)", "\x01javascript:alert(1)", "java\tscript:alert(1)", "java\nscript:alert(1)",
    "data:text/html,<script>alert(1)</script>", "DATA:text/html;base64,PHNjcmlwdD4=", "vbscript:msgbox(1)",
    "view-source:file:///etc/passwd",
]


@pytest.mark.parametrize("raw", BLOCKED)
def test_blocked_schemes_are_refused(raw):
    with pytest.raises(bbm.BrowserError, match="does not open"):
        bbm._normalize(raw)


@pytest.mark.parametrize("raw,url", [
    ("example.com", "https://example.com"), ("localhost:5173", "http://localhost:5173"),
    ("http://x.test/a", "http://x.test/a"), ("https://x.test/file:a", "https://x.test/file:a"),
    ("about:blank", "about:blank"), ("myhost:8080/app", "http://myhost:8080/app"),
    ("javascript tutorial", "https://www.google.com/search?q=javascript+tutorial"),
    ("data science", "https://www.google.com/search?q=data+science"),
    ("files.example.com/a", "https://files.example.com/a"),
])
def test_ordinary_addresses_still_open(raw, url):
    assert bbm._normalize(raw) == url


@pytest.mark.parametrize("raw,scheme", [
    ("HTTPS://x", "https"), ("java\tscript:x", "javascript"), ("\x00 file:x", "file"), ("x.com/a:b", ""),
    ("1http:x", ""), ("a b:c", ""), (":x", ""), ("noscheme", ""), ("svn+ssh://h", "svn+ssh"),
])
def test_scheme_is_read_like_the_browser_reads_it(raw, scheme):
    assert bbm._scheme(raw) == scheme


class _NoBrowser(bbm.BuiltinBrowser):
    """Any call that would reach the browser fails the test: the address must be refused first."""

    def page(self):
        raise AssertionError("navigate reached the browser")

    def _http(self, path, method="GET"):
        raise AssertionError(f"new_tab reached the browser: {path}")

    def start(self):
        raise AssertionError("start was called")


def test_new_tab_refuses_before_touching_the_browser(tmp_path):
    bb = _NoBrowser(profile=tmp_path / "profile")
    with pytest.raises(bbm.BrowserError):
        bb.new_tab("file:///etc/passwd")
    with pytest.raises(bbm.BrowserError):
        bb.new_tab("javascript:alert(document.cookie)")


def test_navigate_refuses_a_blocked_scheme(tmp_path, monkeypatch):
    bb = bbm.BuiltinBrowser(profile=tmp_path / "profile")
    sent = []

    class Conn:
        def send(self, method, params=None, timeout=15.0):
            sent.append((method, params))
            return {}

    monkeypatch.setattr(bb, "page", lambda: (Conn(), {}))
    with pytest.raises(bbm.BrowserError):
        bb.navigate("file:///etc/passwd")
    assert sent == []
    assert bb.navigate("example.com") == "https://example.com"
    assert sent == [("Page.navigate", {"url": "https://example.com"})]


def test_preview_tool_reports_a_blocked_scheme_as_a_tool_error(tmp_path):
    class Fake:
        def navigate(self, url):
            return bbm._normalize(url)

    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))
    ctx.state["builtin_browser"] = lambda: Fake()
    with pytest.raises(ToolError, match="does not open file:"):
        Preview().run(ctx, "open", url="file:///etc/passwd")
