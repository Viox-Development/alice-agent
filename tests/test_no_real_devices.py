"""conftest.py keeps the tests away from this computer's media keys, volume, clipboard, media session,
lock, sleep, screen, shutdown timer and Startup folder. Nothing here calls a real one: each test first looks at what
it would call."""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import types
from pathlib import Path

import pytest

from alice.core import service
from alice.core.clipwatch import ClipWatch
from alice.extras import media, nowplaying
from alice.home import pc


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


def _fake(function) -> bool:
    """Defined in conftest.py, so calling it reaches nothing."""
    return Path(function.__code__.co_filename).name == "conftest.py"


def test_commands_of_the_computer_are_fakes():
    for function in (pc.run, media._run, nowplaying._playerctl, nowplaying._osascript):
        assert _fake(function)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows calls")
def test_windows_lock_sleep_and_screen_calls_are_fakes():
    w = ctypes.windll
    for function in (w.user32.LockWorkStation, w.user32.PostMessageW, w.powrprof.SetSuspendState,
                     w.dxva2.SetVCPFeature):
        assert _fake(function)


def test_the_startup_folder_is_a_temporary_one():
    temp = Path(tempfile.gettempdir()).resolve().parent  # of this process (conftest.py)
    assert temp.name.startswith("alice-tests-")
    for name in ("APPDATA", "XDG_CONFIG_HOME"):
        assert Path(os.environ[name]).resolve().is_relative_to(temp)
    if sys.platform != "darwin":
        assert service.autostart_path().resolve().is_relative_to(temp)
