"""One person's whole ALICE for the web: the app's own server (server.py) with the core beside it, and nobody at this
machine. The account server is the only one that talks to it: the browser never does.

inside.py runs it in the account's container. As a plain process (development and tests, alice/account/webapps.py):

    python -m alice.app.web_host --socket <folder>/app.sock

What is this person's is in ALICE_HOME, as on a computer of theirs. The account server says a few things at the start
(Given) and keeps the rest to itself: who they are to it, their session, their other devices.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOKEN = "ALICE_WEB_TOKEN"  # the key that the account server sends with every request
LANG, NAME, LIMITED = "ALICE_WEB_LANG", "ALICE_WEB_NAME", "ALICE_WEB_LIMITED"


@dataclass(frozen=True)
class Given:
    """token: the key of every request. lang: the browser's language, for a new ALICE. name: what the account calls the
    person, if anything. limited: may run no programs; that is also what silence means."""

    token: str = field(repr=False)
    lang: str = ""
    name: str = ""
    limited: bool = True

    @classmethod
    def of(cls, data: Any) -> Given:
        """From the account server's JSON. ValueError without a real token."""
        data = data if isinstance(data, dict) else {}
        token = data.get("token")
        if not isinstance(token, str) or len(token) < 24:
            raise ValueError("no token in the start message")
        lang, name = data.get("lang"), data.get("name")
        return cls(token, lang if isinstance(lang, str) and lang.isalpha() and len(lang) < 9 else "",
                   " ".join(name.split())[:60] if isinstance(name, str) and name.isprintable() else "",
                   data.get("limited") is not False)


def build(given: Given) -> Any:
    """The app's state, for a person in a browser."""
    from alice import clock
    from alice.app import web_git
    from alice.app.server import AppState, start_mode
    from alice.cli import default_workspace
    from alice.config import alice_home, init_home, load_config, set_config_value

    new = not (alice_home() / "config.toml").exists()
    init_home()
    if new:
        from alice import features

        if given.lang:
            set_config_value("ui", "language", given.lang)
        features.set_wizard_state(wizard="pending", **({"lang": given.lang} if given.lang else {}))
    cwd = default_workspace().resolve()
    os.chdir(cwd)
    web_git.begin(given.name)
    cfg = load_config(cwd=cwd)
    clock.apply((cfg.data.get("ui") or {}).get("time_zone"))
    # The server's owner updates the server; and CLIProxyAPI would be fetched and started for every account.
    cfg.data.setdefault("update", {})["mode"] = "off"
    cfg.data.setdefault("cliproxy", {})["auto_start"] = False
    state = AppState(cfg, cwd, start_mode(cfg))
    state.token, state.account_name = given.token, given.name
    state.watch_updates(None)
    return state


def make_core(state: Any) -> Any:
    """What ALICE does by herself: tasks, schedules, feeds, KAIROS, the night's review (alice/places.py says what)."""
    from alice.app import host
    from alice.core import service

    core = service.Core(state.cfg, decider=state.decider, run_agent=service.make_agent_runner(state.cfg, state.ctx.cwd))
    core.chat_delivery = lambda sid, text: host.deliver(state, sid, text)
    core.project_starter = state.create_project
    state.core = core
    return core


def run(given: Given, listen: Callable[[Any], Any]) -> int:
    """Until SIGTERM. listen(state): the server that answers for it, not started yet."""
    from alice import hosts, places

    os.environ["ALICE_PLACE"] = hosts.WEB
    os.environ.pop("ALICE_HOST", None)  # that is the many accounts' cloud, whose tools run elsewhere
    places.set_limited(given.limited)
    if given.limited:
        from alice.app import noexec

        noexec.forbid()  # before anything of the person's is read
    over = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_a: over.set())
    from alice.core import service

    if not service.acquire_lock():
        print("this ALICE is already running", file=sys.stderr)
        return 1
    server = None
    try:
        state = build(given)
        server = listen(state).start()
        core = make_core(state)
        thread = threading.Thread(target=core.run_forever, name="alice-core", daemon=True)
        thread.start()
        parent = os.getppid()
        while not over.wait(2.0) and os.getppid() == parent:
            pass
        core.stop()
        thread.join(5)
        return 0
    finally:
        if server is not None:
            server.stop()
        service.release_lock()


def listen_at(state: Any, path: Path) -> Any:
    """The app's server on a Unix socket."""
    from alice.app.server import AppServer

    path.unlink(missing_ok=True)
    here = os.getcwd()
    os.chdir(path.parent)  # a socket's whole address must fit in about 100 bytes
    try:
        return AppServer(state, path=path.name)
    finally:
        os.chdir(here)


def main(argv: list[str]) -> int:
    given = {"token": os.environ.pop(TOKEN, ""), "lang": os.environ.pop(LANG, ""), "name": os.environ.pop(NAME, ""),
             "limited": os.environ.pop(LIMITED, "") != "0"}  # popped: the commands that ALICE runs don't inherit them
    if len(argv) != 2 or argv[0] != "--socket" or not given["token"]:
        print("the account server starts this (alice/account/webapps.py)", file=sys.stderr)
        return 2
    return run(Given.of(given), lambda state: listen_at(state, Path(argv[1])))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
