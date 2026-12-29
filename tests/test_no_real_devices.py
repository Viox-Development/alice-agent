"""conftest.py keeps the tests away from this computer's media keys, volume, clipboard and media session."""

from __future__ import annotations

import ctypes
import types

from alice.core.clipwatch import ClipWatch
from alice.extras import media, nowplaying


def test_media_keys_reach_nothing(monkeypatch):
    sent = []
    fake = types.SimpleNamespace(user32=types.SimpleNamespace(keybd_event=lambda *a: sent.append(a)))
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    monkeypatch.setattr(media.sys, "platform", "win32")
    media.key("play_pause")
    assert sent == []


def test_the_clipboard_is_one_in_memory():
    import pyperclip

    pyperclip.copy("an example line")
    assert ClipWatch._paste() == "an example line"
    assert pyperclip.__spec__.origin is None
    pyperclip.copy("")


def test_there_is_no_media_session(monkeypatch):
    monkeypatch.setattr(nowplaying.sys, "platform", "win32")
    assert nowplaying.now() is None
