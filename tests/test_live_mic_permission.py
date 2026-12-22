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
    monkeypatch.setattr(sys, "platform", "linux")
    assert window.allow_microphone(webview2[1], lambda: PAGE) is False


# --- macOS: WebKit asks the window's delegate (#1661) ---
def origin(url):
    scheme, rest = url.split("://")
    host, port = rest.split(":")
    return NS(protocol=lambda: scheme, host=lambda: host, port=lambda: int(port))


@pytest.fixture
def cocoa(monkeypatch):
    """pywebview's and pyobjc's parts that are used, without a Mac."""
    class Delegate:
        has: list[str] = []

        @classmethod
        def instancesRespondToSelector_(cls, name):  # noqa: N802
            return name in cls.has

    def add(cls, methods):
        for m in methods:
            setattr(cls, m.__name__, m)
            cls.has = [*cls.has, m.__name__.replace("_", ":")]

    views = {"live": NS(uid="live", webview="view-live"), "main": NS(uid="main", webview="view-main")}
    get = lambda attr, v: next((i for i in views.values() if getattr(i, attr) == v), None)  # noqa: E731
    for name in ("webview", "webview.platforms", "webview.platforms.cocoa", "objc"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    sys.modules["webview.platforms.cocoa"].BrowserView = NS(BrowserDelegate=Delegate, get_instance=get)
    sys.modules["objc"].classAddMethods = add
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(window, "_mac_pages", {})
    return Delegate


def test_on_a_mac_only_alices_page_gets_the_microphone_unasked(cocoa):
    page = {"url": PAGE}
    assert window.allow_microphone(NS(uid="live"), lambda: page["url"])
    assert window.allow_microphone(NS(uid="main"), lambda: "http://127.0.0.1:7000/?t=x")
    assert cocoa.has == [window._MAC_ASKED]  # added once, under the name WebKit looks for

    def answer(view, url, kind=1):
        said = []
        cocoa().webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_(
            view, origin(url), None, kind, said.append)
        return said

    assert answer("view-live", "http://127.0.0.1:51234") == [1]
    assert answer("view-main", "http://127.0.0.1:7000") == [1]
    assert answer("view-main", "http://127.0.0.1:51234") == [0]  # another window's page
    assert answer("view-live", "https://example.com:443") == [0]  # the system asks
    assert answer("view-live", "http://127.0.0.1:51234", kind=0) == [0]  # the camera
    assert answer("view-live", "http://127.0.0.1:51234", kind=2) == [0]  # the camera with it
    assert answer("view-gone", "http://127.0.0.1:51234") == [0]
    page["url"] = "http://127.0.0.1:60000/?t=x"  # the core came back at another address
    assert answer("view-live", "http://127.0.0.1:60000") == [1]


def test_on_a_mac_a_decision_is_always_given(cocoa):
    def broken():
        raise RuntimeError("no address")

    assert window.allow_microphone(NS(uid="live"), broken)
    assert window._mac_decision(NS(uid="live"), origin("http://127.0.0.1:51234"), 1) == 0


def test_on_a_mac_a_pywebview_with_its_own_answer_is_left_alone(cocoa):
    cocoa.has = [window._MAC_ASKED]
    assert window.allow_microphone(NS(uid="live"), lambda: PAGE) is False
    sys.modules["webview.platforms.cocoa"].BrowserView = NS()  # and one without that part
    assert window.allow_microphone(NS(uid="live"), lambda: PAGE) is False
