"""A page that asks for everything at once gets everything (alice/localhttp.py, #1696)."""

from __future__ import annotations

import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from alice import localhttp
from alice.app import server


def _taken(srv, n: int) -> int:
    """How many of `n` connections are taken in while the server is too busy to accept any."""
    open_, got = [], 0
    try:
        for _ in range(n):
            c = socket.socket()
            c.settimeout(0.5)
            open_.append(c)
            try:
                c.connect(srv.server_address)
                got += 1
            except OSError:  # refused (Windows) or left waiting (Linux)
                break
        return got
    finally:
        for c in open_:
            c.close()


@pytest.mark.parametrize("kind", [localhttp.LocalThreadingHTTPServer, localhttp.LocalHTTPServer, server.QuietHTTPServer])
def test_forty_connections_at_once_all_wait_their_turn(kind):
    with kind(("127.0.0.1", 0), BaseHTTPRequestHandler) as srv:
        assert _taken(srv, 40) == 40


def test_that_is_more_than_pythons_own_server_takes():
    """The reason for the longer queue. If Python's own grows one day, alice/localhttp.py needs none."""
    with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as srv:
        assert _taken(srv, 40) < 40
