"""ALICE in the browser, server side: each account's own container that runs the whole app (alice/app/inside.py).

The account server never starts a container itself, and can't: its service runs without the right to gain any (deploy's
alice-api.service: NoNewPrivileges). It asks a root helper over a local socket instead. systemd listens there
(alice-app.socket) and runs scripts/server/alice-ws app-serve for one request, for a fixed set of operations; every limit
comes from the helper's root-owned config. The files below RUN_DIR belong to root; the container never sees them, so a
link or another socket can't be put in their place from inside.
"""
from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

from alice import workspace

RUN_DIR = Path("/run/alice-ws/app")
CONTROL = Path("/run/alice-ws/control.sock")
FULL = 75  # the helper's exit code when no more accounts fit just now (EX_TEMPFAIL): say so, nothing is broken
OPERATIONS = ("app-start", "app-stop", "app-remove", "app-status")
WAIT = 120.0  # s: a start behind others that start, or the last files of a large folder


class HelperError(Exception):
    """The helper isn't there, or didn't answer."""


def ask(operation: str, account: str = "", given: dict[str, Any] | None = None, wait: float = WAIT) -> tuple[int, str]:
    """(exit code, what it printed). given: for app-start, what the person's ALICE is told (alice/app/web_host.py)."""
    if operation not in OPERATIONS:
        raise ValueError(f"no such operation: {operation}")
    if account or operation != "app-status":
        workspace.check_account(account)
    if not hasattr(socket, "AF_UNIX"):  # Windows: the helper runs on the Linux server
        raise HelperError(f"{operation}: not on this system")
    line = json.dumps({"op": operation, "account": account, "given": given or {}}).encode() + b"\n"
    data = b""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(wait)
            sock.connect(str(CONTROL))
            sock.sendall(line)
            while part := sock.recv(65536):
                data += part
        first, _sep, rest = data.decode("utf-8", "replace").partition("\n")
        word, code = first.split()
        if word != "exit":
            raise ValueError
        return int(code), rest
    except (OSError, ValueError) as e:
        raise HelperError(f"{operation}: {type(e).__name__}") from None


def place(account: str) -> tuple[Path, str]:
    """(the socket of the account's running ALICE, the key of every request to it). OSError when it isn't running."""
    folder = RUN_DIR / workspace.check_account(account)
    return folder / "app.sock", (folder / "token").read_text(encoding="ascii").strip()


def space(account: str) -> tuple[int, int]:
    """(bytes on the disk that the account's ALICE has used, and how many it may use)."""
    code, out = ask("app-status", workspace.check_account(account), wait=10.0)
    row = next((r for r in map(json.loads, out.splitlines()) if r.get("account") == account), None)
    if code or row is None:
        raise HelperError(f"app-status: exit {code}")
    return int(row["disk_used"]), int(row["disk_limit"])


def known() -> list[dict[str, Any]]:
    """Every account the helper keeps an app of: {"account", "running", "limited", "current" (it runs the image of
    today), ...}."""
    code, out = ask("app-status")
    if code:
        raise HelperError(f"app-status: exit {code}")
    return [r for r in map(json.loads, out.splitlines()) if r.get("account")]
