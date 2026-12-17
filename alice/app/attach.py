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


def open_attached(load: Callable[[], Any] | None = None, echo: Callable[[str], None] | None = None) -> int | None:
    """Open the window on the core's app (starting the core if needed). None when that isn't possible: the caller
    sets the app up in its own process the old way. Closing the window doesn't stop the core; the window closes when
    the core stops."""
    from alice.app import host
    from alice.app.window import open_window

    try:
        if load is None:
            from alice.config import load_config as load
        if not (load().data.get("app", {}) or {}).get("in_core", True):
            return None
        url = host.attach()
    except Exception:  # noqa: BLE001 - if connecting fails, the old way opens the app
        return None
    if not url:
        return None
    if echo:
        echo(url.split("?")[0])  # never the token
    try:
        open_window(url, watch=host.follow(url))
    except KeyboardInterrupt:
        pass  # Ctrl+C closes the window
    return 0


def _log_error() -> None:
    """Same file as the app's own errors (alice.app.server.log_error), without importing the server."""
    try:
        from alice.config import alice_home

        with open(alice_home() / "app.log", "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}\n")
    except OSError:
        pass  # logging an error must not raise another one


def main() -> int | None:
    """`python -m alice app` with no options. None: go on with the full command line."""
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
    try:
        rc = open_attached(echo=echo)
    except Exception:
        _log_error()
        raise
    if rc is None:  # alice.cli.main sets the app up and does its own pythonw handling on the real streams
        sys.stdout, sys.stderr = saved
        for f in opened:
            f.close()
    return rc
