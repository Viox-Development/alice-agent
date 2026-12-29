"""Music, volume level and shutdown timer.

Windows: media keys (Spotify, YouTube, every player listens to them) and volume keys; for an exact level,
Windows' own sound settings (Core Audio). Linux: playerctl and pactl. macOS: osascript.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time

from alice.i18n import _

VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "mute": 0xAD, "volume_down": 0xAE,
      "volume_up": 0xAF}
PLAYERCTL = {"play_pause": "play-pause", "next": "next", "previous": "previous", "stop": "stop"}

# The keys of a keyboard, by the names pyautogui has for them -> what they do
KEYS = {"playpause": "play_pause", "nexttrack": "next", "prevtrack": "previous", "stop": "stop", "volumemute": "mute",
        "volumedown": "volume_down", "volumeup": "volume_up"}
MAC_KEYS = {"play_pause": 16, "next": 17, "previous": 18}  # NX_KEYTYPE_PLAY, _NEXT, _PREVIOUS

_timers: dict[str, threading.Timer] = {}


def _press(vk: int, times: int = 1) -> None:
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for _press_n in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        time.sleep(0.01)


def _run(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _mac_key(code: int) -> bool:
    """A Mac's own media key, down and up. macOS gives it to whichever app plays, a video in a browser too, and brings no
    window to the front. False: it could not be sent."""
    try:
        from AppKit import NSEvent  # type: ignore[import-not-found]
        from Quartz import CGEventPost  # type: ignore[import-not-found]

        for flags, state in ((0xA00, 0xA), (0xB00, 0xB)):  # down, up
            event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                14, (0, 0), flags, 0, 0, None, 8, (code << 16) | (state << 8), -1)  # NSEventTypeSystemDefined
            CGEventPost(0, event.CGEvent())
        return True
    except Exception:  # noqa: BLE001 - no pyobjc: the caller has another way, or says that it didn't work
        return False


def key(action: str, times: int = 1) -> str:
    """Touches no window and no text field, on any system: Background mode lets it through (alice/modes/background/quiet.py)."""
    if action not in VK:
        raise ValueError(f"unknown media key: {action}")
    if sys.platform == "win32":
        _press(VK[action], times)
        return _("ok")
    if sys.platform == "darwin":
        if action in ("volume_up", "volume_down"):
            delta = 6 * times * (1 if action == "volume_up" else -1)
            ok = _run(["osascript", "-e", f"set volume output volume ((output volume of (get volume settings)) + {delta})"])
        elif action == "mute":
            ok = _run(["osascript", "-e", "set volume output muted not (output muted of (get volume settings))"])
        else:
            ok = action in MAC_KEYS and _mac_key(MAC_KEYS[action])
            if not ok and action == "play_pause":
                ok = _run(["osascript", "-e", 'tell application "Music" to playpause'])
        return _("ok") if ok else _("didn't work")
    if action in PLAYERCTL:
        if not shutil.which("playerctl"):
            return _("playerctl is missing")
        return _("ok") if _run(["playerctl", PLAYERCTL[action]]) else _("didn't work")  # nothing plays
    sign = "+" if action == "volume_up" else "-"
    cmd = ["set-sink-mute", "@DEFAULT_SINK@", "toggle"] if action == "mute" else ["set-sink-volume", "@DEFAULT_SINK@", f"{sign}{2 * times}%"]
    if _run(["pactl", *cmd]):
        return _("ok")
    return _("didn't work") if shutil.which("pactl") else _("pactl is missing")


def tap(name: str) -> str:
    """One press of a key of KEYS. "" when it was sent, else why not."""
    said = key(KEYS[name])
    return "" if said == _("ok") else said


def _set_level(percent: int) -> None:
    """The level of the speakers in use; an OSError when there are none."""
    import ctypes

    from alice.voice.pc_sound import _Com

    com = _Com()
    try:
        speakers = com._out(com._made(), 4, (ctypes.c_int, ctypes.c_int), 0, 1)  # GetDefaultAudioEndpoint(eRender, eMultimedia)
        level = com._out(speakers, 3, (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p),  # Activate(IAudioEndpointVolume)
                         com._guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None)
        com._call(level, 7, (ctypes.c_float, ctypes.c_void_p), percent / 100, None)  # SetMasterVolumeLevelScalar
    finally:
        com.close()


def set_volume(percent: int) -> str:
    percent = max(0, min(100, int(percent)))
    if sys.platform == "win32":
        try:
            _set_level(percent)
            return _("volume {n}%", n=percent)
        except Exception:
            # no sound output, or Windows refused: first drop to zero, then each press is ~2%.
            _press(VK["volume_down"], 50)
            _press(VK["volume_up"], round(percent / 2))
            return _("volume about {n}%", n=percent)
    if sys.platform == "darwin":
        return _("volume {n}%", n=percent) if _run(["osascript", "-e", f"set volume output volume {percent}"]) else _("didn't work")
    return _("volume {n}%", n=percent) if _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"]) else _("pactl is missing")


MAC_TIMER = "alice-shutdown-timer"  # how cancel_shutdown finds it


def shutdown_in(minutes: float) -> str:
    sec = max(0, int(minutes * 60))
    if sys.platform == "win32":
        ok = _run(["shutdown", "/s", "/t", str(sec)])
        after: float = sec / 60
    else:
        after = max(1, round(minutes))  # shutdown -h takes whole minutes
        if sys.platform == "darwin":  # shutdown needs an administrator there: ALICE's own timer asks the Finder for it
            _run(["pkill", "-f", MAC_TIMER])  # a new time replaces the old one, which would else fire too
            subprocess.Popen(["sh", "-c", f": {MAC_TIMER}; sleep {int(after) * 60} && osascript -e 'tell application \"System Events\" to shut down'"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            ok = True
        else:
            ok = _run(["shutdown", "-h", f"+{after}"])
    # say the delay that was actually set, not the one asked for (0 or 2.6 min become 1 and 3 min on Linux)
    return _("the computer will shut down in {n} min", n=f"{after:g}") if ok else _("could not set the shutdown timer")


def cancel_shutdown() -> str:
    ok = _run({"win32": ["shutdown", "/a"], "darwin": ["pkill", "-f", MAC_TIMER]}.get(sys.platform, ["shutdown", "-c"]))
    return _("shutdown cancelled") if ok else _("no shutdown to cancel")


def _pause() -> None:
    from alice.extras import nowplaying

    if nowplaying.pause() is None:
        key("play_pause")


def pause_in(minutes: float) -> str:
    """Pause the music after X minutes (sleep timer). Works only while the process stays open."""
    old = _timers.pop("pause", None)
    if old:
        old.cancel()
    t = threading.Timer(minutes * 60, _pause)
    t.daemon = True
    t.start()
    _timers["pause"] = t
    return _("music will stop in {n} min", n=f"{minutes:g}")
