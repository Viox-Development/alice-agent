"""People's ALICEs for the web: one process each (alice/app/web_host.py), started when its person comes and ended when
they have been gone for a while, and the way to it, a Unix socket.

An ALICE with an open tab, or with work going on, is never ended to make room for another: whoever comes when the server
is full is told so (Full). web_app_command() is the only place that says how one is started.
"""

from __future__ import annotations

import http.client
import io
import json
import os
import secrets
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alice import cloud, hosts
from alice.app import web_host

START = 60.0  # seconds a new ALICE has to answer
AGAIN = 10.0  # ... and until one that didn't is tried again
SCAN = 10.0  # how often the ones without a tab are looked at
LONGEST = 12 * 3600.0  # work without a tab goes on this long (a question nobody answers would keep it for ever)
AWAY = 60.0  # one whose last tab was just closed keeps its place this long: that may be a reload
MOST_AT_ONCE = 48  # requests to one ALICE; a tab holds one for its events and sends a dozen when it opens
CONNECT = 10.0
MAX_HEAD = 64 * 1024
UNIX = hasattr(socket, "AF_UNIX")

CONTAINED = False  # web_app_command() gives each account a container of its own; until then only tests and scripts/web_app

Launch = Callable[[str, Path, Path, str, str], tuple[list[str], dict[str, str]]]


class Full(Exception):
    """No place for one more ALICE now."""


class Busy(Exception):
    """Too many requests to this ALICE at once."""


class Down(Exception):
    """This ALICE didn't start, or doesn't answer."""


def home(account: str, root: Path) -> Path:
    """What this account's ALICE on the web keeps. In the account's folder, so it goes when the account does."""
    return hosts.account_home(account, root) / "web"


def web_app_command(account: str, root: Path, path: Path, token: str, lang: str) -> tuple[list[str], dict[str, str]]:
    """The command that runs one account's ALICE, and its whole environment. It must listen on the socket `path`, take
    only requests with `token`, keep everything in home(account), and end on SIGTERM.

    This one is a plain process of the server's own user, for development and tests: ALICE runs commands, so for people
    you don't know it has to be a container of the account's own."""
    base = {k: v for k, v in os.environ.items() if k in cloud.PASS_ENV}
    place = str(home(account, root))
    return [sys.executable, "-m", "alice.app.web_host", "--socket", str(path)], {
        **base, "HOME": place, "USERPROFILE": place, "ALICE_HOME": str(home(account, root) / ".alice"),
        "ALICE_ACCOUNT": account, "ALICE_PLACE": hosts.WEB, "PYTHONUNBUFFERED": "1",
        web_host.TOKEN: token, web_host.LANG: lang}


# ------------------------------------------------------------------------------------------------- talking to one
def connect(path: Path) -> socket.socket:
    """A connection to an ALICE's socket. Never through a link: what is in that folder may be the account's to change,
    and a link could lead to another account's socket, or to one of the server's own."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    fd = -1
    try:
        sock.settimeout(CONNECT)
        if hasattr(os, "O_PATH"):  # Linux: exactly the socket that was looked at
            fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
            if not stat.S_ISSOCK(os.fstat(fd).st_mode):
                raise OSError("not a socket")
            sock.connect(f"/proc/self/fd/{fd}")
        else:
            if path.is_symlink():
                raise OSError("not a socket")
            sock.connect(str(path))
        return sock
    except BaseException:
        sock.close()
        raise
    finally:
        if fd >= 0:
            os.close(fd)


def send_head(sock: socket.socket, token: str, method: str, target: str, headers: dict[str, str]) -> None:
    """The start of a request. Every value in it was checked or made by the caller; a line break still can't get in."""
    lines = [f"{method} {target} HTTP/1.0", "Host: localhost", f"X-Alice-Token: {token}",
             *(f"{k}: {v}" for k, v in headers.items())]
    if any("\r" in x or "\n" in x for x in lines):
        raise ValueError("a line break in a request")
    sock.sendall("\r\n".join(lines).encode("latin-1") + b"\r\n\r\n")


def read_head(sock: socket.socket) -> tuple[int, http.client.HTTPMessage, bytes]:
    """(status, headers, what of the body came with them). ValueError for anything that isn't a plain answer."""
    data = b""
    while b"\r\n\r\n" not in data:
        part = sock.recv(8192)
        if not part or len(data) > MAX_HEAD:
            raise ValueError("no answer")
        data += part
    head, _sep, rest = data.partition(b"\r\n\r\n")
    first, _sep, lines = head.partition(b"\r\n")
    words = first.split(None, 2)
    if len(words) < 2 or not words[0].startswith(b"HTTP/1.") or not (words[1].isdigit() and len(words[1]) == 3):
        raise ValueError("no answer")
    try:
        headers = http.client.parse_headers(io.BytesIO(lines + b"\r\n\r\n"))
    except http.client.HTTPException as e:
        raise ValueError("a bad answer") from e
    if headers.get("Transfer-Encoding"):
        raise ValueError("an answer in pieces")
    return int(words[1]), headers, rest


@dataclass
class App:
    account: str
    path: Path
    token: str = field(repr=False)
    proc: cloud.Proc
    ready: threading.Event = field(default_factory=threading.Event)
    down: bool = False
    uses: int = 0
    last: float = 0.0
    works: bool = False  # it was busy at the last look: a turn, or a chat in the background

    def ask(self, target: str, timeout: float = 10.0) -> Any:
        """The JSON answer to a GET of the server's own. OSError or ValueError when there is none."""
        with connect(self.path) as sock:
            sock.settimeout(timeout)
            send_head(sock, self.token, "GET", target, {})
            status, _headers, data = read_head(sock)
            while len(data) < 4_000_000 and (part := sock.recv(65536)):
                data += part
        if status != 200:
            raise ValueError(f"status {status}")
        return json.loads(data)


# ------------------------------------------------------------------------------------------------- keeping them
class WebApps:
    def __init__(self, root: Path, most: int = 8, idle: float = 900.0, launch: Launch = web_app_command,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] | None = None):
        self.root, self.most, self.idle, self.launch, self.clock = root, most, idle, launch, clock
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self._apps: dict[str, App] = {}
        self._failed: dict[str, float] = {}
        self._lock = threading.Lock()
        self._over = threading.Event()
        self._scan = threading.Thread(target=self._look_after, daemon=True, name="web-apps")

    def begin(self) -> None:
        self._scan.start()

    def wake(self, account: str, lang: str = "") -> None:
        """Start the account's ALICE if it isn't running, without waiting for it. Raises Full or Down."""
        with self._lock:
            self._get(account, lang).last = self.clock()

    @contextmanager
    def use(self, account: str, lang: str = "") -> Iterator[App]:
        """The account's ALICE once it answers, kept while this lasts. Raises Full, Busy or Down."""
        with self._lock:
            app = self._get(account, lang)
            if app.uses >= MOST_AT_ONCE:
                raise Busy()
            app.uses += 1
        try:
            if not app.ready.wait(START + 5) or app.down:
                raise Down("it didn't start")
            yield app
        finally:
            with self._lock:
                app.uses -= 1
                app.last = self.clock()

    def peek(self, account: str) -> App | None:
        """The account's ALICE when she runs and answers; nothing starts, and it doesn't count as somebody being there."""
        with self._lock:
            app = self._apps.get(account)
        return app if app is not None and app.ready.is_set() and not app.down else None

    def language(self, account: str) -> str:
        """The language this ALICE is set to, or "" while she isn't running."""
        with self._lock:
            app = self._apps.get(account)
        if app is None or not app.ready.is_set() or app.down:
            return ""
        try:
            return str(app.ask("/api/hello", 3.0).get("lang") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    def running(self) -> list[str]:
        with self._lock:
            return sorted(a for a, app in self._apps.items() if app.proc.poll() is None)

    def end(self, account: str) -> None:
        """Now, whatever it is doing: the account is going away."""
        with self._lock:
            app = self._apps.pop(account, None)
        if app is not None:
            self._end([app])

    def stop(self) -> None:
        self._over.set()
        with self._lock:
            apps = list(self._apps.values())
            self._apps.clear()
        self._end(apps)

    # Under the lock ---------------------------------------------------------------------------------------------
    def _get(self, account: str, lang: str) -> App:
        app = self._apps.get(account)
        if app is not None and (app.down or app.proc.poll() is not None):
            self._forget(app)
            app = None
        return app or self._start(account, lang)

    def _start(self, account: str, lang: str) -> App:
        if self._over.is_set() or hosts.is_closed(account, self.root) or not hosts.account_home(account, self.root).is_dir():
            raise Down("the account has no folder")
        if self.clock() - self._failed.get(account, -AGAIN) < AGAIN:
            raise Down("it didn't start a moment ago")
        if len(self._apps) >= self.most:
            now = self.clock()
            free = [a for a in self._apps.values() if not a.uses and not a.works and now - a.last >= AWAY]
            if not free:
                raise Full()
            gone = min(free, key=lambda a: a.last)
            self._forget(gone)
            threading.Thread(target=self._end, args=([gone],), daemon=True).start()
        folder = self.root / "web-run" / account
        for made in (folder, home(account, self.root)):
            made.mkdir(mode=0o700, parents=True, exist_ok=True)
        path, token = folder / "app.sock", secrets.token_urlsafe(32)
        command, env = self.launch(account, self.root, path, token, lang)
        try:
            with open(folder / "app.log", "wb") as out:
                proc = subprocess.Popen(command, env=env, cwd=str(folder), stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT, close_fds=True, start_new_session=True)
        except OSError as e:
            self._failed[account] = self.clock()
            self.log(f"[web] {account}: could not start: {type(e).__name__}")
            raise Down("it didn't start") from None
        app = self._apps[account] = App(account, path, token, proc, last=self.clock())
        threading.Thread(target=self._wait, args=(app,), daemon=True, name="web-app-start").start()
        return app

    def _forget(self, app: App) -> None:
        if self._apps.get(app.account) is app:
            del self._apps[app.account]

    # ------------------------------------------------------------------------------------------------------------
    def _wait(self, app: App) -> None:
        ends = time.monotonic() + START
        while time.monotonic() < ends and app.proc.poll() is None and not self._over.is_set():
            try:
                app.ask("/api/hello", 5.0)
                self.log(f"[web] {app.account}: started")
                app.ready.set()
                return
            except (OSError, ValueError):
                time.sleep(0.05)
        app.down = True
        with self._lock:
            self._failed[app.account] = self.clock()
            self._forget(app)
        self.log(f"[web] {app.account}: didn't start, see {app.path.parent / 'app.log'}")
        app.ready.set()
        self._end([app])

    def _look_after(self) -> None:
        while not self._over.wait(SCAN):
            try:
                self.look()
            except Exception as e:  # noqa: BLE001 - looked at again in a moment
                self.log(f"[web] looking after the ALICEs failed: {type(e).__name__}")

    def look(self) -> None:
        """End the ones whose person has been gone for `idle` seconds, or whose account is closed."""
        with self._lock:
            apps = list(self._apps.values())
        for app in apps:
            if hosts.is_closed(app.account, self.root):
                self.end(app.account)
                continue
            if app.uses or not app.ready.is_set():
                continue
            app.works = self.clock() - app.last < LONGEST and _works(app)
            with self._lock:
                gone = not app.uses and not app.works and self.clock() - app.last >= self.idle
                if gone:
                    self._forget(app)
            if gone:
                self._end([app])
                self.log(f"[web] {app.account}: nobody there, stopped")

    @staticmethod
    def _end(apps: list[App]) -> None:
        for app in apps:
            if app.proc.poll() is None:
                app.proc.terminate()
        for app in apps:
            try:
                app.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                app.proc.kill()
                app.proc.wait(timeout=5)
            pid = getattr(app.proc, "pid", 0)
            if pid and hasattr(os, "killpg"):  # what it started and left behind
                try:
                    os.killpg(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            app.path.unlink(missing_ok=True)


def _works(app: App) -> bool:
    try:
        state = app.ask("/api/state")
        return bool(state.get("busy") or state.get("running"))
    except (OSError, ValueError, AttributeError):
        return False
