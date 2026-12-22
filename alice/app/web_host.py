"""One person's ALICE for the web: the app's own server (server.py) on a Unix socket, with nobody at this machine.

    python -m alice.app.web_host --socket <folder>/app.sock

The account server starts it (alice/account/webapps.py), and it is the only one that talks to it: the browser never does.
What is this person's is in ALICE_HOME, as on a computer of theirs.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any

TOKEN = "ALICE_WEB_TOKEN"  # the key that the account server sends with every request
LANG = "ALICE_WEB_LANG"  # the browser's language: what a new ALICE begins with


def build() -> Any:
    from alice.app.server import AppState, start_mode
    from alice.cli import default_workspace
    from alice.config import alice_home, init_home, load_config, set_config_value

    lang, new = os.environ.pop(LANG, ""), not (alice_home() / "config.toml").exists()
    init_home()
    if new and lang:
        set_config_value("ui", "language", lang)
    cwd = default_workspace().resolve()
    cfg = load_config(cwd=cwd)
    # The server's owner updates the server; and CLIProxyAPI would be fetched and started for every account.
    cfg.data.setdefault("update", {})["mode"] = "off"
    cfg.data.setdefault("cliproxy", {})["auto_start"] = False
    state = AppState(cfg, cwd, start_mode(cfg))
    state.watch_updates(None)
    return state


def serve(state: Any, path: Path) -> None:
    """Until SIGTERM, or until the account server that started this is gone."""
    from alice.app.server import AppServer

    state.token = os.environ.pop(TOKEN)  # popped: the commands that ALICE runs don't inherit it
    path.unlink(missing_ok=True)
    os.chdir(path.parent)  # a socket's whole address must fit in about 100 bytes
    server = AppServer(state, path=path.name).start()
    over = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_a: over.set())
    parent = os.getppid()
    while not over.wait(5.0) and os.getppid() == parent:
        pass
    server.stop()


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "--socket" or not os.environ.get(TOKEN):
        print("the account server starts this (alice/account/webapps.py)", file=sys.stderr)
        return 2
    serve(build(), Path(argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
