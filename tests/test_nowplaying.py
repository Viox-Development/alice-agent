"""Now playing: reads the Windows media session, controls that exact app, and shows track changes on the HUD."""

from __future__ import annotations

import subprocess

import pytest

from alice.extras import nowplaying
from alice.extras.nowplaying import _osascript, _playerctl  # the real ones: conftest.py fakes them
from alice.tools.base import ToolContext
from tests.conftest import make_config


def test_app_names_are_readable():
    assert nowplaying.app_name("sonora.exe") == "Sonora"
    assert nowplaying.app_name("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == "Spotify"
    assert nowplaying.app_name("C:/x/Foo.exe") == "Foo"


def test_describe():
    n = {"app": "Sonora", "title": "Dünyanın Sonuna Doğmuşum", "artist": "maNga", "status": "paused"}
    assert nowplaying.describe(n) == "maNga – Dünyanın Sonuna Doğmuşum (Sonora, paused)"
    assert "nothing connected to media control" in nowplaying.describe(None)


def test_watcher_announces_only_track_changes_while_playing():
    shown = []
    track = {"title": "A", "artist": "X", "status": "playing", "app": "Spotify"}
    w = nowplaying.Watcher(shown.append, read=lambda: dict(track))
    assert not w.tick()  # a song already playing at startup is not announced
    assert not w.tick()  # same song
    track["title"] = "B"
    assert w.tick() and shown[-1]["title"] == "B"
    track.update(title="C", status="paused")
    assert not w.tick()  # do not announce while paused


def test_media_tool_controls_the_playing_app_and_reports_result(monkeypatch, tmp_path):
    from alice.extras import media
    from alice.tools import extras

    calls = []
    monkeypatch.setattr(nowplaying, "control", lambda a: calls.append(a) or True)
    monkeypatch.setattr(nowplaying, "now", lambda: {"app": "Sonora", "title": "B", "artist": "X", "status": "playing"})
    monkeypatch.setattr(media, "key", lambda *a: (_ for _ in ()).throw(AssertionError("tuşa düşmemeli")))
    import time

    monkeypatch.setattr(time, "sleep", lambda s: None)
    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))
    assert extras.Media().run(ctx, "next").text == "done; now: X – B (Sonora, playing)"
    assert calls == ["next"]
    assert extras.Media().run(ctx, "now").text == "X – B (Sonora, playing)"
    monkeypatch.setattr(nowplaying, "control", lambda a: False)  # no session: falls back to the media key
    monkeypatch.setattr(media, "key", lambda a, t=1: "tamam")
    assert extras.Media().run(ctx, "play_pause").text == "tamam"


# ---------- Linux: MPRIS through playerctl ----------


@pytest.fixture
def playerctl(monkeypatch):
    """Fake playerctl on Linux: replies maps the first argument to (returncode, stdout)."""
    monkeypatch.setattr(nowplaying, "_playerctl", _playerctl)
    monkeypatch.setattr(nowplaying.sys, "platform", "linux")
    monkeypatch.setattr(nowplaying.shutil, "which", lambda n: "/usr/bin/playerctl" if n == "playerctl" else None)
    calls = []

    def make(replies):
        def run(cmd, **kw):
            calls.append(cmd[1:])
            code, out = replies.get(cmd[1], (1, ""))
            return subprocess.CompletedProcess(cmd, code, out, "" if code == 0 else "No players found")

        monkeypatch.setattr(nowplaying.subprocess, "run", run)
        return calls
    return make


def test_linux_now_reads_playerctl_metadata(playerctl):
    sep = nowplaying.SEP
    calls = playerctl({"metadata": (0, sep.join(["spotify", "Playing", "Sen Ağlama", "maNga", "Sen Ağlama"]) + "\n")})
    n = nowplaying.now()
    assert n == {"app": "Spotify", "title": "Sen Ağlama", "artist": "maNga", "album": "Sen Ağlama",
                 "status": "playing"}
    assert calls == [["metadata", "--format", nowplaying.NOW_FORMAT]]
    assert nowplaying.describe(n) == "maNga – Sen Ağlama (Spotify, playing)"


def test_linux_now_without_player_or_playerctl_is_none(playerctl, monkeypatch):
    playerctl({})  # "No players found", exit code 1
    assert nowplaying.now() is None
    assert nowplaying.parse_playerctl("garbage") is None
    monkeypatch.setattr(nowplaying.shutil, "which", lambda n: None)
    assert nowplaying.now() is None and nowplaying.control("next") is False


def test_linux_control_maps_actions_to_playerctl(playerctl):
    calls = playerctl({"play-pause": (0, ""), "next": (0, ""), "pause": (1, "")})
    assert nowplaying.control("play_pause") is True
    assert nowplaying.control("next") is True
    assert nowplaying.control("pause") is False  # no player: the caller falls back to the media keys
    assert nowplaying.control("bogus") is False
    assert calls == [["play-pause"], ["next"], ["pause"]]


def test_parse_playerctl_reads_paused_and_unknown_states():
    sep = nowplaying.SEP
    assert nowplaying.parse_playerctl(sep.join([" vlc ", "Paused", " Intro ", "", ""])) == {
        "app": "VLC", "title": "Intro", "artist": "", "album": "", "status": "paused"}
    assert nowplaying.parse_playerctl(sep.join(["mpv", "", "t", "a", "b"]))["status"] == "unknown"
    assert nowplaying.parse_playerctl(None) is None
    assert nowplaying.parse_playerctl(sep.join(["too", "few"])) is None


@pytest.mark.parametrize("status", ["Playing", "Paused"])
def test_linux_now_and_control_with_playerctl_faked(monkeypatch, status):
    sep = nowplaying.SEP
    monkeypatch.setattr(nowplaying.sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(nowplaying, "_playerctl",
                        lambda *a: calls.append(a) or sep.join(["firefox", status, "Clip", "Channel", ""]))
    assert nowplaying.now() == {"app": "Firefox", "title": "Clip", "artist": "Channel", "album": "",
                                "status": status.lower()}
    assert nowplaying.control("previous") is True
    assert nowplaying.control("play_pause") is True
    assert calls[1:] == [("previous",), ("play-pause",)]


def test_linux_nothing_playing_and_failing_playerctl(monkeypatch):
    monkeypatch.setattr(nowplaying.sys, "platform", "linux")
    monkeypatch.setattr(nowplaying, "_playerctl", lambda *a: None)
    assert nowplaying.now() is None
    assert nowplaying.control("stop") is False


def test_playerctl_that_cannot_start_or_times_out_is_none(monkeypatch):
    monkeypatch.setattr(nowplaying.shutil, "which", lambda n: "/usr/bin/" + n)

    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 5))

    monkeypatch.setattr(nowplaying.subprocess, "run", boom)
    assert _playerctl("status") is None
    monkeypatch.setattr(nowplaying.subprocess, "run", lambda cmd, **kw: (_ for _ in ()).throw(OSError("denied")))
    assert _playerctl("status") is None


# ---------- macOS: Spotify and Music through AppleScript ----------


@pytest.fixture
def osascript(monkeypatch):
    """Fake _osascript on macOS. `players` maps an app to its (state, title, artist, album), or None when the app
    isn't running; control scripts are recorded and answered with `control_reply`."""
    monkeypatch.setattr(nowplaying.sys, "platform", "darwin")
    sent: list[str] = []
    state = {"players": {}, "control_reply": ""}

    def fake(script):
        for app in nowplaying.MAC_APPS:
            if script == nowplaying.mac_now_script(app):
                track = state["players"].get(app)
                return None if track is None else nowplaying.SEP.join([app, *track]) + "\n"
        sent.append(script)
        return state["control_reply"]

    monkeypatch.setattr(nowplaying, "_osascript", fake)
    return state, sent


def test_mac_now_reads_spotify_first(osascript):
    state, _sent = osascript
    state["players"] = {"Spotify": ("playing", "Bir Derdim Var", "mor ve ötesi", "Dünya Yalan Söylüyor"),
                        "Music": ("playing", "Other", "Someone", "")}
    assert nowplaying.now() == {"app": "Spotify", "title": "Bir Derdim Var", "artist": "mor ve ötesi",
                                "album": "Dünya Yalan Söylüyor", "status": "playing"}


def test_mac_now_falls_back_to_music_when_spotify_is_not_running(osascript):
    state, _sent = osascript
    state["players"] = {"Music": ("paused", "Track", "Artist", "Album")}
    n = nowplaying.now()
    assert n["app"] == "Music" and n["status"] == "paused"


def test_mac_now_nothing_playing(osascript):
    state, sent = osascript
    assert nowplaying.now() is None  # neither app is running
    state["players"] = {"Spotify": ("stopped", "", "", ""), "Music": ("stopped", "", "", "")}
    assert nowplaying.now() is None  # running, but no track
    assert sent == []


@pytest.mark.parametrize(("action", "verb"), [("play_pause", "playpause"), ("next", "next track"),
                                              ("previous", "previous track"), ("stop", "pause"),
                                              ("play", "play"), ("pause", "pause")])
def test_mac_control_tells_the_playing_app(osascript, action, verb):
    state, sent = osascript
    state["players"] = {"Music": ("playing", "Track", "Artist", "")}
    assert nowplaying.control(action) is True
    assert sent == [f'tell application "Music" to {verb}']


def test_mac_control_fails_with_nothing_playing_or_a_failing_script(osascript):
    state, sent = osascript
    assert nowplaying.control("next") is False  # nothing to control: no script is sent
    assert sent == []
    state["players"] = {"Spotify": ("paused", "Track", "Artist", "")}
    state["control_reply"] = None  # osascript failed
    assert nowplaying.control("play_pause") is False
    assert sent == ['tell application "Spotify" to playpause']
    assert nowplaying.control("rewind") is False and len(sent) == 1


def test_mac_now_script_does_not_launch_the_app():
    script = nowplaying.mac_now_script("Spotify")
    assert script.startswith('if application "Spotify" is running then tell application "Spotify"')
    assert script.count("(character id 31)") == 4  # the same separator as playerctl's format


def test_osascript_runs_the_script_and_returns_stdout(monkeypatch):
    calls = []
    monkeypatch.setattr(nowplaying.shutil, "which", lambda n: "/usr/bin/osascript" if n == "osascript" else None)

    def run(cmd, **kw):
        calls.append((cmd, kw.get("timeout")))
        code = 0 if "ok" in cmd[2] else 1
        return subprocess.CompletedProcess(cmd, code, "out\n" if code == 0 else "", "" if code == 0 else "error")

    monkeypatch.setattr(nowplaying.subprocess, "run", run)
    assert _osascript('return "ok"') == "out\n"
    assert calls == [(["/usr/bin/osascript", "-e", 'return "ok"'], 5)]
    assert _osascript("bad") is None
    monkeypatch.setattr(nowplaying.subprocess, "run",
                        lambda cmd, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 5)))
    assert _osascript('return "ok"') is None
    monkeypatch.setattr(nowplaying.shutil, "which", lambda n: None)  # not a Mac
    assert _osascript('return "ok"') is None


# ---------- Windows: the media session (winrt), faked so the package is never imported ----------


class FakeSession:
    def __init__(self, status=4, title="Ölürüm Sana", artist="Tarkan", album=None, ok=True, fail=False):
        self.source_app_user_model_id = "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"
        self._props = type("Props", (), {"title": title, "artist": artist, "album_title": album})()
        self._status, self.ok, self.fail = status, ok, fail
        self.calls: list[str] = []

    async def try_get_media_properties_async(self):
        return self._props

    def get_playback_info(self):
        return type("Info", (), {"playback_status": self._status})()

    def __getattr__(self, name):
        if name not in nowplaying.CONTROL.values():
            raise AttributeError(name)

        async def call():
            self.calls.append(name)
            if self.fail:
                raise OSError("session closed")
            return self.ok
        return call


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(nowplaying.sys, "platform", "win32")
    current = {"session": None}

    async def session():
        return current["session"]

    monkeypatch.setattr(nowplaying, "_session", session)
    return current


@pytest.mark.parametrize(("status", "word"), [(4, "playing"), (5, "paused"), (3, "stopped"), (99, "unknown")])
def test_windows_now_reads_the_current_session(windows, status, word):
    windows["session"] = FakeSession(status=status)
    assert nowplaying.now() == {"app": "Spotify", "title": "Ölürüm Sana", "artist": "Tarkan", "album": "",
                                "status": word}


def test_windows_now_with_no_session_is_none(windows):
    assert nowplaying.now() is None
    windows["session"] = FakeSession(title=None, artist=None)
    assert nowplaying.now()["title"] == "" and nowplaying.now()["artist"] == ""


@pytest.mark.parametrize("action", sorted(nowplaying.CONTROL))
def test_windows_control_calls_the_sessions_method(windows, action):
    s = windows["session"] = FakeSession()
    assert nowplaying.control(action) is True
    assert s.calls == [nowplaying.CONTROL[action]]


def test_windows_control_fails_without_session_or_when_the_call_fails(windows):
    assert nowplaying.control("next") is False
    s = windows["session"] = FakeSession(ok=False)
    assert nowplaying.control("next") is False and s.calls == ["try_skip_next_async"]
    windows["session"] = FakeSession(fail=True)
    assert nowplaying.control("next") is False  # the error is swallowed; the caller falls back to media keys
    assert nowplaying.control("fast_forward") is False


def test_windows_with_run_faked(monkeypatch):
    """With _run faked the coroutine is never started, so winrt can't be imported even by accident."""
    monkeypatch.setattr(nowplaying.sys, "platform", "win32")
    monkeypatch.setattr(nowplaying, "_session", lambda: pytest.fail("the media session was opened"))
    ran = []
    monkeypatch.setattr(nowplaying, "_run", lambda fn: ran.append(fn) or None)
    assert nowplaying.now() is None
    assert nowplaying.control("play") is False
    assert len(ran) == 2


def test_run_does_nothing_off_windows_and_swallows_errors(monkeypatch):
    async def ok():
        return "value"

    async def broken():
        raise ImportError("No module named 'winrt'")

    monkeypatch.setattr(nowplaying.sys, "platform", "linux")
    assert nowplaying._run(ok) is None
    monkeypatch.setattr(nowplaying.sys, "platform", "win32")
    assert nowplaying._run(ok) == "value"
    assert nowplaying._run(broken) is None
