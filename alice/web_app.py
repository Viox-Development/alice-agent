"""ALICE in the browser, server side: each account's own container that runs the whole app (alice/app/inside.py).

The gateway (alice/account) uses three things here:

    argv, env = web_app_command(account)     run it and wait: exit 0 when the account's ALICE is up (at once if it was)
    web_app_connect(account)                 a connected socket to it
    web_app_token(account)                   the key its AppServer wants in X-Alice-Token; it never goes to the browser

The server's user (alice) never starts a container itself. As with the cloud workspaces, a root helper does, for a fixed
set of operations, and limits come only from its root-owned config. The files below web_app_run_dir belong to root; the
container never sees them, so a link or another socket can't be put in their place from inside.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

from alice import workspace

RUN_DIR = Path("/run/alice-ws/app")
FULL = 75  # the helper's exit code when no more accounts fit just now (EX_TEMPFAIL): say so, nothing is broken
START_WAIT = 60.0  # s, for the caller's timeout


def _command(operation: str, account: str) -> tuple[list[str], dict[str, str]]:
    helper = workspace.settings().workspace_helper
    return ["/usr/bin/sudo", "-n", helper, operation, workspace.check_account(account)], dict(workspace.HELPER_ENV)


def web_app_command(account: str) -> tuple[list[str], dict[str, str]]:
    """Start the account's ALICE. The command ends once it runs; it does not stay while ALICE runs."""
    return _command("app-start", account)


def web_app_stop_command(account: str) -> tuple[list[str], dict[str, str]]:
    return _command("app-stop", account)


def web_app_socket(account: str) -> Path:
    return RUN_DIR / workspace.check_account(account) / "app.sock"


def web_app_token(account: str) -> str:
    return (web_app_socket(account).parent / "token").read_text(encoding="ascii").strip()


def web_app_connect(account: str, timeout: float = 10.0) -> socket.socket:
    """A connection to the account's ALICE. ConnectionRefusedError or FileNotFoundError: it isn't running, start it."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(os.fspath(web_app_socket(account)))
    except BaseException:
        s.close()
        raise
    return s
