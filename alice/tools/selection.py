"""The text the user has selected in the window in front: reading it, and writing something else in its place.

"Seçtiğim yazıyı düzelt" had no way but Ctrl+C, which takes away what the user had copied and stops a program in a terminal. It is read
through accessibility (alice/app/selected_text.py). Writing goes over the selection as the user's own typing would, so Ctrl+Z brings
the old text back.
"""

from __future__ import annotations

import time
from typing import Any

from alice.tools.base import ToolContext, ToolError

READ = "selection_read"  # ctx.state: what was read, and in which window
FRESH = 300.0  # s in which a reading still counts


def _window(ctx: ToolContext) -> Any:
    from alice.reflex.instant import front_window
    from alice.safety import privacy

    window = front_window()
    if window is None:
        raise ToolError("no window in front could be read")
    cfg = getattr(ctx, "config", None)
    policy = privacy.policy_from(cfg) if cfg is not None else privacy.current_policy()
    if policy.active and (app := privacy.excluded_app(window, policy)):
        raise ToolError(f"'{app}' is an app the user keeps from ALICE: nothing is read there")
    return window


def _now(window: Any) -> str:
    from alice.app import selected_text

    return selected_text.read(window.title or "", window.process or "", window.handle)


def read(ctx: ToolContext) -> str:
    from alice import guard

    window = _window(ctx)
    text = _now(window)
    if not text:
        return ("Nothing is selected in the window in front, or that app doesn't tell. Ask the user to select it, or to copy it "
                "(then action=get).")
    ctx.state[READ] = (window.handle, text, time.monotonic())
    if guard.enabled(ctx):  # it may be a mail or a page: words of others
        guard.mark(ctx, "selection")
        return guard.wrap("selection", text)
    return text


def replace(ctx: ToolContext, text: str | None) -> str:
    from alice.modes.policy import BackgroundRefusalError, current_mode
    from alice.modes.policy import guard as mode_guard

    if not text:
        raise ToolError("replace needs text")
    mode_guard(ctx, "clipboard", "replace")
    if current_mode(ctx) == "background":  # it brings the window to the front and types
        raise BackgroundRefusalError("clipboard", "replace")
    window, was = _window(ctx), ctx.state.get(READ)
    if not isinstance(was, tuple) or was[0] != window.handle or time.monotonic() - was[2] > FRESH:
        raise ToolError("read it first with action=selection: what is selected in this window now is not known")
    if _now(window) != was[1]:
        raise ToolError("something else is selected now, so nothing was written. Read it again with action=selection.")
    field = _go_there(window)
    if field is not None and (field.password or field.writable is False):
        raise ToolError("the selected text can't be written over there (it is a page or a read-only document). Give the user the new text, "
                        "or put it on the clipboard with set.")
    _put(ctx, text)
    ctx.state.pop(READ, None)
    return "written in place of the selected text; Ctrl+Z brings the old one back"


def insert(ctx: ToolContext, text: str) -> None:
    """The user pressed Insert under an answer: it goes to the field they were in, never a password, never a window without one."""
    from alice.i18n import _
    from alice.modes.policy import guard as mode_guard

    mode_guard(ctx, "clipboard", "insert")
    field = _go_there(_window(ctx))
    if field is None or not field.field or field.password or field.writable is False:
        raise ToolError(_("Click into a text field first, then press Insert"))
    _put(ctx, text)


def _go_there(window: Any) -> Any:
    """That window in front (the bar was), and the field in it that has the keyboard."""
    from alice.tools import typed
    from alice.tools.desktop import focus_window

    if not window.foreground:
        focus_window(window.title)
        time.sleep(0.1)
        from alice.reflex.instant import front_window

        now = front_window()
        if now is None or now.handle != window.handle:  # another window with the same title
            raise ToolError("that window could not be brought to the front, so nothing was written")
    return typed.focus()


def _put(ctx: ToolContext, text: str) -> None:
    from alice.modes.drive import driving
    from alice.tools.computer import type_text
    from alice.tools.hands import in_a_chat, type_out

    text = text.replace("\r\n", "\n")
    with driving(ctx):
        if "\n" in text and not in_a_chat():
            type_text(text)  # as one piece, so one Ctrl+Z takes it back
        else:
            type_out(text, len(text) if "\n" in text else 0)
