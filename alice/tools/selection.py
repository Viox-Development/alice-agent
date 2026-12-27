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
    from alice.modes.drive import driving
    from alice.modes.policy import guard as mode_guard
    from alice.tools import typed
    from alice.tools.computer import type_text
    from alice.tools.desktop import focus_window
    from alice.tools.hands import in_a_chat, type_out

    if not text:
        raise ToolError("replace needs text")
    mode_guard(ctx, "clipboard", "replace")
    window, was = _window(ctx), ctx.state.get(READ)
    if not isinstance(was, tuple) or was[0] != window.handle or time.monotonic() - was[2] > FRESH:
        raise ToolError("read it first with action=selection: what is selected in this window now is not known")
    if _now(window) != was[1]:
        raise ToolError("something else is selected now, so nothing was written. Read it again with action=selection.")
    if not window.foreground:  # the bar is in front of it
        focus_window(window.title)
        time.sleep(0.1)
    field = typed.focus()
    if field is not None and (field.password or field.writable is False):
        raise ToolError("the selected text can't be written over there (it is a page or a read-only document). Give the user the new text, "
                        "or put it on the clipboard with set.")
    text = text.replace("\r\n", "\n")
    with driving(ctx):
        if "\n" in text and not in_a_chat():
            type_text(text)  # as one piece, so one Ctrl+Z takes it back
        else:
            type_out(text, len(text) if "\n" in text else 0)
    ctx.state.pop(READ, None)
    return "written in place of the selected text; Ctrl+Z brings the old one back"
