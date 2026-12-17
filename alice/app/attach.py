"""`alice app` when the app lives in the core: only the window, without the agent's modules (#1175).

The window process only shows the core's page, but `alice app` went through `alice.cli`, which imports the agent,
the providers and every tool: ~22 MB more resident memory in a process that stays open all day. `python -m alice app`
(the shortcut, the tray, the core's restart) now opens the window from here and loads `alice.cli` only when the core
can't serve the app, so the old way still works.
"""

from __future__ import annotations

import re
import sys
import time
import traceback
from collections.abc import Callable
from typing import Any

# Set by main() once it has tried: when the core couldn't serve the app, alice.cli doesn't try (start the core and wait
# for it) a second time before it sets the app up in this process.
TRIED = False


def open_attached(load: Callable[[], Any] | None = None, echo: Callable[[str], None] | None = None,
                  child: bool = False) -> int | None:
    """Open the window on the core's app (starting the core if needed). None when that isn't possible: the caller
    sets the app up in its own process the old way. Closing the window doesn't stop the core; the window closes when
    the core stops.

    On Windows the window belongs to the core's process tree (#1198): unless this is the core's own window process
    (`child`), the core is asked to open it, or started with the request, and this process just exits."""
    from alice.app import host
    from alice.app.window import open_window

    try:
        if load is None:
            from alice.config import load_config as load
        if not (load().data.get("app", {}) or {}).get("in_core", True):
            return None
        if not child and sys.platform == "win32" and handed_to_core():
            return 0
        url = _wait_url(CHILD_WAIT) if child else host.attach()
    except Exception:  # noqa: BLE001 - if connecting fails, the old way opens the app
        if child:
            return 1
        return None
    if not url:
        # The core's own window never sets the app up itself: the core is gone or restarting (its next core opens
        # a new window), so just end. Falling through to the command line would fail on --child anyway.
        return 1 if child else None
    if echo:
        echo(url.split("?")[0])  # never the token
    try:
        open_window(url, watch=host.follow(url))
    except KeyboardInterrupt:
        pass  # Ctrl+C closes the window
    return 0


def handed_to_core() -> bool:
    """Have the core open the window as its child (#1198). True when the core took it over: running, it got the
    request; stopped, it was started and its app came up (it then opens the window itself). False: open it here as
    before (a core from before this change doesn't answer the request; a core that didn't come up)."""
    from alice.app import host
    from alice.core import service

    published = bool(host.read_url())
    if host.request_window():
        return True
    if published:
        return False  # a core with its app up that didn't take the request: one from before this change
    st = service.read_state()
    if st.get("running") and host._alive(st.get("pid")):
        # Starting up: its app server isn't published yet. Ask once it is.
        return bool(_wait_url(STARTING_WAIT)) and host.request_window()
    try:
        if not service.start_detached(open_window=True):
            return False
    except Exception:  # noqa: BLE001 - the old way opens the window
        return False
    # The new core opens the window as soon as its app is published; if it never comes up (a bad config, a broken
    # install) the old way gets its chance instead of nothing happening at all.
    return bool(_wait_url(host.ATTACH_WAIT))


STARTING_WAIT = 20.0  # s: a running core that hasn't published its app yet
CHILD_WAIT = 30.0     # s: the core's window waits this long for the app address (a restart in between)


def _wait_url(wait: float) -> str:
    from alice.app import host

    end = time.monotonic() + wait
    while True:
        url = host.read_url()
        if url or time.monotonic() >= end:
            return url
        time.sleep(0.3)


def _log_error() -> None:
    """Same file as the app's own errors (alice.app.server.log_error), without importing the server."""
    try:
        from alice.config import alice_home

        with open(alice_home() / "app.log", "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}\n")
    except OSError:
        pass  # logging an error must not raise another one


def main(child: bool = False) -> int | None:
    """`python -m alice app` with no options (or the core's `--child`). None: go on with the full command line."""
    import os

    from alice.config import alice_home
    from alice.i18n import _

    saved = (sys.stdout, sys.stderr)
    opened = []
    if sys.stdout is None or sys.stderr is None:  # pythonw: as alice.cli.main, errors go to core.log
        try:
            opened.append(open(alice_home() / "core.log", "a", encoding="utf-8", buffering=1))
        except OSError:
            opened.append(open(os.devnull, "w", encoding="utf-8"))
        opened.append(open(os.devnull, "w", encoding="utf-8"))
        sys.stderr = sys.stderr or opened[0]
        sys.stdout = sys.stdout or opened[1]

    def echo(url: str) -> None:
        line = re.sub(r"\[/?[^\]]*\]", "", _("[bold magenta]ALICE[/] app (in the core): {url}", url=url))
        try:
            print(line, flush=True)
        except (OSError, UnicodeEncodeError):
            pass  # a console that can't show it: the window still opens
    global TRIED
    TRIED = True
    if sys.platform == "win32":
        from alice import winident

        winident.set_process_id()  # the window is ALICE's (taskbar button groups with the shortcut), not python's
    try:
        rc = open_attached(echo=echo, child=child)
    except Exception:
        _log_error()
        raise
    if rc is None:  # alice.cli.main sets the app up and does its own pythonw handling on the real streams
        sys.stdout, sys.stderr = saved
        for f in opened:
            f.close()
    return rc
