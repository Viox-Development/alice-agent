"""Background mode at the tool boundary (#1510): ui_act through the OS's Background executor, under the focus guard.

`act(ctx, el, item, action, text, read_back)` is what ui_act runs while `execution_mode` is `background`:

- `[computer_use] background_mode` off: refused with that reason;
- the element's app is the target: its process (and on Windows its window) binds the executor, the session's
  capability cache says whether that app already lost Background mode (#1372);
- click, toggle and select go through the element's own accessibility actions, set_text through its value; the other
  actions (double/right click, focus, type at the cursor, expand) need the real pointer or keyboard and are refused;
- a step that did nothing raises `BackgroundRefusalError` with the executor's reason, so the reflex ladder stops at once
  (#1364) instead of falling back to a real click. A stolen focus also leaves the Drive handoff card in
  `ctx.state[HANDOFF_KEY]`, which ui_act shows. If the action took effect all the same, or that can't be told, it is
  returned and not raised: "was not done" would have the model do it a second time (#1832). `said(res)` words it.
"""

from __future__ import annotations

import sys
from typing import Any, Callable

from alice.modes.background import FOCUS_STOLEN, OK, BackgroundResult
from alice.modes.background import guard as focus_guard

HANDOFF_KEY = "background_handoff"
ACTIONS = {"click": "invoke", "toggle": "invoke", "select": "invoke", "set_text": "set_text"}


def _refuse(action: str, why: str) -> Exception:
    from alice.modes.policy import BackgroundRefusalError

    return BackgroundRefusalError("ui_act", action, why)


class _Only:
    """An element seen through one of its actions (toggle or select), with its process."""

    def __init__(self, element: Any, action: str):
        from alice.modes.background.base import pattern

        fn = pattern(element, action)
        self.pid = getattr(element, "pid", None)
        self.patterns = {action} if fn is not None else set()
        if fn is not None:
            setattr(self, action, fn)


def element_pid(el: Any) -> int | None:
    """The process an element belongs to: a pywinauto wrapper's element_info, an AT-SPI accessible's process id."""
    info = getattr(el, "element_info", None)
    pid = getattr(info, "process_id", None) if info is not None else None
    if pid is None and getattr(el, "acc", None) is not None:
        try:
            pid = el.acc.get_process_id()
        except Exception:  # noqa: BLE001 - a closing app
            pid = None
    try:
        return int(pid) if pid else None
    except (TypeError, ValueError):
        return None


def app_of(pid: int) -> tuple[str, str]:
    """(cache key, name to show) of the app a process runs: the executable name, the same for every task on it."""
    try:
        import psutil

        name = psutil.Process(pid).name()
    except Exception:  # noqa: BLE001 - gone, or no psutil: the pid alone still identifies it for this session
        name = f"process {pid}"
    return name.lower(), name


def executor_for(el: Any, ctx: Any) -> tuple[Any, Any, Callable[[], Any], Callable[[Any], Any]]:
    """(executor, element adapter, user_state, give_back) for this OS. Raises the refusal when there is none."""
    pid = element_pid(el)
    if pid is None:
        raise _refuse("", "the element's app couldn't be identified, so it can't be acted on in the background")
    if sys.platform.startswith("win"):
        from alice.modes.background import win32

        api = win32.Win32()
        hwnd = int((getattr(ctx, "state", {}) or {}).get("ui_window") or 0)
        if not hwnd or api.window_pid(hwnd) != pid:
            raise _refuse("", "the element's window isn't the one the element list was read from; read it again")
        ex = win32.WinBackgroundExecutor(api, win32.bind(api, hwnd))
        return ex, win32.UiaElement(el, api), ex.user_state, ex.give_back
    if sys.platform.startswith("linux"):
        from alice.modes.background import linux

        why = linux.unsupported_reason()
        if why:
            raise _refuse("", why)
        try:
            api: Any = linux.X11()
        except Exception as e:  # noqa: BLE001 - no X display, no python-xlib
            raise _refuse("", f"no X11 connection ({type(e).__name__})") from None
        ex = linux.LinuxBackgroundExecutor(api, linux.bind(api, pid))
        return ex, linux.AtspiTarget(el.acc), ex.user_state, ex.give_back
    raise _refuse(
        "",
        "on macOS the element list comes from System Events, which offers no background actions yet; "
        "switch this task to Drive mode",
    )


def act(
    ctx: Any, el: Any, action: str, text: str | None, read_back: Callable[[], Any] | None, label: str = ""
) -> BackgroundResult:
    from alice import feature_flags

    if not feature_flags.enabled("background_mode"):
        raise _refuse(
            action,
            "Background mode is turned off ([computer_use] background_mode = false); switch this "
            "task to Drive mode, or turn it on in the settings",
        )
    method = ACTIONS.get(action)
    if method is None:
        raise _refuse(
            action,
            f"'{action}' needs the real mouse or keyboard; in Background mode use click, toggle, "
            "select or set_text, or switch this task to Drive mode",
        )
    if method == "set_text" and text is None:
        from alice.tools.base import ToolError

        raise ToolError("set_text needs text")
    ex, element, user_state, give_back = executor_for(el, ctx)
    pid = element_pid(el) or 0
    key, name = app_of(pid)
    cache = focus_guard.cache_for(ctx)
    if action == "select" and read_back is None and callable(getattr(element, "selected", None)):
        read_back = element.selected
        try:
            if element.selected():
                return BackgroundResult(OK, "nothing to do: it is selected already", "", True)
        except Exception:  # noqa: BLE001 - no such state: the step itself shows what is wrong
            read_back = None
    cards: list[dict[str, Any]] = []
    g = focus_guard.FocusInvariantGuard(ex, key, name, user_state, cache, give_back=give_back, notify=cards.append)
    if method == "set_text":
        res = g.step("set_text", element, text, read_back=read_back)
    elif action in ("toggle", "select"):  # only that action: a toggle is never answered by an Invoke
        res = g.step("invoke", _Only(element, action), read_back=read_back)
    else:
        res = g.step("invoke", element, read_back=read_back)
    if cards and isinstance(getattr(ctx, "state", None), dict):
        ctx.state[HANDOFF_KEY] = cards[-1]
    if res.status != OK and not (res.status == FOCUS_STOLEN and res.done is not False):
        raise _refuse(
            action, f"{res.status}" + (f" on {label}" if label else "") + (f": {res.detail}" if res.detail else "")
        )
    return res


def said(res: BackgroundResult) -> str:
    """What the model is told of a step that was sent. "" when there is nothing to add to its being done."""
    if res.status == FOCUS_STOLEN:
        what = "the window came to the front" if "foreground" in res.detail else res.detail
        after = ("The user has their window back. Don't use Background mode on this app again: go on with another way "
                 "that needs no window, or ask the user to switch this task to Drive mode.")
        if res.done:
            return f"done, but {what} ({res.status}). Don't repeat this step. {after}"
        return (f"(unverified) it may have been done, and {what} ({res.status}). Don't repeat it before you have checked "
                f"(ui_elements, a screenshot) that it did nothing. {after}")
    if res.done is None:
        why = f" ({res.detail})" if res.detail else ""
        return (f"(unverified) it was sent, but nothing could be read back to confirm it{why}. Check "
                "(ui_elements, a screenshot) before you repeat it.")
    return ""
