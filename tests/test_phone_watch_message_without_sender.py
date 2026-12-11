"""Spoken phone messages: a notification that has a text line but no sender (title) used to be read as
"WhatsApp, : selam" because only the ends of the joined string were trimmed."""

from __future__ import annotations

import pytest

from alice.home.phone_watch import PhoneWatch


def spoken(title, text):
    w = PhoneWatch(lambda x: True, read=lambda: [], clock=lambda: 0.0)
    w.handle([], 0)
    return w.handle([{"app": "com.whatsapp", "title": title, "text": text}], 1)


@pytest.mark.parametrize("title, text, said", [
    ("", "selam", "WhatsApp, selam"),
    ("   ", "selam", "WhatsApp, selam"),
    ("Ahmet", "", "WhatsApp, Ahmet"),
    ("Ahmet", "selam", "WhatsApp, Ahmet: selam"),
])
def test_spoken_message_parts(title, text, said):
    assert spoken(title, text) == [said]
