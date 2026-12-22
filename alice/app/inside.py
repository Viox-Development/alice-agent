"""ALICE of one account inside that account's own container on the server ("a small computer of the person's own").

    python -I -m alice.app.inside

It is the real app server with the core, as on a PC without a screen: files, commands, Prism's local servers, Memory
and Tasks work on this container's own disk. Nobody but the account server's gateway talks to it, over one Unix socket:

  * The root helper (scripts/server/alice-ws, app-start) makes the listening socket on the host and hands it over as
    file descriptor 3, the way systemd's socket activation does. So the container sees no host folder at all, and
    nothing in it can put a link where the gateway will connect.
  * Nothing starts before the helper has loaded this container's network filter: it then connects once and sends one
    line of JSON, {"token": ...}, the key the gateway will use from there on. Only then is anything of the person's
    own (config, plugins, tasks) read.

Everything in here belongs to the person: their commands run as the same user as ALICE and could read or replace what
this process holds. What comes out of the socket is therefore the person's own data, never something to trust.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import sys
import threading
from pathlib import Path
from typing import Any

FD = 3  # the first descriptor of socket activation
GO_WAIT = 60.0  # s: the helper loads the filter right after the start; without its word there is nothing to do


def wait_for_go(listener: socket.socket, wait: float = GO_WAIT) -> dict[str, Any]:
    """The helper's one line: {"token": "..."}. ValueError when it isn't one."""
    listener.settimeout(wait)
    conn, _addr = listener.accept()
    with conn:
        conn.settimeout(10)
        data = b""
        while not data.endswith(b"\n"):
            piece = conn.recv(4096)
            if not piece or len(data) > 16384:
                break
            data += piece
        go = json.loads(data.decode("utf-8"))
        if not isinstance(go, dict) or not isinstance(go.get("token"), str) or len(go["token"]) < 24:
            raise ValueError("no token in the start message")
        conn.sendall(b"ok\n")
    listener.settimeout(None)
    return go


def app_server(state: Any, listener: socket.socket) -> Any:
    """AppServer on a socket that is already listening."""
    from alice.app.server import AppServer, QuietHTTPServer, make_handler

    class Inside(QuietHTTPServer):
        address_family = listener.family
        request_queue_size = 64

        def __init__(self) -> None:
            super().__init__(("127.0.0.1", 0), make_handler(state), bind_and_activate=False)
            self.socket.close()
            self.socket = listener

        def get_request(self) -> tuple[Any, Any]:
            conn, _addr = self.socket.accept()
            return conn, ("127.0.0.1", 0)  # a Unix peer has no address; the handlers look at client_address[0]

    server = AppServer.__new__(AppServer)
    server.state, server.owns_state, server.httpd = state, True, Inside()
    server.httpd.daemon_threads = True
    server._thread = threading.Thread(target=server.httpd.serve_forever, daemon=True, name="alice-http")
    return server


def serve(listener: socket.socket, token: str) -> int:
    from alice import hosts
    from alice.app.server import AppState, start_mode
    from alice.cli import default_workspace
    from alice.config import load_config
    from alice.core import service
    from alice.decider import Decider
    from alice.providers.router import Router

    cfg = load_config()
    if not service.acquire_lock():
        print("the core of this account is already running", file=sys.stderr)
        return 1
    try:
        router = Router(cfg, background=True)
        # host "cloud": the core leaves out what needs a PC (monitors, games, voice, the self-update)
        core = service.Core(cfg, decider=Decider.from_config(cfg, router), run_agent=service.make_agent_runner(cfg),
                            host=hosts.CLOUD)
        state = AppState(cfg, Path(default_workspace()).resolve(), start_mode(cfg))
        state.token = token
        server = app_server(state, listener).start()
        signal.signal(signal.SIGTERM, lambda *_a: core.stop())
        try:
            core.run_forever()
        finally:
            server.stop()
        return 0
    finally:
        service.release_lock()


def main() -> int:
    try:
        listener = socket.socket(fileno=os.dup(FD))
    except OSError:
        print("no socket was handed over: this runs only in an account's container (alice-ws app-start)", file=sys.stderr)
        return 2
    os.set_inheritable(listener.fileno(), False)
    os.close(FD)
    return serve(listener, wait_for_go(listener)["token"])


if __name__ == "__main__":
    raise SystemExit(main())
