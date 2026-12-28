"""Settings window values that are not one of a few fixed choices (#1158): a span of hours, a key, a short text, or
some of a list. AppState.ASSISTANT_SETTINGS names the kind of each; check() turns what the window sent into the value
config.toml keeps, or None when it isn't one, and refusal() says why in the window's words."""

from __future__ import annotations

import re
from typing import Any

from alice.i18n import _

HOURS = "hours"  # "23:00-07:00", or "" for none
HOTKEY = "hotkey"  # a pynput key: "<ctrl>+<alt>+a", "<scroll_lock>"
KEY_OR_OFF = "key or off"  # one key held down (push-to-talk): "<scroll_lock>", or "" to turn it off
TEXT = "text"  # one short line (a city)
SUBSET = "subset"  # some of CHOICES[(section, key)], in the list's own order
DEVICE = "device"  # the name of a microphone, "" for the system's own
NOTE = "note"  # a few lines of free text (ALICE Live's instructions for computer control), up to NOTE_MAX
NAMES = "names"  # a list of short names (apps ALICE never sees): a list, or one text with the names split by commas
KINDS = (HOURS, HOTKEY, KEY_OR_OFF, TEXT, SUBSET, NAMES, NOTE, DEVICE)
NAMES_MAX = 50

# What a SUBSET may hold. The order is the one the window shows; a saved list keeps the order it was given.
CHOICES: dict[tuple[str, str], tuple[str, ...]] = {
    ("kairos", "sources"): ("calendar", "mail", "github", "memory", "web"),
    ("images", "providers"): ("antigravity", "chatgpt", "grok", "cloudflare", "gemini"),
}

TEXT_MAX = 60
NOTE_MAX = 1500
_TIME = r"(?:[01]\d|2[0-3]):[0-5]\d"
_HOURS = re.compile(rf"({_TIME})\s*-\s*({_TIME})")
# pynput's names: <ctrl>, <alt_gr>, <f13>, <scroll_lock> ... or one plain character, joined with "+"
_KEY = r"(?:<[a-z][a-z0-9_]{0,19}>|[a-z0-9`\-=\[\];',./\\])"
_HOTKEY = re.compile(rf"{_KEY}(?:\+{_KEY}){{0,4}}")


def check(kind: str, value: Any, choices: tuple[str, ...] = ()) -> Any:
    """The value to save, or None when it isn't a value of this kind."""
    if kind == SUBSET:
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            return None
        if len(set(value)) != len(value) or any(x not in choices for x in value):
            return None
        return list(value)
    if kind == NAMES:
        if isinstance(value, str):
            value = re.split(r"[,\n]", value)
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            return None
        names = list(dict.fromkeys(x.strip() for x in value if x.strip()))
        if len(names) > NAMES_MAX or any(len(x) > TEXT_MAX or any(ord(c) < 32 for c in x) for x in names):
            return None
        return names
    if not isinstance(value, str):
        return None
    text = value.strip()
    if kind == HOURS:
        if not text:
            return ""
        m = _HOURS.fullmatch(text)
        return f"{m.group(1)}-{m.group(2)}" if m and m.group(1) != m.group(2) else None
    if kind in (HOTKEY, KEY_OR_OFF):
        # the names the shortcuts and push-to-talk understand (alice/hotkeys.py): anything else would be saved and then
        # do nothing, or worse, a misread name would catch an ordinary key
        from alice.hotkeys import key_vk, parse_combo

        text = text.lower().replace(" ", "")
        if not text:
            return "" if kind == KEY_OR_OFF else None
        if not _HOTKEY.fullmatch(text):
            return None
        if kind == KEY_OR_OFF:
            return text if "+" not in text and key_vk(text) is not None else None
        return text if parse_combo(text) is not None else None
    if kind == TEXT:
        if len(text) > TEXT_MAX or any(ord(c) < 32 for c in text):
            return None
        return text
    if kind == DEVICE:
        return text if len(text) <= 200 and not any(ord(c) < 32 for c in text) else None
    if kind == NOTE:
        if len(text) > NOTE_MAX or any(ord(c) < 32 and c not in "\n\t" for c in text):
            return None
        return text
    return None


def refusal(kind: str, choices: tuple[str, ...] = ()) -> str:
    if kind == HOURS:
        return _("a span of hours like 23:00-07:00, or empty for none")
    if kind == HOTKEY:
        return _("a key like <ctrl>+<alt>+a")
    if kind == KEY_OR_OFF:
        return _("one key like <scroll_lock>, or empty to turn it off")
    if kind == TEXT:
        return _("one line of up to {n} characters", n=TEXT_MAX)
    if kind == DEVICE:
        return _("the name of a microphone, or empty for the computer's own choice")
    if kind == NOTE:
        return _("text of up to {n} characters", n=NOTE_MAX)
    if kind == NAMES:
        return _("up to {n} names separated by commas, each up to {m} characters", n=NAMES_MAX, m=TEXT_MAX)
    return _("some of: {choices}", choices=", ".join(choices))
