"""Only the page ALICE opened gets the microphone from ALICE's window (alice/app/window.py)."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace as NS

import pytest

from alice.app import window

PAGE = "http://127.0.0.1:51234/live?t=secret&win=1"


@pytest.mark.parametrize("asked, page, yes", [
    ("http://127.0.0.1:51234/", PAGE, True),
    ("HTTP://127.0.0.1:51234/", PAGE, True),
    ("http://127.0.0.1:51235/", PAGE, False),  # another program on this computer
    ("https://127.0.0.1:51234/", PAGE, False),
    ("https://example.com/", PAGE, False),
    ("http://127.0.0.1:51234.example.com/", PAGE, False),
    ("http://127.0.0.1:51234@example.com/", PAGE, False),
    ("", PAGE, False),
    ("https://example.com/", "https://example.com/", False)])  # not even when the window itself was sent there
def test_who_gets_the_microphone(asked, page, yes):
    assert window.microphone_answer(asked, page) is yes


class Event(list):
    def __iadd__(self, f):
        self.append(f)
        return self


@pytest.fixture
def webview2(monkeypatch):
    for name in ("Microsoft", "Microsoft.Web", "Microsoft.Web.WebView2", "Microsoft.Web.WebView2.Core"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    core = sys.modules["Microsoft.Web.WebView2.Core"]
    core.CoreWebView2PermissionKind = NS(Microphone=1, Camera=2)
    core.CoreWebView2PermissionState = NS(Default=0, Allow=1, Deny=2)
    monkeypatch.setattr(sys, "platform", "win32")
    wv = NS(CoreWebView2InitializationCompleted=Event(), CoreWebView2=NS(PermissionRequested=Event()))
    return wv, NS(events=NS(before_show=Event()), native=NS(browser=NS(webview=wv)))


def test_the_window_answers_for_the_microphone_and_for_nothing_else(webview2):
    wv, win = webview2
    page = {"url": PAGE}
    assert window.allow_microphone(win, lambda: page["url"])
    win.events.before_show[0]()
    wv.CoreWebView2InitializationCompleted[0](wv, NS(IsSuccess=True))
    ask = wv.CoreWebView2.PermissionRequested[0]

    def answer(kind, uri):
        a = NS(PermissionKind=kind, Uri=uri, State=0, SavesInProfile=True)
        ask(None, a)
        return a.State, a.SavesInProfile

    assert answer(1, "http://127.0.0.1:51234/") == (1, False)
    assert answer(1, "https://example.com/") == (2, False)
    assert answer(2, "http://127.0.0.1:51234/") == (0, True)  # the camera: asked as before
    page["url"] = "http://127.0.0.1:60000/?t=x"  # the core came back at another address
    assert answer(1, "http://127.0.0.1:60000/")[0] == 1 and answer(1, "http://127.0.0.1:51234/")[0] == 2


def test_an_old_pywebview_or_another_system_asks_as_before(webview2, monkeypatch):
    assert window.allow_microphone(NS(), lambda: PAGE) is False
    monkeypatch.setattr(sys, "platform", "darwin")
    assert window.allow_microphone(webview2[1], lambda: PAGE) is False
