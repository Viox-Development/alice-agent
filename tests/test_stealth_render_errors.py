"""The stealth renderer reports every failure as RenderError, so web_fetch can fall back to the plain response when
the browser can't start, the tab can't be opened or the renderer dies mid-page. Nothing starts a browser."""

from __future__ import annotations

import httpx
import pytest
from websockets.exceptions import ConnectionClosedError

from alice.tools import stealth, web

REAL_RENDER = stealth.render  # conftest replaces it for every test


@pytest.fixture
def renderer(monkeypatch):
    monkeypatch.setattr(stealth, "render", REAL_RENDER)
    monkeypatch.setattr(stealth, "_proc", None)


def _fail_with(monkeypatch, exc):
    def boom(url, timeout, scroll):
        raise exc

    monkeypatch.setattr(stealth, "_render", boom)


@pytest.mark.parametrize("exc,text", [
    (FileNotFoundError(2, "No such file or directory", "/usr/bin/chromium"), "FileNotFoundError"),
    (PermissionError(13, "Permission denied"), "PermissionError"),
    (ConnectionRefusedError(111, "Connection refused"), "Connection refused"),
    (ConnectionClosedError(None, None), "ConnectionClosedError"),
    (TimeoutError(), "TimeoutError"),
    (KeyError("webSocketDebuggerUrl"), "webSocketDebuggerUrl"),
])
def test_every_failure_becomes_a_render_error(renderer, monkeypatch, exc, text):
    _fail_with(monkeypatch, exc)
    with pytest.raises(stealth.RenderError, match=text) as info:
        stealth.render("https://x.test/")
    assert info.value.__cause__ is exc


def test_a_render_error_passes_through_unchanged(renderer, monkeypatch):
    err = stealth.RenderError("the hidden browser did not open")
    _fail_with(monkeypatch, err)
    with pytest.raises(stealth.RenderError) as info:
        stealth.render("https://x.test/")
    assert info.value is err


def test_a_browser_that_cannot_start_is_a_render_error(renderer, monkeypatch):
    import alice.app.builtin_browser as bbm

    monkeypatch.setattr(bbm, "find_chromium", lambda: "/gone/chromium")

    def no_exe(*a, **kw):
        raise FileNotFoundError(2, "No such file or directory", "/gone/chromium")

    monkeypatch.setattr(stealth.subprocess, "Popen", no_exe)
    with pytest.raises(stealth.RenderError, match="No such file"):
        stealth.render("https://x.test/")
    assert not stealth._running()


def test_web_fetch_falls_back_to_the_plain_page_when_the_renderer_dies(renderer, monkeypatch):
    """A blocked page goes to the renderer; when the renderer's socket closes mid-page, the plain answer is kept."""
    _fail_with(monkeypatch, ConnectionClosedError(None, None))
    monkeypatch.setattr(stealth, "available", lambda: True)
    blocked = "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>"
    monkeypatch.setattr(web.httpx, "get", lambda url, **kw: httpx.Response(
        403, text=blocked, headers={"content-type": "text/html"}, request=httpx.Request("GET", url)))
    f = web.fetch_page("https://x.test/")
    assert f.via == "http" and f.status == 403
    assert "opening with the browser failed too" in f.note and "ConnectionClosedError" in f.note
