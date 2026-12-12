"""Live session: the wrong-window warning before typing, and the screen frames sent to Gemini (#538)."""

from __future__ import annotations

import base64
import ctypes
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.tools import computer, imaging, outcome
from alice.tools.base import ToolResult
from alice.voice import live
from alice.voice.live import LiveSession, _to_jpeg, screen_frame


@pytest.fixture(autouse=True)
def no_filler_synth(monkeypatch, tmp_path):
    from alice.voice import fillers

    # Keep the session away from Gemini TTS and the real ~/.alice.
    monkeypatch.setattr(fillers, "gemini_fillers", lambda cfg, voice, key: fillers.Fillers(voice, None, tmp_path))


def _png_b64(size=(40, 30), color=(200, 30, 30), mode="RGB") -> str:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _jpeg(b64: str) -> Image.Image:
    raw = base64.b64decode(b64)
    assert raw[:3] == b"\xff\xd8\xff"  # JPEG start-of-image marker
    img = Image.open(io.BytesIO(raw))
    assert img.format == "JPEG"
    return img


# -- _wrong_target -------------------------------------------------------------------------------------------------


def _target(user: str, names=("WhatsApp", "Spotify", "Qt")):
    """Just the attributes _wrong_target reads, so the window check can be called without a full session."""
    return SimpleNamespace(names=lambda: list(names), _turn={"user": user})


@pytest.fixture
def windows(monkeypatch):
    """Fake the window lookup in alice.tools.outcome: a Windows desktop whose foreground window has a given title."""
    state = {"title": "WhatsApp", "calls": 0}

    def fake_windows():
        state["calls"] += 1
        if isinstance(state["title"], Exception):
            raise state["title"]
        return {} if state["title"] is None else {7: {"title": state["title"], "pid": 1}}

    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "foreground", lambda: 7)
    monkeypatch.setattr(outcome, "windows", fake_windows)
    return state


def _typing(text="Merhaba", action="type"):
    return {"name": "computer", "args": {"action": action, "text": text}}


def test_matching_foreground_window_lets_the_typing_through(windows):
    windows["title"] = "(3) WhatsApp - Mesajlar"
    assert LiveSession._wrong_target(_target("whatsapp'a merhaba yaz"), _typing()) is None
    assert windows["calls"] == 1


def test_different_foreground_window_gets_a_warning(windows):
    windows["title"] = "Claude"
    msg = LiveSession._wrong_target(_target("WhatsApp'a merhaba yaz"), _typing())
    assert msg is not None
    assert msg.startswith("NOT TYPED")
    assert "'Claude'" in msg and "WhatsApp" in msg
    assert "Spotify" not in msg  # only the apps the user named


def test_warning_names_every_app_the_user_said_and_trims_a_long_title(windows):
    windows["title"] = "x" * 200
    msg = LiveSession._wrong_target(_target("spotify'ı kapat ve whatsapp'a yaz"), _typing(action="send"))
    assert "WhatsApp, Spotify" in msg
    assert "'" + "x" * 80 + "'" in msg and "x" * 81 not in msg


@pytest.mark.parametrize("title", [None, "", Exception("enum failed")])
def test_no_foreground_window_means_no_warning(windows, title):
    windows["title"] = title  # nothing in front, an untitled window, or the lookup itself failing
    assert LiveSession._wrong_target(_target("whatsapp'a yaz"), _typing()) is None


def test_foreground_lookup_failure_means_no_warning(windows, monkeypatch):
    monkeypatch.setattr(outcome, "foreground", lambda: (_ for _ in ()).throw(OSError("no desktop")))
    assert LiveSession._wrong_target(_target("whatsapp'a yaz"), _typing()) is None


@pytest.mark.parametrize("fc", [
    {"name": "computer", "args": {"action": "click", "text": "Gönder"}},  # not a typing action
    {"name": "computer", "args": {"action": "type", "text": ""}},  # nothing to type
    {"name": "computer", "args": {"action": "type"}},
    {"name": "computer"},  # no args at all
    {"name": "computer", "args": None},
])
def test_only_typing_actions_with_text_are_checked(windows, fc):
    windows["title"] = "Claude"
    assert LiveSession._wrong_target(_target("whatsapp'a yaz"), fc) is None
    assert windows["calls"] == 0


@pytest.mark.parametrize("action", ["type", "set_text", "send", "write"])
def test_every_typing_action_is_checked(windows, action):
    windows["title"] = "Claude"
    assert LiveSession._wrong_target(_target("whatsapp'a yaz"), _typing(action=action))


def test_no_named_app_in_the_request_means_no_lookup(windows):
    windows["title"] = "Claude"
    # "Qt" is shorter than 3 letters, so "qt" inside the sentence is not a named app.
    assert LiveSession._wrong_target(_target("bunu qt ile yaz"), _typing()) is None
    assert LiveSession._wrong_target(_target("merhaba yaz"), _typing()) is None
    assert LiveSession._wrong_target(SimpleNamespace(names=lambda: ["WhatsApp"], _turn=None), _typing()) is None
    assert LiveSession._wrong_target(SimpleNamespace(names=lambda: ["WhatsApp"]), _typing()) is None
    assert windows["calls"] == 0


def test_known_names_failure_means_no_warning(windows):
    def broken():
        raise RuntimeError("config unreadable")

    windows["title"] = "Claude"
    s = SimpleNamespace(names=broken, _turn={"user": "whatsapp'a yaz"})
    assert LiveSession._wrong_target(s, _typing()) is None
    assert windows["calls"] == 0


def test_off_windows_the_window_is_not_checked(windows, monkeypatch):
    monkeypatch.setattr(outcome, "IS_WIN", False)
    windows["title"] = "Claude"
    assert LiveSession._wrong_target(_target("whatsapp'a yaz"), _typing()) is None
    assert windows["calls"] == 0


def test_wrong_window_stops_the_call_before_the_tool_runs(windows, monkeypatch):
    """Through the real call path: the warning goes back to the model and the typing never runs."""
    calls = []
    agent = SimpleNamespace(_enable_groups_for=lambda **k: None,
                            _execute_calls=lambda c: calls.append(c) or [ToolResult("yazıldı")])
    s = LiveSession(SimpleNamespace(data={"voice": {}}), agent)
    s.TOOL_TIMEOUT = 2
    s.names = lambda: ["WhatsApp"]
    s._new_turn()
    s._turn["user"] = "WhatsApp'a merhaba yaz"
    sent = []
    ws = SimpleNamespace(send=lambda d: sent.append(json.loads(d)))

    windows["title"] = "Claude"
    s._run_call(ws, {"id": "1", "name": "computer", "args": {"action": "type", "text": "Merhaba"}})
    result = sent[-1]["toolResponse"]["functionResponses"][0]["response"]["result"]
    assert result.startswith("NOT TYPED") and calls == []

    windows["title"] = "WhatsApp"
    s._run_call(ws, {"id": "2", "name": "computer", "args": {"action": "type", "text": "Merhaba!"}})
    assert len(calls) == 1
    assert sent[-1]["toolResponse"]["functionResponses"][0]["response"]["result"] == "yazıldı"


# -- _to_jpeg ------------------------------------------------------------------------------------------------------


def test_to_jpeg_turns_a_png_into_a_small_valid_jpeg():
    png = _png_b64((320, 200))
    out = _to_jpeg(png)
    img = _jpeg(out)
    assert img.size == (320, 200) and img.mode == "RGB"
    assert len(base64.b64decode(out)) < 20_000  # a small frame stays small
    r, g, b = img.getpixel((10, 10))
    assert r > 150 and g < 80 and b < 80  # still red after compression


@pytest.mark.parametrize("mode,color", [("RGBA", (0, 0, 255, 128)), ("L", 128), ("P", 3)])
def test_to_jpeg_converts_other_modes_to_rgb(mode, color):
    img = _jpeg(_to_jpeg(_png_b64((16, 16), color, mode)))
    assert img.mode == "RGB" and img.size == (16, 16)


@pytest.mark.parametrize("bad", ["", "not base64 !!", base64.b64encode(b"not an image").decode()])
def test_to_jpeg_returns_none_for_something_that_is_not_an_image(bad):
    assert _to_jpeg(bad) is None


# -- screen_frame --------------------------------------------------------------------------------------------------


class FakeShot:
    def __init__(self, width, height, bgr=(10, 20, 200)):
        self.size = (width, height)
        b, g, r = bgr
        self.bgra = bytes([b, g, r, 255]) * (width * height)


class FakeCapture:
    """Stands in for the mss object: monitors[0] is the whole desktop, then each screen."""

    def __init__(self, monitors, fail=False):
        self.monitors = monitors
        self.grabbed = []
        self.fail = fail
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def grab(self, mon):
        if self.fail:
            raise RuntimeError("XGetImage failed")
        self.grabbed.append(mon)
        return FakeShot(mon["width"], mon["height"])


PRIMARY = {"left": 0, "top": 0, "width": 640, "height": 360}
SECOND = {"left": 640, "top": 0, "width": 300, "height": 200}
DESKTOP = {"left": 0, "top": 0, "width": 940, "height": 360}


@pytest.fixture
def capture(monkeypatch):
    """Fake the screen capture (mss is never imported) and the DPI call, and start with no Windows API at all."""
    state = {"cap": FakeCapture([DESKTOP, PRIMARY, SECOND]), "dpi": 0}

    def fake_dpi():
        state["dpi"] += 1

    monkeypatch.setattr(imaging, "screen_capture", lambda: state["cap"])
    monkeypatch.setattr(computer, "_dpi_aware", fake_dpi)
    monkeypatch.delattr(ctypes, "windll", raising=False)
    return state


def _fake_windll(monkeypatch, rect):
    """A user32 whose foreground window sits at rect = (left, top, right, bottom)."""

    def get_window_rect(hwnd, ref):
        assert hwnd == 42
        r = ref._obj
        r.left, r.top, r.right, r.bottom = rect
        return 1

    user32 = SimpleNamespace(GetForegroundWindow=lambda: 42, GetWindowRect=get_window_rect)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)


def test_screen_frame_returns_none_when_the_screen_cannot_be_captured(capture, monkeypatch):
    def no_display():
        raise OSError("no display")

    monkeypatch.setattr(imaging, "screen_capture", no_display)
    assert screen_frame() is None


def test_screen_frame_returns_none_when_the_grab_fails(capture):
    capture["cap"].fail = True
    assert screen_frame() is None
    assert capture["cap"].closed


def test_screen_frame_without_window_api_uses_the_primary_screen(capture):
    img = _jpeg(screen_frame())
    assert capture["cap"].grabbed == [PRIMARY]
    assert capture["dpi"] == 1 and capture["cap"].closed
    assert img.size == (640, 360)  # under max_width: not resized
    r, g, b = img.getpixel((5, 5))
    assert r > 150 and b < 80  # BGRA bytes read back in the right order


def test_screen_frame_downscales_to_max_width_keeping_the_aspect(capture):
    img = _jpeg(screen_frame(max_width=320))
    assert img.size == (320, 180)


def test_screen_frame_picks_the_screen_the_foreground_window_is_on(capture, monkeypatch):
    _fake_windll(monkeypatch, (700, 20, 900, 120))  # centre (800, 70) is on the second screen
    img = _jpeg(screen_frame())
    assert capture["cap"].grabbed == [SECOND]
    assert img.size == (300, 200)


def test_screen_frame_window_off_every_screen_falls_back_to_primary(capture, monkeypatch):
    _fake_windll(monkeypatch, (-500, -500, -300, -300))
    _jpeg(screen_frame())
    assert capture["cap"].grabbed == [PRIMARY]


def test_screen_frame_window_api_failure_falls_back_to_primary(capture, monkeypatch):
    def boom():
        raise OSError("access denied")

    user32 = SimpleNamespace(GetForegroundWindow=boom, GetWindowRect=lambda *a: 0)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    _jpeg(screen_frame())
    assert capture["cap"].grabbed == [PRIMARY]


def test_screen_frame_returns_none_without_pillow(capture, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_pil(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("No module named 'PIL'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pil)
    assert screen_frame() is None
    assert capture["cap"].grabbed == []



def test_this_file_tests_the_real_screen_frame():
    # tests/test_live.py swaps screen_frame for a stub in every test; this file keeps the real function.
    assert live.screen_frame is screen_frame
