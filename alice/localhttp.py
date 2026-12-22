"""HTTP servers on 127.0.0.1 that start listening at once.

HTTPServer.server_bind looks up the bound address's full host name (socket.getfqdn) before the server listens.
On macOS that took about 35 s (#575): a client that gave up sooner saw a server that never answered. The name is
only used for the SERVER_NAME of CGI requests, which these local servers never serve.

They also let more connections wait than Python's 5: a page asks for a dozen files, its state and its event stream in one
moment. Windows refuses what doesn't fit, and a browser asks for a picture or a script only once (#1696).
"""

from __future__ import annotations

import socketserver
from http.server import HTTPServer, ThreadingHTTPServer


WAITING = 128  # connections that may wait to be taken; the most that macOS allows


def _bind_without_lookup(server: HTTPServer) -> None:
    socketserver.TCPServer.server_bind(server)
    host, port = server.server_address[:2]
    server.server_name = str(host)
    server.server_port = int(port)


class LocalHTTPServer(HTTPServer):
    request_queue_size = WAITING

    def server_bind(self) -> None:
        _bind_without_lookup(self)


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    request_queue_size = WAITING

    def server_bind(self) -> None:
        _bind_without_lookup(self)
