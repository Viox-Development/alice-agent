"""Checking that a connector really did what it said (alice/connect/verify.py), for Spotify's play action.

tests/test_connect.py runs the main roads through the connector tool. These tests go through verify.py's own
branches: which actions are checked at all, a connector without now_playing, an API error while checking, how long
it waits and how often it looks, opening a track or only the app, the resume after opening the app, and _open_local
itself. runner.call, runner._sleep and os.startfile are faked: nothing reaches Spotify, nothing opens and no test
waits.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from alice.connect import manifest as mf
from alice.connect import runner, verify

SPOTIFY = Path(__file__).resolve().parents[1] / "alice" / "connect" / "builtin" / "spotify.toml"


@pytest.fixture
def spotify() -> mf.Manifest:
    return mf.load_file(SPOTIFY)


class FakeSpotify:
    """Answers now_playing from a script, records every call and sleep, and stands in for opening locally."""

    def __init__(self, monkeypatch, playing: list[Any], open_ok: bool = True, after_open: list[Any] | None = None):
        self.playing = list(playing)          # what now_playing reports, one entry per look (the last one repeats)
        self.after_open = after_open          # replaces `playing` once something was opened locally
        self.open_ok = open_ok
        self.calls: list[tuple[str, dict[str, Any], bool]] = []
        self.slept: list[float] = []
        self.opened: list[str] = []
        self.play_error: Exception | None = None
        monkeypatch.setattr(runner, "call", self.call)
        monkeypatch.setattr(runner, "_sleep", self.slept.append)
        monkeypatch.setattr(verify, "_open_local", self.open)

    def call(self, m, act, args, cache=True):
        self.calls.append((act.name, dict(args), cache))
        if act.name == "play":
            if self.play_error:
                raise self.play_error
            return {}
        value = self.playing.pop(0) if len(self.playing) > 1 else self.playing[0]
        if isinstance(value, Exception):
            raise value
        return value

    def open(self, uri: str) -> bool:
        self.opened.append(uri)
        if self.open_ok and self.after_open is not None:
            self.playing = list(self.after_open)
        return self.open_ok

    def looks(self) -> int:
        return sum(1 for name, _, _ in self.calls if name == "now_playing")


PLAYING = {"is_playing": True}
STOPPED = {"is_playing": False}


# --- which actions are checked -------------------------------------------------------------------------------------


def test_after_ignores_other_actions_and_other_connectors(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED])
    for name in ("pause", "next", "now_playing", "search"):
        assert verify.after(spotify, spotify.actions[name], {}, {}) == ""
    other = mf.load_file(SPOTIFY)
    other.name = "music"
    assert verify.after(other, other.actions["play"], {}, {}) == ""
    assert fake.calls == [] and fake.opened == []


def test_recover_only_for_play_without_an_active_device(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED])
    no_device = runner.ConnectError("HTTP 404 NO_ACTIVE_DEVICE")
    assert verify.recover(spotify, spotify.actions["pause"], {}, no_device) == ""
    assert verify.recover(spotify, spotify.actions["play"], {}, runner.ConnectError("HTTP 401 token expired")) == ""
    other = mf.load_file(SPOTIFY)
    other.name = "music"
    assert verify.recover(other, other.actions["play"], {}, no_device) == ""
    assert fake.calls == [] and fake.opened == []


# --- checking what plays -------------------------------------------------------------------------------------------


def test_playing_check_reads_now_playing_without_the_cache(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [PLAYING])
    assert verify._spotify_playing(spotify) is True
    assert fake.calls == [("now_playing", {}, False)]


@pytest.mark.parametrize("answer", [STOPPED, {}, None, "playing", [True], runner.ConnectError("HTTP 502")])
def test_playing_check_is_false_unless_spotify_says_playing(spotify, monkeypatch, answer):
    FakeSpotify(monkeypatch, [answer])
    assert verify._spotify_playing(spotify) is False


def test_playing_check_without_now_playing_trusts_the_api(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED])
    del spotify.actions["now_playing"]
    assert verify._spotify_playing(spotify) is True
    assert verify.after(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]}, {}) == "verified: playing"
    assert fake.calls == [] and fake.opened == []


def test_wait_playing_looks_every_half_second_until_the_limit(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED])
    assert verify._wait_playing(spotify, 2.0) is False
    assert fake.slept == [verify.POLL] * 4
    assert fake.looks() == 5  # at 0, 0.5, 1, 1.5 and 2 seconds


def test_wait_playing_stops_as_soon_as_it_plays(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED, STOPPED, PLAYING])
    assert verify._wait_playing(spotify, 10.0) is True
    assert fake.looks() == 3 and fake.slept == [verify.POLL, verify.POLL]


def test_wait_playing_with_no_time_looks_once(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED])
    assert verify._wait_playing(spotify, 0) is False
    assert fake.looks() == 1 and fake.slept == []


# --- after(): play said OK -----------------------------------------------------------------------------------------


def test_play_that_starts_late_within_the_api_wait_is_verified(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED, STOPPED, STOPPED, PLAYING])
    assert verify.after(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]}, {}) == "verified: playing"
    assert fake.opened == []


def test_play_that_never_starts_opens_the_first_track_locally(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED], after_open=[PLAYING])
    args = {"uris": ["https://open.spotify.com/track/x", "spotify:track:b", "spotify:track:c"]}
    note = verify.after(spotify, spotify.actions["play"], args, {})
    assert fake.opened == ["spotify:track:b"]  # links that aren't spotify: uris can't be opened by the app
    assert note == "the API said OK but nothing is playing; the track was opened in the Spotify app, verified: playing"
    assert fake.looks() == int(verify.API_WAIT / verify.POLL) + 1 + 1


def test_play_that_never_starts_and_the_app_cannot_open(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED], open_ok=False)
    note = verify.after(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]}, {})
    assert note == ("WARNING: the API said OK but nothing is playing and the Spotify app could not be opened. "
                    "Open the Spotify app and try again.")
    assert fake.opened == ["spotify:track:a"]


def test_play_that_still_does_not_start_after_opening_waits_the_local_time(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED], after_open=[STOPPED])
    note = verify.after(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]}, {})
    assert note.startswith("WARNING: the API said OK but nothing is playing; it was opened in the Spotify app")
    assert note.endswith("The Spotify app may need to be restarted.")
    api_looks, local_looks = int(verify.API_WAIT / verify.POLL) + 1, int(verify.LOCAL_WAIT / verify.POLL) + 1
    assert fake.looks() == api_looks + local_looks


# --- opening only the app (no track given) -------------------------------------------------------------------------


@pytest.mark.parametrize("args", [{}, {"uris": []}, {"uris": None}, {"uris": ["https://open.spotify.com/x"]}])
def test_without_a_track_the_app_is_opened_and_play_resumes(spotify, monkeypatch, args):
    fake = FakeSpotify(monkeypatch, [STOPPED], after_open=[PLAYING])
    note = verify.after(spotify, spotify.actions["play"], args, {})
    assert fake.opened == ["spotify:"]
    assert 2.0 in fake.slept  # gives the app time to come up before resuming
    plays = [c for c in fake.calls if c[0] == "play"]
    assert plays == [("play", {}, False)]
    assert note.endswith("verified: playing")


def test_resume_error_after_opening_the_app_is_not_fatal(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED], after_open=[STOPPED])
    fake.play_error = runner.ConnectError("HTTP 404 NO_ACTIVE_DEVICE")
    note = verify.after(spotify, spotify.actions["play"], {}, {})
    assert note.startswith("WARNING:") and "did not start playing" in note


# --- recover(): no active device -----------------------------------------------------------------------------------


def test_no_active_device_is_recovered_by_opening_the_track(spotify, monkeypatch):
    fake = FakeSpotify(monkeypatch, [STOPPED], after_open=[PLAYING])
    err = runner.ConnectError('Spotify: HTTP 404: {"error": {"reason": "NO_ACTIVE_DEVICE"}}')
    note = verify.recover(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]}, err)
    assert fake.opened == ["spotify:track:a"]
    assert note.endswith("; the track was opened in the Spotify app, verified: playing")
    assert fake.looks() == 1  # no API wait first: the API already said there is no device


def test_no_active_device_and_the_app_cannot_open(spotify, monkeypatch):
    FakeSpotify(monkeypatch, [STOPPED], open_ok=False)
    note = verify.recover(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]},
                          runner.ConnectError("NO_ACTIVE_DEVICE"))
    assert note.startswith("WARNING: ") and note.endswith("Open the Spotify app and try again.")


# --- _open_local ---------------------------------------------------------------------------------------------------


def test_open_local_uses_startfile(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    assert verify._open_local("spotify:track:a") is True
    assert opened == ["spotify:track:a"]


def test_open_local_startfile_error(monkeypatch):
    def refuse(uri):
        raise OSError("no application is associated with spotify:")

    monkeypatch.setattr(os, "startfile", refuse, raising=False)
    assert verify._open_local("spotify:track:a") is False


def test_no_active_device_note_is_written_in_english(spotify, monkeypatch):
    # Tool results are model-facing text and are written in English (AGENTS.md); this reason was Turkish.
    FakeSpotify(monkeypatch, [STOPPED], after_open=[PLAYING])
    note = verify.recover(spotify, spotify.actions["play"], {"uris": ["spotify:track:a"]},
                          runner.ConnectError("NO_ACTIVE_DEVICE"))
    assert note == "Spotify had no active device; the track was opened in the Spotify app, verified: playing"


@pytest.mark.parametrize(("platform", "opener"), [("darwin", "open"), ("linux", "xdg-open")])
def test_open_local_off_windows_uses_the_desktop_opener(monkeypatch, platform, opener):
    # Without os.startfile (every platform but Windows) the track was never opened, so a stale Spotify session or
    # NO_ACTIVE_DEVICE always ended in "the Spotify app could not be opened" on macOS and Linux.
    started: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.delattr(os, "startfile", raising=False)
    monkeypatch.setattr(verify.sys, "platform", platform)
    monkeypatch.setattr(verify.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(verify.subprocess, "Popen", lambda argv, **kw: started.append((argv, kw)))
    assert verify._open_local("spotify:track:a") is True
    ((argv, kw),) = started
    assert argv == [f"/usr/bin/{opener}", "spotify:track:a"]
    assert kw["start_new_session"] is True and kw["stdout"] == verify.subprocess.DEVNULL


def test_open_local_off_windows_without_an_opener(monkeypatch):
    monkeypatch.delattr(os, "startfile", raising=False)
    monkeypatch.setattr(verify.shutil, "which", lambda name: None)
    monkeypatch.setattr(verify.subprocess, "Popen", lambda *a, **k: pytest.fail("nothing to start"))
    assert verify._open_local("spotify:track:a") is False


def test_open_local_off_windows_opener_fails_to_start(monkeypatch):
    def refuse(argv, **kw):
        raise PermissionError(13, "Permission denied", argv[0])

    monkeypatch.delattr(os, "startfile", raising=False)
    monkeypatch.setattr(verify.shutil, "which", lambda name: "/usr/bin/xdg-open")
    monkeypatch.setattr(verify.subprocess, "Popen", refuse)
    assert verify._open_local("spotify:track:a") is False
