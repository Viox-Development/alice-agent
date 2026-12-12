"""The hidden renderer's errors go to the model as tool results, so they are plain English."""
from __future__ import annotations

import json

import pytest

from alice.tools import stealth


class _SlowSocket:
    def __init__(self, replies):
        self.sent, self.replies = [], list(replies)

    def send(self, raw):
        self.sent.append(json.loads(raw))

    def recv(self, timeout=None):
        if self.replies:
            return self.replies.pop(0)
        raise TimeoutError


def _tab(replies=()):
    tab = object.__new__(stealth._Tab)
    tab.ws, tab._n, tab.inflight = _SlowSocket(replies), 0, set()
    return tab


def test_a_call_with_no_answer_says_so_in_english():
    with pytest.raises(stealth.RenderError, match=r"^Page\.navigate did not answer$"):
        _tab().send("Page.navigate", {"url": "https://example.com"}, timeout=0.05)


def test_an_answer_to_the_call_is_returned():
    tab = _tab([json.dumps({"id": 1, "result": {"frameId": "f"}})])
    assert tab.send("Page.navigate", {"url": "https://example.com"}) == {"frameId": "f"}
