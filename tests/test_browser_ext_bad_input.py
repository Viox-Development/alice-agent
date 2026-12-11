"""browser_ext.py with input it can't use: window measurements that don't make sense or a point outside the page
must not move the real mouse to the screen corner, and a malformed message from the extension must not drop the
connection. No browser, socket or input device is used."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json

import pytest

from alice.tools import browser_ext, computer
from alice.tools.base import ToolError

PLACE = {"left": 10, "top": 20, "width": 100, "height": 30, "sx": 0, "sy": 0, "ow": 1000, "oh": 800, "iw": 1000,
         "ih": 720, "dpr": 1.0, "visible": True}


def test_a_point_inside_the_page_maps_to_the_screen():
    assert browser_ext._viewport_point(PLACE, 100, 50) == (100, 130)
    assert browser_ext._viewport_point(PLACE, 0, 0) == (0, 80)
    assert browser_ext._viewport_point(PLACE, 1000, 720) == (1000, 800)  # the far edge still counts
    assert browser_ext._viewport_point({**PLACE, "dpr": "1.5", "sx": "10"}, 2, 2) == (18, 123)  # numbers as text


@pytest.mark.parametrize("over", [
    {"dpr": 0}, {"dpr": -1}, {"dpr": float("nan")}, {"dpr": float("inf")}, {"sx": float("inf")},
    {"iw": 0}, {"ih": 0}, {"ow": 900}, {"oh": 700},  # narrower or lower than its own page
    {"oh": 2000},  # a "toolbar" over 1000 px: the measurement is unreliable
])
def test_window_measurements_that_make_no_sense_give_no_point(over):
    assert browser_ext._viewport_point({**PLACE, **over}, 100, 50) is None


@pytest.mark.parametrize("x, y", [(-1, 50), (100, -1), (1001, 50), (100, 721), (5000, -300),
                                  (float("nan"), 1), ("a", 1), (None, 1)])
def test_a_point_outside_the_page_gives_no_point(x, y):
    assert browser_ext._viewport_point(PLACE, x, y) is None


def test_the_mouse_refuses_instead_of_clicking_the_screen_corner(monkeypatch):
    clicks = []
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)

    class FakePyAutoGUI:
        @staticmethod
        def click(*a, **k):
            clicks.append(a)

    monkeypatch.setattr(computer, "_pyautogui", FakePyAutoGUI)  # _pyautogui() then gives an instance

    class Hub:
        connected = True

        def call(self, method, _timeout=15.0, **p):
            if method == "run" and p["fn"] == "place":
                return {**PLACE, "dpr": 0}  # a page in the middle of a zoom change reported devicePixelRatio 0
            return {"id": p.get("tabId"), "url": "", "title": ""}

    s = browser_ext.ExtBrowserSession(Hub())
    page = s.page_for({"id": 1})
    monkeypatch.setattr(page, "os_focus", lambda: True)
    with pytest.raises(ToolError, match="isn't visible"):
        page.mouse.click(100, 50)
    assert clicks == []


class FakeWs:
    def __init__(self, messages):
        self.messages = list(messages)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.messages:
            raise StopAsyncIteration
        return self.messages.pop(0)

    async def close(self):
        pass


@pytest.mark.parametrize("bad", ["null", "5", '"text"', "[1, 2]", '{"id": [1], "result": 1}', '{"id": "1"}',
                                 '{"hello": null}', '{"hello": "x"}'])
def test_a_malformed_message_is_skipped_and_the_connection_stays(bad):
    h = browser_ext.ExtHub(0)
    fut = concurrent.futures.Future()
    h.pending = {1: fut}
    seen = []

    class Ws(FakeWs):
        async def __anext__(self):
            if not self.messages:
                seen.append(h.connected)  # still connected after the bad message
            return await super().__anext__()

    asyncio.run(h._handle(Ws([bad, json.dumps({"id": 1, "result": "answer"})])))
    assert fut.result() == "answer"  # the call after the bad message was still answered
    assert seen == [True]
    assert isinstance(h.info, dict)
