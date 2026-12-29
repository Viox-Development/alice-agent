"""People's ALICEs for the web: one each, started when its person comes and stopped when they have been gone for a while,
and the way to it, a Unix socket.

On a server each is a container of the account's own (Contained: the root helper starts and stops it, alice/web_app.py).
The same program as a plain process of this user (Process) is for development and tests: ALICE runs commands, so for
people you don't know it is no place.

When the server is full, the one whose person has been gone longest makes room. An ALICE with an open tab, or with work
going on, isn't stopped for another; whoever comes then is told that the server is full (Full). Accounts that the
server's owner hasn't allowed more than chatting (`allowed`) share their places on top of that: one of theirs whose
person did nothing for QUIET gives way, and so does the one that had its place longest, after QUIET to an allowed account
and after TURN to another of them. An allowed one never loses its place to one that isn't, not even while it is idle.

A stopped ALICE is started again for what she has planned (plans.py), when there is room to spare.
"""

from __future__ import annotations

import functools
import hashlib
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
from typing import Any, Protocol

from alice import cloud, hosts, web_app
from alice.account import plans
from alice.app import web_host

START = 60.0  # seconds a new ALICE has to answer
AGAIN = 10.0  # ... and until one that didn't is tried again
KNOWN = 1.5  # the page is sent once she answers, or after this long: a full server is known by then
SCAN = 10.0  # how often they are looked at
AWAY = 60.0  # one whose last tab was just closed keeps its place this long: that may be a reload
LONGEST = 12 * 3600.0  # work without a tab goes on this long (a question nobody answers would keep it for ever)
COMMANDS = 3600.0  # ... and a command that merely still runs, like a server she started
QUIET = 1800.0  # a person who did nothing this long only has the tab open; one who gave way waits this long for a new turn
TURN = 4 * 3600.0  # how long an account that isn't allowed keeps its place while others like it wait
NOBODY = 120.0  # one started for a plan is stopped this soon after it
SOON = 600.0  # what is due within this time is waited for
ASK = 300.0  # how often one with an open tab says when she is needed again (for the day the machine restarts)
MOST_AT_ONCE = 64  # requests to one ALICE; each tab holds one for its events and sends a dozen when it opens
CONNECT = 10.0
MAX_HEAD = 64 * 1024
ASKED = 10.0  # seconds for the whole of a short answer to this server's own question, however slowly it comes
SAID = 64 * 1024  # ... and its bytes
LISTS = 200_000  # ... and the lists in it
KEYS = "/api/web/keys"  # where she takes the API keys that her person's computers marked for her
TELL = 20.0  # seconds she has for that, at her start too
TELL_AGAIN = 60.0  # ... and until one who didn't take them is told again
SPACE = 60.0  # what an ALICE takes up on the disk is looked at again after this
UNIX = hasattr(socket, "AF_UNIX")

Launch = Callable[[str, Path, Path, str, str], tuple[list[str], dict[str, str]]]


class Full(Exception):
    """No place for one more ALICE now."""


class GaveWay(Full):
    """... for an account whose place went to another one a moment ago."""


class Busy(Exception):
    """Too many requests to this ALICE at once."""


class Down(Exception):
    """This ALICE didn't start, or doesn't answer."""


class Working(Exception):
    """Restarting this ALICE would break something off. why: "busy" (a turn, a task), "commands" (a program of hers still
    runs) or "silent" (she doesn't say)."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


def home(account: str, root: Path) -> Path:
    """The account has used ALICE on the web when this is there; what a plain process keeps is in it. In the account's
    folder, so it goes when the account does."""
    return hosts.account_home(account, root) / "web"


# ----------------------------------------------------------------------------------------------- where one runs
class Runner(Protocol):
    """How an ALICE is started and stopped. All but alive() may take a while, and none is called under a lock."""

    def start(self, account: str, given: dict[str, Any]) -> tuple[Path, str]:
        """(her socket, the key of every request). given: what she is told (web_host.Given). Raises Full or Down."""
        ...

    def alive(self, account: str) -> bool: ...

    def stop(self, account: str) -> None: ...

    def remove(self, account: str) -> None:
        """Stop her and delete all she keeps outside the account's folder. Raises Down when that isn't done."""
        ...

    def close(self) -> None:
        """The account server ends."""
        ...

    def space(self, account: str) -> tuple[int, int]:
        """(bytes she has used on the disk, how many she may use or 0). Raises Down."""
        ...

    def found(self) -> list[dict[str, Any]]:
        """Each account she keeps something of outside the account's folder: {"account", "running", "current",
        "limited"}. Raises Down."""
        ...


class Contained:
    """A container for each account, through the root helper."""

    def start(self, account: str, given: dict[str, Any]) -> tuple[Path, str]:
        for again in (True, False):
            self._do("app-start", account, given)
            try:
                path, token = web_app.place(account)
                limited = (path.parent / "limited").read_text(encoding="ascii").strip() != "0"
            except OSError as e:
                raise Down(type(e).__name__) from None
            if limited == given["limited"]:
                return path, token
            if again:  # she was running already, with what was right before
                self._do("app-stop", account)
        raise Down("she runs with other rights")

    def alive(self, account: str) -> bool:
        return (web_app.RUN_DIR / account / "token").exists()

    def stop(self, account: str) -> None:
        self._do("app-stop", account)

    def remove(self, account: str) -> None:
        self._do("app-remove", account)

    def close(self) -> None:
        pass  # they go on, and WebApps.adopt() finds them again

    def space(self, account: str) -> tuple[int, int]:
        try:
            return web_app.space(account)
        except (web_app.HelperError, ValueError, KeyError, TypeError) as e:
            raise Down(str(e)) from None

    def found(self) -> list[dict[str, Any]]:
        try:
            return web_app.known()
        except (web_app.HelperError, ValueError) as e:
            raise Down(str(e)) from None

    @staticmethod
    def _do(operation: str, account: str, given: dict[str, Any] | None = None) -> None:
        try:
            code, _out = web_app.ask(operation, account, given)
        except web_app.HelperError as e:
            raise Down(str(e)) from None
        if code == web_app.FULL:
            raise Full()
        if code:
            raise Down(f"{operation}: exit {code}")  # the helper's own words are in the journal (alice-app@)


def process_command(account: str, root: Path, path: Path, token: str, lang: str) -> tuple[list[str], dict[str, str]]:
    """The command that runs an ALICE as a plain process, and its whole environment. It listens on the socket `path`,
    takes only requests with `token`, keeps everything in home(account), and ends on SIGTERM."""
    base = {k: v for k, v in os.environ.items() if k in cloud.PASS_ENV}
    place = str(home(account, root))
    return [sys.executable, "-m", "alice.app.web_host", "--socket", str(path)], {
        **base, "HOME": place, "USERPROFILE": place, "ALICE_HOME": str(home(account, root) / ".alice"),
        "ALICE_ACCOUNT": account, "ALICE_PLACE": hosts.WEB, "PYTHONUNBUFFERED": "1",
        web_host.TOKEN: token, web_host.LANG: lang}


class Process:
    """Development and tests."""

    def __init__(self, root: Path, launch: Launch = process_command):
        self.root, self.launch = root, launch
        self.procs: dict[str, subprocess.Popen[bytes]] = {}
        self.closed = False

    def start(self, account: str, given: dict[str, Any]) -> tuple[Path, str]:
        self.stop(account)  # what one that ended by itself left
        folder = self.root / "web-run" / account
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path, token = folder / "app.sock", secrets.token_urlsafe(32)
        command, env = self.launch(account, self.root, path, token, given["lang"])
        env = {**env, web_host.NAME: given["name"], web_host.LIMITED: "" if given["limited"] else "0"}
        try:
            with open(folder / "app.log", "wb") as out:
                proc = subprocess.Popen(command, env=env, cwd=str(folder), stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT, close_fds=True, start_new_session=True)
        except OSError as e:
            raise Down(type(e).__name__) from None
        self.procs[account] = proc
        if self.closed:
            self.stop(account)
        ends = time.monotonic() + START
        while time.monotonic() < ends and proc.poll() is None:
            try:
                ask(path, token, "/api/hello", 5.0)
                return path, token
            except (OSError, ValueError):
                time.sleep(0.05)
        self.stop(account)
        raise Down(f"see {folder / 'app.log'}")

    def alive(self, account: str) -> bool:
        proc = self.procs.get(account)
        return proc is not None and proc.poll() is None

    def stop(self, account: str) -> None:
        proc = self.procs.pop(account, None)
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        if hasattr(os, "killpg"):  # what it started and left behind
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass  # nothing of its group is left
        (self.root / "web-run" / account / "app.sock").unlink(missing_ok=True)

    remove = stop  # the rest is in the account's folder

    def close(self) -> None:
        self.closed = True
        for account in list(self.procs):
            self.stop(account)

    def space(self, account: str) -> tuple[int, int]:
        used = 0
        for folder, _dirs, files in os.walk(home(account, self.root)):
            for name in files:
                try:
                    used += os.lstat(os.path.join(folder, name)).st_size
                except OSError:
                    continue  # gone meanwhile
        return used, 0

    def found(self) -> list[dict[str, Any]]:
        return []


# ------------------------------------------------------------------------------------------------- talking to one
def connect(path: Path, timeout: float = CONNECT) -> socket.socket:
    """A connection to an ALICE's socket. Never through a link: what is in that folder may be the account's to change,
    and a link could lead to another account's socket, or to one of the server's own."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    fd = -1
    try:
        sock.settimeout(timeout)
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


def _recv(sock: socket.socket, size: int, ends: float) -> bytes:
    """What comes before `ends`. A timeout for each read alone would let a byte now and then hold its thread for ever."""
    left = ends - time.monotonic()
    if left <= 0:
        raise TimeoutError("the answer took too long")
    sock.settimeout(left)
    return sock.recv(size)


def read_head(sock: socket.socket, ends: float | None = None) -> tuple[int, http.client.HTTPMessage, bytes]:
    """(status, headers, what of the body came with them). ValueError for anything that isn't a plain answer. ends: when
    all of it must be here (monotonic)."""
    data, ends = b"", time.monotonic() + 60.0 if ends is None else ends
    while b"\r\n\r\n" not in data:
        part = _recv(sock, 8192, ends)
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


def ask(path: Path, token: str, target: str, timeout: float | None = None, data: dict[str, Any] | None = None,
        most: int = SAID) -> Any:
    """The JSON answer to a GET of the server's own, or a POST of `data`. OSError or ValueError when there is none: also
    when it is longer than `most` bytes, isn't all here after `timeout` seconds, or is nested too deep to read."""
    ends = time.monotonic() + (ASKED if timeout is None else timeout)
    with connect(path, min(CONNECT, max(0.1, ends - time.monotonic()))) as sock:
        if data is None:
            send_head(sock, token, "GET", target, {})
        else:
            body = json.dumps(data).encode()
            send_head(sock, token, "POST", target, {"Content-Type": "application/json", "Content-Length": str(len(body))})
            sock.sendall(body)
        status, _headers, answer = read_head(sock, ends)
        while part := _recv(sock, 65536, ends):
            answer += part
            if len(answer) > most:
                raise ValueError("a long answer")
    if status != 200 and data is None:
        raise ValueError(f"status {status}")
    if answer.count(b"[") + answer.count(b"{") > LISTS:  # each takes many times its size in memory
        raise ValueError("too many lists")
    try:
        return json.loads(answer)
    except RecursionError:
        raise ValueError("too deep") from None


@dataclass
class App:
    account: str
    limited: bool = True
    path: Path = Path()
    token: str = field(default="", repr=False)
    ready: threading.Event = field(default_factory=threading.Event)  # she answers, or didn't start
    failed: type[Exception] | None = None  # Full, GaveWay or Down
    placed: bool = False  # it counts as one of `most`
    current: bool = True  # False: it runs an older version than a new start would
    uses: int = 0
    last: float = 0.0  # when somebody was last there
    did: float = 0.0  # when they last did something: an open tab alone asks for things too
    since: float = 0.0  # when it got its place
    works: bool = False  # she was busy at the last look: a turn, a task, a chat in the background
    alone: bool = False  # started for a plan, and nobody has come since
    asked: float = 0.0
    told: str = field(default="", repr=False)  # which keys she has (a hash)
    told_at: float = -TELL_AGAIN

    @property
    def up(self) -> bool:
        return self.ready.is_set() and self.failed is None

    def ask(self, target: str, timeout: float | None = None) -> Any:
        return ask(self.path, self.token, target, timeout)


# ------------------------------------------------------------------------------------------------- keeping them
class WebApps:
    def __init__(self, root: Path, most: int = 8, idle: float = 900.0, runner: Runner | None = None,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] | None = None,
                 planned: plans.Plans | None = None, given: Callable[[str], dict[str, Any]] | None = None,
                 known: Callable[[str], bool] | None = None, allowed: Callable[[str], bool] | None = None):
        """given: the name and the rights of an account (web_host.Given). known: is there still such an account?
        allowed: may it do more than chat here, by the word of the server's owner (hosts.is_limited)?"""
        self.root, self.most, self.idle, self.clock = root, most, idle, clock
        self.runner: Runner = runner or Contained()
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.planned, self.known = planned, known or (lambda _account: True)
        self.given = given or (lambda _account: {"name": "", "limited": True})
        self.allowed = allowed or (lambda _account: True)
        self.marked: Callable[[str], dict[str, Any]] | None = None  # what goes to KEYS
        self._apps: dict[str, App] = {}
        self._failed: dict[str, float] = {}
        self._ending: dict[str, threading.Event] = {}  # being stopped now
        self._stuck: set[str] = set()  # stopping them failed: they may still run, and keep their places
        self._left: dict[str, tuple[float, float, bool]] = {}  # {account: (had its place since, until, to give way)}
        self._space: dict[str, tuple[float, tuple[int, int]]] = {}
        self._lock = threading.Lock()
        self._room = threading.Lock()  # one at a time looks for a place
        self._over = threading.Event()
        self._scan = threading.Thread(target=self._look_after, daemon=True, name="web-apps")

    def begin(self) -> None:
        self._scan.start()

    def wake(self, account: str, lang: str = "") -> None:
        """Someone is there: start the account's ALICE if she isn't running. Waits KNOWN seconds at most. Raises Full or
        Down."""
        with self._lock:
            app = self._get(account, lang)
            app.last, app.alone = self.clock(), False
            app.did = app.last
        if app.ready.wait(KNOWN) and app.failed:
            raise app.failed()

    @contextmanager
    def use(self, account: str, lang: str = "", did: bool = False) -> Iterator[App]:
        """The account's ALICE once she answers, kept while this lasts. did: its person does something, it isn't the page
        by itself. Raises Full, Busy or Down."""
        with self._lock:
            app = self._get(account, lang)
            if app.uses >= MOST_AT_ONCE:
                raise Busy()
            app.uses += 1
            app.alone = False
            if did:
                app.did = self.clock()
        try:
            if not app.ready.wait(web_app.WAIT + START):
                raise Down("it didn't start")
            if app.failed:
                raise app.failed()
            yield app
        finally:
            with self._lock:
                app.uses -= 1
                app.last = self.clock()

    @contextmanager
    def talk(self, account: str, lang: str = "", did: bool = False) -> Iterator[tuple[App, socket.socket]]:
        """use() with a connection to her. Started again, once, when she ended without a word (a crash, a full memory)."""
        for again in (True, False):
            with self.use(account, lang, did) as app:
                try:
                    sock = connect(app.path)
                except (ConnectionRefusedError, FileNotFoundError):  # nobody has the socket any more
                    if not again:
                        raise
                    self._lost(app)
                    continue
                with sock:
                    yield app, sock
                    return

    def peek(self, account: str) -> App | None:
        """The account's ALICE when she runs and answers; nothing starts, and it doesn't count as somebody being there."""
        with self._lock:
            app = self._apps.get(account)
        return app if app is not None and app.up else None

    def language(self, account: str) -> str:
        """The language this ALICE is set to, or "" while she isn't running."""
        with self._lock:
            app = self._apps.get(account)
        if app is None or not app.up:
            return ""
        try:
            return str(app.ask("/api/hello", 3.0).get("lang") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    def space(self, account: str) -> tuple[int, int] | None:
        """(bytes the account's ALICE has used on the disk, how many she may use or 0), or None when nobody can say."""
        at, said = self._space.get(account, (-SPACE, (0, 0)))
        if self.clock() - at < SPACE:
            return said
        try:
            said = self.runner.space(account)
        except Down as e:
            self.log(f"[web] {account}: its space isn't known: {e}")
            return None
        self._space = {a: v for a, v in self._space.items() if self.clock() - v[0] < SPACE} | {account: (self.clock(), said)}
        return said

    def restart(self, account: str, lang: str = "", sure: bool = False) -> None:
        """Her person wants her stopped and started again, open tabs or not. Raises Working, unless they are sure, when
        that would break something off, and Full or Down as wake() does."""
        with self._lock:
            app = self._apps.get(account)
        if app is not None and app.up:
            if not sure:
                try:
                    said = app.ask("/api/web/idle", 5.0)
                    why = "busy" if said.get("busy") else "commands" if said.get("commands") else ""
                except (OSError, ValueError, AttributeError):
                    why = "silent"
                if why:
                    raise Working(why)
            if self._away(app):
                self.log(f"[web] {account}: stopped to start again, its person asked")
        with self._lock:
            self._failed.pop(account, None)
        self.wake(account, lang)

    def running(self) -> list[str]:
        with self._lock:
            return sorted(a for a, app in self._apps.items() if app.up)

    def end(self, account: str) -> bool:
        """Now, whatever she is doing: the account is going away, or it is emptied. Everything she keeps goes too. False
        when that isn't done yet; clear_up() tries again for an account that is gone."""
        with self._lock:
            app = self._apps.get(account)
            if app is not None:
                self._forget(app)
            over = self._begin_end(account)
        try:
            if app is not None:
                app.ready.wait(web_app.WAIT + START)  # a start can't be broken off
            self.runner.remove(account)
            with self._lock:
                self._stuck.discard(account)
            return True
        except Down as e:
            self.log(f"[web] {account}: not removed yet: {e}")
            return False
        finally:
            self._ended(account, over)

    def stop(self) -> None:
        self._over.set()
        with self._lock:
            self._apps.clear()
        self.runner.close()

    def clear_up(self) -> None:
        """What is left of accounts that are gone: removed by another process, or while the helper didn't answer."""
        try:
            rows = self.runner.found()
        except Down as e:
            return self.log(f"[web] the containers can't be listed: {e}")
        for row in rows:
            if not self.known(str(row["account"])):
                self.log(f"[web] {row['account']}: no such account any more, removing what is left")
                self.end(str(row["account"]))

    def adopt(self) -> None:
        """Those that ran on while the account server was away."""
        try:
            rows = [r for r in self.runner.found() if r.get("running")]
        except Down as e:
            return self.log(f"[web] the containers can't be listed: {e}")
        for row in rows:
            account = str(row["account"])
            try:
                path, token = web_app.place(account)
            except (OSError, ValueError):
                continue  # it didn't come up; the next start begins anew
            app = App(account, bool(row.get("limited", True)), path, token, placed=True, current=bool(row.get("current", True)),
                      last=self.clock(), did=self.clock(), since=self.clock())
            app.ready.set()
            with self._lock:
                self._apps.setdefault(account, app)

    # Under the lock ---------------------------------------------------------------------------------------------
    def _get(self, account: str, lang: str) -> App:
        app = self._apps.get(account)
        if app is not None and app.up and not self.runner.alive(account):
            self._forget(app)
            app = None
        return app or self._start(account, lang)

    def _start(self, account: str, lang: str) -> App:
        if self._over.is_set() or hosts.is_closed(account, self.root) or not hosts.account_home(account, self.root).is_dir():
            raise Down("the account has no folder")
        if self.clock() - self._failed.get(account, -AGAIN) < AGAIN:
            raise Down("it didn't start a moment ago")
        app = self._apps[account] = App(account, last=self.clock(), did=self.clock())
        threading.Thread(target=self._bring_up, args=(app, lang), daemon=True, name="web-app-start").start()
        return app

    def _forget(self, app: App, gave_way: bool = False) -> None:
        if self._apps.get(app.account) is app:
            del self._apps[app.account]
            if app.placed and app.up:  # a turn goes on after a short break, so that a restart makes no new one
                now = self.clock()
                self._left = {a: v for a, v in self._left.items() if now - v[1] < QUIET} | {app.account: (app.since, now, gave_way)}

    def _was_here(self, account: str) -> tuple[float, bool]:
        """(since when its turn goes, did it give way a moment ago)"""
        since, until, gave_way = self._left.get(account, (0.0, -QUIET, False))
        now = self.clock()
        return (since, gave_way) if now - until < QUIET else (now, False)

    def _begin_end(self, account: str) -> threading.Event:
        return self._ending.setdefault(account, threading.Event())

    # ------------------------------------------------------------------------------------------------------------
    def _bring_up(self, app: App, lang: str) -> None:
        try:
            with self._lock:
                if self._apps.get(app.account) is not app:
                    raise Down("the account is going away")
                ending = self._ending.get(app.account)
            if ending is not None:
                ending.wait(web_app.WAIT)
            given = {"lang": lang, **self.given(app.account)}
            app.limited = given["limited"]
            home(app.account, self.root).mkdir(mode=0o700, exist_ok=True)
            with self._room:
                while self._taken(app.account) >= self.most:
                    if not self._make_room(app):
                        raise Full()
                app.placed, app.since = True, self._was_here(app.account)[0]
            while True:
                try:
                    app.path, app.token = self.runner.start(app.account, given)
                    break
                except Full:
                    if not self._make_room(app):
                        raise
            with self._lock:
                self._stuck.discard(app.account)  # hers is this one now
            self.log(f"[web] {app.account}: started")
            self._say(functools.partial(self._tell, app))  # before her person's first request
        except Exception as e:  # noqa: BLE001 - whoever waits for it is told
            app.failed = (GaveWay if self._was_here(app.account)[1] else Full) if isinstance(e, Full) else Down
            with self._lock:
                self._forget(app)
                if app.failed is Down:
                    self._failed[app.account] = self.clock()
            self.log(f"[web] {app.account}: " + ("no place is free" if issubclass(app.failed, Full) else
                                                 f"didn't start: {e if isinstance(e, Down) else type(e).__name__}"))
        finally:
            app.ready.set()

    def _taken(self, comer: str) -> int:
        """The places that others have."""
        with self._lock:
            return len(({a.account for a in self._apps.values() if a.placed} | self._stuck) - {comer})

    def _make_room(self, comer: App) -> bool:
        """Stop the one whose person has been gone longest, of those without a tab and without work; else one of the
        accounts that share their places."""
        allowed = self.allowed(comer.account)
        with self._lock:
            apps = [a for a in self._apps.values() if a.up]
        guests = [a for a in apps if not self.allowed(a.account)]
        for app in sorted((a for a in (apps if allowed else guests) if self._idle(a, AWAY)), key=lambda a: a.last):
            if not self._works(app) and self._stop(app, AWAY):
                self.log(f"[web] {app.account}: stopped for another account")
                return True
        if comer.alone or self._was_here(comer.account)[1]:  # else two open tabs would push each other out for ever
            return False
        now = self.clock()
        quiet = {a.account for a in guests if now - a.did >= QUIET}
        over = {a.account for a in guests if now - a.since >= (QUIET if allowed else TURN)}
        asked = [(self._works(a), a.account not in quiet, a.since, a) for a in guests if a.account in quiet | over]
        for works, *_order, app in sorted(asked, key=lambda x: x[:3]):  # one at work goes last, and one whose person is active late
            if (app.account in over or not works) and self._give_way(app, app.account not in over):
                return True
        return False

    def _give_way(self, app: App, quiet: bool) -> bool:
        """Stop her although somebody is there. quiet: not when they have done something meanwhile."""
        with self._lock:
            if self._apps.get(app.account) is not app or (quiet and self.clock() - app.did < QUIET):
                return False
            self._forget(app, True)
            over = self._begin_end(app.account)
        self._put_down(app, over)
        self.log(f"[web] {app.account}: stopped, its place goes to another account")
        return True

    def _idle(self, app: App, since: float) -> bool:
        return app.up and not app.uses and not app.works and self.clock() - app.last >= since

    def _stop(self, app: App, since: float = 0.0) -> bool:
        """Stop her, unless somebody has come meanwhile."""
        with self._lock:
            if self._apps.get(app.account) is not app or not self._idle(app, since):
                return False
            self._forget(app)
            over = self._begin_end(app.account)
        self._put_down(app, over)
        return True

    def _put_down(self, app: App, over: threading.Event) -> None:
        try:
            self.runner.stop(app.account)
            with self._lock:
                self._stuck.discard(app.account)
        except Down as e:
            with self._lock:
                self._stuck.add(app.account)
            self.log(f"[web] {app.account}: not stopped: {e}")
        finally:
            self._ended(app.account, over)

    def _ended(self, account: str, over: threading.Event) -> None:
        with self._lock:
            if self._ending.get(account) is over:
                del self._ending[account]
        over.set()

    def _lost(self, app: App) -> None:
        """She is gone. The next one who asks gets a new one."""
        if self._away(app):
            self.log(f"[web] {app.account}: ended by itself")

    def _away(self, app: App) -> bool:
        """Stop her whoever is there."""
        with self._lock:
            if self._apps.get(app.account) is not app:
                return False
            self._forget(app)
            over = self._begin_end(app.account)
        self._put_down(app, over)
        return True

    # Looking after them -----------------------------------------------------------------------------------------
    def _look_after(self) -> None:
        self._say(self.adopt)
        while not self._over.wait(SCAN):
            self._say(self.look)

    def _say(self, act: Callable[[], None]) -> None:
        try:
            act()
        except Exception as e:  # noqa: BLE001 - looked at again in a moment
            self.log(f"[web] looking after the ALICEs failed: {type(e).__name__}")

    def look(self) -> None:
        """Stop the ones whose person has been gone for `idle` seconds, whose account is closed, or whose rights have
        changed; start one that has something to do."""
        with self._lock:
            apps = list(self._apps.values())
        for app in apps:
            self._say(functools.partial(self._look_at, app))  # what goes wrong with one is no other's affair
        self._say(self._stop_stuck)
        self._start_planned()

    def _stop_stuck(self) -> None:
        with self._lock:
            stuck = sorted(self._stuck)
        for account in stuck:
            with self._lock:
                if account in self._apps or account in self._ending:
                    continue  # somebody is back, or it is being stopped already
                over = self._begin_end(account)
            self._put_down(App(account), over)

    def _look_at(self, app: App) -> None:
        if hosts.is_closed(app.account, self.root):
            self.end(app.account)
            return
        if not app.up:
            return
        limited = self.given(app.account)["limited"]
        if limited and not app.limited:  # the owner took a right away: at once
            self._away(app)
            self.log(f"[web] {app.account}: stopped, it may run no programs any more")
            return
        self._tell(app)
        if app.uses:
            if self.clock() - app.asked >= ASK:
                self._works(app)
            return
        app.works = self._works(app)
        old = not app.current or limited != app.limited
        if self._stop(app, AWAY if old else min(self.idle, NOBODY) if app.alone else self.idle):
            self.log(f"[web] {app.account}: nobody there, stopped")

    def _tell(self, app: App) -> None:
        """The API keys that her person marked for her, when they aren't the ones she has."""
        if self.marked is None or self.clock() - app.told_at < TELL_AGAIN:
            return
        said = self.marked(app.account)
        mark = hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()
        if mark == app.told:
            return
        try:
            taken = ask(app.path, app.token, KEYS, TELL, said).get("ok") is True
        except (OSError, ValueError, AttributeError):
            taken = False
        if taken:
            app.told = mark
        else:
            app.told_at = self.clock()
            self.log(f"[web] {app.account}: she didn't take her person's keys")

    def _works(self, app: App) -> bool:
        """Is she needed although nobody is there? What she says is bounded: she could say yes for ever."""
        app.asked = now = self.clock()
        gone = now - app.last
        try:
            said = app.ask("/api/web/idle")
            due = said.get("due")
        except (OSError, ValueError, AttributeError):
            return False
        if self.planned is None:
            soon = False
        else:
            wall = self.planned.store._clock()
            due = plans.bounded(due, wall)
            self.planned.note(app.account, due)
            soon = due is not None and due < wall + SOON
        return gone < LONGEST and bool(said.get("busy") or soon) or gone < COMMANDS and bool(said.get("commands"))

    def _start_planned(self) -> None:
        """One at a time, and never into the last places: those are for people who come."""
        for account in self.planned.ready() if self.planned is not None else ():
            with self._lock:
                if account in self._apps:
                    continue
                if len(self._apps) >= self.most - max(1, self.most // 4):
                    return
                assert self.planned is not None
                self.planned.woken(account)
                try:
                    self._get(account, "").alone = True
                except Down:
                    continue
            return
