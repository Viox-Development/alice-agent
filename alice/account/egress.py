"""What an account's core on the server may connect to: the public internet and the account's own CLIProxyAPI.

The core calls addresses that come from the account (a provider's base_url, a page to fetch). A check made beforehand is not
enough: it looks a name up once, and the connection looks it up again. So the rule sits where Python looks up the address it
is about to connect to, and the addresses that pass are the ones the socket gets (#1284). It covers every library in the
process that connects through `socket`.

The deploy's kernel rules (alice-egress in scripts/deploy_oracle.sh) keep the service user off private networks as well;
they leave loopback open, which this doesn't.
"""

from __future__ import annotations

import contextlib
import ipaddress
import socket
from typing import Any, Callable, Iterator


def plain(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """The address without its zone, and an IPv4 one inside IPv6 (::ffff:127.0.0.1) as the IPv4 it is."""
    a = ipaddress.ip_address(address.split("%", 1)[0])
    return getattr(a, "ipv4_mapped", None) or a


def may_connect(address: str, port: int, own_ports: set[int]) -> bool:
    try:
        a = plain(address)
    except ValueError:
        return False
    if a.is_loopback:
        return port in own_ports
    return a.is_global and not a.is_multicast


@contextlib.contextmanager
def guarded(own_ports: Callable[[], set[int]]) -> Iterator[None]:
    """While it lasts, no lookup made for a connection in this process gives an address may_connect() refuses. own_ports is
    asked each time: the account's CLIProxyAPI starts after the core and may come back on another port."""
    real = socket.getaddrinfo

    def lookup(host: Any, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        found = real(host, port, *args, **kwargs)
        if not port or host is None:  # nobody connects without a port, and no host means an address to listen on
            return found
        ports = own_ports()
        kept = [i for i in found if may_connect(str(i[4][0]), int(i[4][1]), ports)]
        if found and not kept:
            raise socket.gaierror(socket.EAI_NONAME, "not a public address, refused on the server")
        return kept

    socket.getaddrinfo = lookup
    try:
        yield
    finally:
        if socket.getaddrinfo is lookup:
            socket.getaddrinfo = real
