"""What is playing and control it: Windows' media sessions (the player box next to the volume icon), on Linux
the MPRIS players on D-Bus through `playerctl`, and on macOS Spotify and Music through AppleScript.

Spotify, Sonora, YouTube Music, a video in the browser... every app connected to media control shows up here;
ALICE reads what is playing and stops/skips in that exact app. Media keys (extras.media) used to go to the last
focused app and could not say what was playing. On other systems, or without the package/playerctl: None/False, and
the caller falls back to the media keys.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable

STATUS = {4: "playing", 5: "paused", 3: "stopped", 2: "changing", 1: "opened", 0: "closed"}
CONTROL = {"play_pause": "try_toggle_play_pause_async", "next": "try_skip_next_async",
           "previous": "try_skip_previous_async", "stop": "try_stop_async", "play": "try_play_async",
           "pause": "try_pause_async"}
PLAYERCTL = {"play_pause": "play-pause", "next": "next", "previous": "previous", "stop": "stop", "play": "play",
             "pause": "pause"}
SEP = "\x1f"  # unit separator: never appears in a title, unlike tabs or " - "
NOW_FORMAT = SEP.join(["{{playerName}}", "{{status}}", "{{title}}", "{{artist}}", "{{album}}"])
APPS = {"spotify": "Spotify", "sonora": "Sonora", "chrome": "Chrome", "opera": "Opera", "msedge": "Edge",
        "firefox": "Firefox", "zunemusic": "Media Player", "vlc": "VLC", "applemusic": "Apple Music",
        "youtube": "YouTube", "discord": "Discord"}


def app_name(aumid: str) -> str:
    """'SpotifyAB.SpotifyMusic_zpdnek!Spotify' / 'sonora.exe' -> readable name."""
    low = (aumid or "").lower()
    for key, name in APPS.items():
        if key in low:
            return name
    base = re.split(r"[!\\/]", aumid or "")[-1]
    return re.sub(r"\.exe$", "", base, flags=re.I) or "unknown app"


def _run(coro_fn: Callable[[], Any]) -> Any:
    if sys.platform != "win32":
        return None
    try:
        return asyncio.run(coro_fn())
    except Exception:  # noqa: BLE001 - no package, session closed, COM error: the caller falls back
        return None


def _playerctl(*args: str) -> str | None:
    """Run playerctl (Linux, MPRIS over D-Bus); stdout, or None if it is missing, fails or there is no player."""
    exe = shutil.which("playerctl")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def parse_playerctl(out: str | None) -> dict[str, Any] | None:
    """`playerctl metadata --format NOW_FORMAT` output -> {app, title, artist, album, status}, or None."""
    parts = (out or "").rstrip("\n").split(SEP)
    if len(parts) != 5:
        return None
    player, status, title, artist, album = (x.strip() for x in parts)
    return {"app": app_name(player), "title": title, "artist": artist, "album": album,
            "status": status.lower() or "unknown"}


async def _manager():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

    return await Manager.request_async()


async def _session():
    return (await _manager()).get_current_session()


MAC_APPS = ("Spotify", "Music")
MAC_CONTROL = {"play_pause": "playpause", "next": "next track", "previous": "previous track", "stop": "pause",
               "play": "play", "pause": "pause"}


def _osascript(script: str) -> str | None:
    exe = shutil.which("osascript")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-e", script], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def mac_now_script(app: str) -> str:
    """AppleScript printing the player's state like NOW_FORMAT, or nothing when the app isn't running (it is not
    launched: `is running` doesn't start it)."""
    sep = "(character id 31)"
    return (f'if application "{app}" is running then tell application "{app}" to return "{app}" & {sep} & '
            f"(player state as text) & {sep} & (name of current track) & {sep} & (artist of current track) & {sep} & "
            "(album of current track)")


def _mac_now() -> dict[str, Any] | None:
    for app in MAC_APPS:
        n = parse_playerctl(_osascript(mac_now_script(app)))
        if n and (n["title"] or n["artist"]):
            return n
    return None


def now() -> dict[str, Any] | None:
    """Current media: {app, title, artist, album, status}, or None (nothing playing)."""
    if sys.platform == "darwin":
        return _mac_now()
    if sys.platform.startswith("linux"):
        return parse_playerctl(_playerctl("metadata", "--format", NOW_FORMAT))

    async def go():
        s = await _session()
        if s is None:
            return None
        p = await s.try_get_media_properties_async()
        info = s.get_playback_info()
        return {"app": app_name(s.source_app_user_model_id), "title": p.title or "", "artist": p.artist or "",
                "album": p.album_title or "", "status": STATUS.get(int(info.playback_status), "unknown")}

    return _run(go)


def control(action: str) -> bool:
    """Send play_pause/next/previous/stop/play/pause to the current session. False if it did not work."""
    method = CONTROL.get(action)
    if method is None:
        return False
    if sys.platform.startswith("linux"):
        return _playerctl(PLAYERCTL[action]) is not None
    if sys.platform == "darwin":
        n = _mac_now()
        if not n:
            return False
        return _osascript(f'tell application "{n["app"]}" to {MAC_CONTROL[action]}') is not None

    async def go():
        s = await _session()
        if s is None:
            return False
        return bool(await getattr(s, method)())

    return bool(_run(go))


def _pause_windows() -> bool | None:
    async def go():
        players, done = list((await _manager()).get_sessions()), []
        for p in players:
            if STATUS.get(int(p.get_playback_info().playback_status)) == "playing":
                try:
                    done.append(bool(await p.try_pause_async()))
                except Exception:  # noqa: BLE001 - that player has just closed: the others are still to be paused
                    done.append(False)
        return _paused(len(players), done)

    return _run(go)


def _pause_mac() -> bool | None:
    states = {app: (_osascript(f'if application "{app}" is running then tell application "{app}" to return player state '
                               "as text") or "").strip() for app in MAC_APPS}
    done = [_osascript(f'tell application "{app}" to pause') is not None for app, s in states.items() if s == "playing"]
    return _paused(sum(map(bool, states.values())), done)


def _paused(players: int, done: list[bool]) -> bool | None:
    """None: the media key has to do it. Never after one was paused: the key could start that one again."""
    return True if players and (any(done) or all(done)) else None


def pause() -> bool | None:
    """Pause every player that plays now, and leave one that doesn't alone: play_pause would start it. None: the system
    doesn't say what plays (no package, no player it knows of), so the caller has only the media key."""
    if sys.platform.startswith("linux"):
        # playerctl's pause does nothing to a player that isn't playing. Without -a it looks at one player only.
        return None if shutil.which("playerctl") is None else _playerctl("-a", "pause") is not None
    return _pause_mac() if sys.platform == "darwin" else _pause_windows()


def describe(n: dict[str, Any] | None) -> str:
    if not n or not (n.get("title") or n.get("artist")):
        return "nothing connected to media control is playing right now"
    who = f"{n['artist']} – {n['title']}" if n.get("artist") else n["title"]
    state = n.get("status")
    return f"{who} ({n['app']}, {state})"


class Watcher:
    """On track change, briefly show "♪ şarkı · sanatçı" on the HUD. Own thread; checks every few seconds."""

    def __init__(self, show: Callable[[dict[str, Any]], Any], every: float = 2.5,
                 read: Callable[[], dict[str, Any] | None] = now):
        self.show, self.every, self.read = show, every, read
        self.last: tuple[str, str] | None = None
        self._looked = False
        self._stop = threading.Event()

    def tick(self) -> bool:
        n = self.read()
        first, self._looked = not self._looked, True
        if not n or not n.get("title"):
            return False
        key = (n.get("title", ""), n.get("artist", ""))
        if first:
            self.last = key  # do not announce the song already there while ALICE starts, playing or paused
            return False
        if n.get("status") != "playing" or key == self.last:
            return False
        self.last = key
        self.show(n)
        return True

    def start(self) -> "Watcher":
        def loop():
            while not self._stop.wait(self.every):
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - back off one more interval, but wake at once on stop()
                    if self._stop.wait(self.every):
                        break

        threading.Thread(target=loop, daemon=True, name="alice-nowplaying").start()
        return self

    def stop(self) -> None:
        self._stop.set()
