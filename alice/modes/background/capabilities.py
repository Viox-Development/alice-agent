"""What Background mode can do on each OS (issue #1371): one table for the docs and for the running app.

`MATRIX` is the machine-readable form, `probe()` the row for this machine with the session checked (Wayland turns
everything off), and `markdown()` the table in docs/dev/computer-use.md (a test keeps the two the same).
"""

from __future__ import annotations

import sys
from typing import Any

YES, NO = "yes", "no"

ACTIONS = {
    "invoke": "press a button, link or menu item",
    "toggle": "switch a check box or toggle",
    "select": "select a list or tab item",
    "set_text": "set a field's text",
    "type_fallback": "type into a field with no settable value",
    "click_point": "click at a position in the window",
    "scroll": "scroll the wheel",
    "keys": "press keys",
    "shortcuts": "shortcuts with Ctrl, Alt, Command or Win",
}

MATRIX: dict[str, dict[str, str]] = {
    "windows": {
        "invoke": "MSAA default action",
        "toggle": "MSAA default action",
        "select": "MSAA Select",
        "set_text": "MSAA value",
        "type_fallback": "WM_CHAR to the target's own window",
        "click_point": "WM_LBUTTONDOWN/UP to the target's window",
        "scroll": "WM_MOUSEWHEEL to the target's window",
        "keys": NO,
        "shortcuts": NO,
    },
    "macos": {
        "invoke": "AXPress",
        "toggle": "AXPress",
        "select": "AXPick",
        "set_text": "AXValue",
        "type_fallback": "CGEventPostToPid, focused element only",
        "click_point": "AXPress or the caret, on what lies there; else a real click",
        "scroll": "a real wheel event to the window",
        "keys": "CGEventPostToPid",
        "shortcuts": "with Shift, Option, Control or Command; not macOS' own",
    },
    "linux-x11": {
        "invoke": "AT-SPI Action",
        "toggle": "AT-SPI Action",
        "select": "AT-SPI Selection",
        "set_text": "AT-SPI EditableText",
        "type_fallback": "a keyboard of her own",
        "click_point": "a pointer of her own (XInput 2)",
        "scroll": "a pointer of her own",
        "keys": "a keyboard of her own",
        "shortcuts": "a keyboard of her own; not the desktop's shortcuts",
    },
    "linux-wayland": {a: NO for a in ACTIONS},
}

NOTES = {
    "windows": "Modern apps that drop posted messages (the Windows 11 Notepad) return background_unsupported, and so does a "
    "browser's page while other windows cover all of it.",
    "macos": "ALICE needs the Accessibility permission. Clicks at a position, keys and shortcuts are the hands tool (`alice/modes/own/mac.py`), "
    "not ui_act. Real clicks, the wheel, drags and Command rest on calls Apple doesn't document (`alice/modes/own/mac_events.py`); where a macOS "
    "lacks them they are refused and the rest works.",
    "linux-x11": "GTK4 apps can show an empty accessibility tree: nothing to act on by name. The last five rows are the hands and sketch "
    "tools (`alice/modes/own/x11.py`), not ui_act. An app whose menus catch every mouse on the screen (Qt, GTK4, Tk) has them closed again and refused.",
    "linux-wayland": "No way to check the front window or to stop ALICE with a global shortcut without a portal.",
}


def platform_key() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("darwin"):
        return "macos"
    from alice.hotkeys import wayland_session

    return "linux-wayland" if wayland_session() else "linux-x11"


def probe() -> dict[str, Any]:
    """This machine's row: {platform, supported: {action: how}, unsupported: [actions], note}."""
    key = platform_key()
    row = MATRIX[key]
    return {
        "platform": key,
        "supported": {a: how for a, how in row.items() if how != NO},
        "unsupported": [a for a, how in row.items() if how == NO],
        "note": NOTES[key],
    }


def markdown() -> str:
    cols = list(MATRIX)
    lines = ["| Action | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for action, label in ACTIONS.items():
        lines.append(f"| {label} | " + " | ".join(MATRIX[c][action] for c in cols) + " |")
    lines.append("")
    lines += [f"- **{c}:** {NOTES[c]}" for c in cols]
    return "\n".join(lines) + "\n"
