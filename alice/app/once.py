"""One-time addresses for ALICE's browser windows.

A browser is told what to open on its command line, and every program of the same user can read that. So the address
there has a code instead of the server's key: the server takes each code once, within LIFE seconds, and sends the
browser on to the page. ALICE's own helpers get the address another way (alice/app/live.py, through a pipe)."""

from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from typing import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

LIFE = 120.0  # s: a browser that starts cold on a slow disk still arrives in time
PAGES = ("/", "/quick", "/live")  # the pages that open in a window on this computer
WAIT = 10.0  # s for the server to give a code
OWN = "http://127.0.0.1:"


class Codes:
    """The codes a server gave and nobody has used yet."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._open: dict[str, float] = {}
        self._lock = threading.Lock()

    def new(self) -> str:
        code, now = secrets.token_urlsafe(24), self._clock()
        with self._lock:
            self._open = {c: until for c, until in self._open.items() if until > now}
            self._open[code] = now + LIFE
        return code

    def take(self, code: str) -> bool:
        """True once for each code, while it is valid."""
        with self._lock:
            until = self._open.pop(code, None)
        return until is not None and until > self._clock()


def address(url: str) -> str:
    """`url` (one of ALICE's own pages, with the key in it) as it may stand on a command line.

    A server from before the codes answers 404: the window still opens there, with the address as it was. When the
    server doesn't answer at all, the key is left out."""
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    key = dict(query).get("t", "")
    if not url.startswith(OWN) or not key:
        return url
    rest, code = [(k, v) for k, v in query if k != "t"], ""
    ask = urllib.request.Request(f"{parts.scheme}://{parts.netloc}/api/once", data=b"{}", method="POST",
                                 headers={"X-Alice-Token": key, "Content-Type": "application/json"})
    try:
        # no proxy: the request carries the key and stays on this computer
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(ask, timeout=WAIT) as r:
            code = str(json.loads(r.read()).get("code") or "")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return url
    except (OSError, ValueError, AttributeError):
        pass  # not running, or not ALICE: the key is of no use there
    query = ([("c", code)] if code else []) + rest
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
