"""Notifications for browsers that aren't open (Web Push: RFC 8030, 8291 and 8292), for ALICE on the web (web.py).

A person's ALICE never gets anything of the server's: not the key that signs a push, not the address of a browser. She
only writes to the event stream that she sends anyway (alice/app/web_notify.py: {"type": "push", ...}). This server reads
that stream over the same socket the pages use, for accounts that have a browser which asked for notifications, and sends
each one on, encrypted for that browser, through the browser's own push service. So the worst she can do is notify her own
person, and `_Watch.MOST` keeps that within bounds.

* A subscription belongs to a session (browsers.py) and ends with it: signed out here or elsewhere, or run out. Only a
  browser on the person's own computer or phone gets one: a notification shows on a locked screen, for anybody.
* The address a browser gives is where this server will send requests, so only the push services of the browsers count.
* The key pair that names this server to them (VAPID) is made from the server's secret, so nothing more is kept.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from alice.account import webapps

if TYPE_CHECKING:
    from alice.account.browsers import Browser, Browsers

SERVICES = ("fcm.googleapis.com", "updates.push.services.mozilla.com")  # Chrome and its relatives; Firefox
SERVICE_ENDS = (".push.apple.com", ".notify.windows.com")  # Safari; Edge on Windows
_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551  # of P-256
BLOCK = 1024  # every message is filled up to a multiple of this, so its length says nothing
KEEP = 12 * 3600  # seconds a push service keeps one for a browser that is off
SOON = 45  # ... when it is about now: a call rings this long
TOKEN = 12 * 3600.0  # how long the word of who sends it is good for (24 h at most)
TRY = 15.0
_GO = re.compile(r"(chat:[A-Za-z0-9_-]{1,80}|focus|call|)")
_TAG = re.compile(r"[A-Za-z0-9_:.-]{1,80}")


class PushError(ValueError):
    """What the browser gave can't be used."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: Any, size: int) -> bytes:
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}={0,2}", text):
        raise PushError("not a key")
    text = text.rstrip("=")
    data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)) if len(text) % 4 != 1 else b""
    if len(data) != size:
        raise PushError("not a key")
    return data


def service(endpoint: Any) -> str:
    """The origin of a push service that this server sends to. PushError for any other address."""
    if not isinstance(endpoint, str) or not re.fullmatch(r"https://[\x21-\x7e]{1,1500}", endpoint) or "\\" in endpoint:
        raise PushError("not a push service")
    parts = urllib.parse.urlsplit(endpoint)
    host = parts.netloc  # with a user or a port in it, it is none of these
    if host not in SERVICES and not (re.fullmatch(r"[a-z0-9.-]{1,100}", host) and host.endswith(SERVICE_ENDS)):
        raise PushError("not a push service")
    return f"https://{host}"


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def encrypt(text: bytes, browser: bytes, auth: bytes, block: int = BLOCK, salt: bytes = b"",
            own: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """RFC 8291: only the browser with this public key and secret reads it, not its push service. A new key pair and salt
    each time (the last two arguments are for the RFC's own example)."""
    salt, own = salt or os.urandom(16), own or ec.generate_private_key(ec.SECP256R1())
    mine = _point(own.public_key())
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), browser))

    def derive(secret: bytes, salted: bytes, info: bytes, size: int) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=size, salt=salted, info=info).derive(secret)

    secret = derive(shared, auth, b"WebPush: info\0" + browser + mine, 32)
    key = derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(secret, salt, b"Content-Encoding: nonce\0", 12)
    filled = text + b"\x02" + b"\0" * (-(len(text) + 1) % block)
    return salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine + AESGCM(key).encrypt(nonce, filled, None)


@dataclass(frozen=True)
class Note:
    title: str
    body: str
    tag: str  # a newer one with the same takes its place
    go: str  # what a press opens
    now: bool  # a question or a call: it is of no use later

    def message(self) -> bytes:
        """What the service worker shows (static/push-worker.js)."""
        def fit(size: int) -> bytes:
            return json.dumps({"title": self.title, "body": self.body[:size], "tag": self.tag, "go": self.go},
                              ensure_ascii=False).encode()
        text = fit(400)
        return text if len(text) < 3 * BLOCK else fit(100)


def note(event: Any) -> Note | None:
    """A push that ALICE asked for, or None when it isn't one. Nothing of hers is trusted: it is text of a size."""
    if not isinstance(event, dict) or event.get("type") != "push":
        return None

    def text(name: str, most: int) -> str:
        value = event.get(name)
        value = "".join(c if c.isprintable() else " " for c in value[:4 * most]) if isinstance(value, str) else ""
        return " ".join(value.encode("utf-8", "ignore").decode().split())[:most]

    title, tag, go = text("title", 120), text("tag", 80), text("go", 90)
    if not title:
        return None
    return Note(title, text("body", 400), tag if _TAG.fullmatch(tag) else "alice", go if _GO.fullmatch(go) else "",
                event.get("now") is True)


def post(url: str, body: bytes, headers: dict[str, str]) -> int:
    """The push service's status. No redirect is followed: it could lead anywhere."""
    import httpx

    return httpx.post(url, content=body, headers=headers, timeout=TRY, follow_redirects=False).status_code


class Push:
    def __init__(self, browsers: Browsers, apps: webapps.WebApps, contact: str,
                 send: Callable[[str, bytes, dict[str, str]], int] = post, log: Callable[[str], None] | None = None):
        """contact: the server's own https address, for a push service that has something to say to it."""
        self.browsers, self.store, self.apps, self.contact, self.send = browsers, browsers.store, apps, contact, send
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        number = int.from_bytes(self.store.derive(b"web-push-1") + self.store.derive(b"web-push-2"), "big")
        self._key = ec.derive_private_key(number % (_ORDER - 1) + 1, ec.SECP256R1())
        self.key = _b64(_point(self._key.public_key()))
        self._words: dict[str, tuple[float, str]] = {}
        self._watched: dict[str, _Watch] = {}
        self._lock = threading.Lock()
        self._over = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="web-push")
        self._pool = ThreadPoolExecutor(4, "web-push-send")

    def begin(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._over.set()
        for watch in list(self._watched.values()):
            watch.end()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # The page ------------------------------------------------------------------------------------------------------
    def about(self, browser: Browser) -> dict[str, Any]:
        """key: this server's, for the browser's PushManager. on: does this browser get them? own: may it?"""
        row = self.store._row("SELECT endpoint FROM pushes WHERE browser = ?", (browser.id,))
        return {"key": self.key, "own": browser.own, "on": hashlib.sha256(row[0].encode()).hexdigest() if row else ""}

    def subscribe(self, browser: Browser, given: Any) -> None:
        """given: PushSubscription.toJSON(). PushError when it isn't one."""
        if not browser.own:
            raise PushError("a computer that others use too")
        keys = given.get("keys") if isinstance(given, dict) else None
        if not isinstance(keys, dict):
            raise PushError("not a subscription")
        endpoint = given.get("endpoint")
        service(endpoint)
        key, auth = _unb64(keys.get("p256dh"), 65), _unb64(keys.get("auth"), 16)
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), key)
        except ValueError:
            raise PushError("not a key") from None
        with self.store._tx() as db:  # the browser may have been somebody else's session before
            db.execute("DELETE FROM pushes WHERE endpoint = ? OR browser = ?", (endpoint, browser.id))
            db.execute("INSERT INTO pushes (browser, endpoint, key, auth) VALUES (?, ?, ?, ?)", (browser.id, endpoint, key, auth))

    def unsubscribe(self, browser: str) -> None:
        with self.store._tx() as db:
            db.execute("DELETE FROM pushes WHERE browser = ?", (browser,))

    # Sending -------------------------------------------------------------------------------------------------------
    def tell(self, account: str, what: Note) -> None:
        """Send it to every browser of the account that asked for notifications and is still signed in."""
        for browser in self.browsers.of(account):
            row = self.store._row("SELECT endpoint, key, auth FROM pushes WHERE browser = ?", (browser.id,))
            if row is not None and browser.own:
                try:
                    self._pool.submit(self._one, browser.id, *row, what)
                except RuntimeError:
                    return  # the server is stopping

    def _one(self, browser: str, endpoint: str, key: bytes, auth: bytes, what: Note) -> None:
        try:
            origin = service(endpoint)
            headers = {"Authorization": f"vapid t={self._word(origin)}, k={self.key}", "Content-Encoding": "aes128gcm",
                       "Content-Type": "application/octet-stream", "TTL": str(SOON if what.now else KEEP),
                       "Urgency": "high" if what.now else "normal",
                       "Topic": _b64(hashlib.sha256(what.tag.encode()).digest()[:18])}
            status = self.send(endpoint, encrypt(what.message(), key, auth), headers)
        except Exception as e:  # noqa: BLE001 - one that didn't get out is not worth a crash
            self.log(f"[push] could not send: {type(e).__name__}")
            return
        if status in (404, 410):  # the browser took it back
            self.unsubscribe(browser)
        elif status >= 300:
            self.log(f"[push] {urllib.parse.urlsplit(endpoint).hostname} answered {status}")

    def _word(self, origin: str) -> str:
        """Who sends this, signed (RFC 8292). One is used for hours: Apple wants no new one more than once an hour."""
        now = time.time()
        with self._lock:
            until, word = self._words.get(origin, (0.0, ""))
            if until - now < TOKEN / 4:
                until = now + TOKEN
                word = jwt.encode({"aud": origin, "exp": int(until), "sub": self.contact}, self._key, algorithm="ES256")
                self._words[origin] = (until, word)
            return word

    # Listening -----------------------------------------------------------------------------------------------------
    def _run(self) -> None:
        while not self._over.wait(2.0):
            try:
                self.look()
            except Exception as e:  # noqa: BLE001 - looked at again in a moment
                self.log(f"[push] looking for ALICEs failed: {type(e).__name__}")

    def look(self) -> None:
        """Listen to every ALICE that runs and whose person wants to be told, and to no other."""
        rows = self.store._rows("SELECT DISTINCT b.account FROM pushes p JOIN browsers b ON b.id = p.browser")
        wanted = {r[0] for r in rows} & set(self.apps.running())
        for account, watch in list(self._watched.items()):
            if account not in wanted or not watch.thread.is_alive():
                watch.end()
                del self._watched[account]
        for account in wanted - set(self._watched):
            app = self.apps.peek(account)
            if app is not None and not self._over.is_set():
                self._watched[account] = _Watch(self, account, app)


class _Watch:
    """Reads one ALICE's events. It doesn't count as somebody being there: she still stops when nobody is."""

    MOST = 20  # notifications in a WINDOW; more are dropped
    WINDOW = 300.0
    LINE = 2_000_000  # an event longer than this is none of ours
    PUSH = 16_000  # ... and a push is never longer than this
    PAUSE = 0.01  # seconds between two looks: she could send without end, and every other account waits for this process

    def __init__(self, push: Push, account: str, app: webapps.App):
        self.push, self.account, self.app = push, account, app
        self.sock: socket.socket | None = None
        self.over = False
        self.sent: deque[float] = deque(maxlen=self.MOST)
        self.thread = threading.Thread(target=self._run, daemon=True, name="web-push-watch")
        self.thread.start()

    def end(self) -> None:
        self.over = True
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # it is over already

    def _run(self) -> None:
        try:
            with webapps.connect(self.app.path) as self.sock:
                self.sock.settimeout(60)  # she sends a line every 15 s
                webapps.send_head(self.sock, self.app.token, "GET", "/api/events?push=1", {"Accept": "text/event-stream"})
                status, _headers, data = webapps.read_head(self.sock)
                if status != 200:
                    raise ValueError(f"status {status}")
                self.sock.settimeout(60)  # she sends a line every 15 s
                skip = False
                while not self.over:
                    *lines, data = data.split(b"\n")
                    for line in lines:
                        if not skip:
                            self._line(line)
                        skip = False
                    if len(data) > self.LINE:
                        data, skip = b"", True
                    part = self.sock.recv(65536)
                    if not part:
                        return
                    data += part
                    time.sleep(self.PAUSE)
        except (OSError, ValueError):
            time.sleep(1.0)  # she is starting or stopping; look() begins again

    def _line(self, line: bytes) -> None:
        if len(line) > self.PUSH or not line.startswith(b'data: {"type": "push"'):  # as json.dumps writes it; nothing else is even read
            return
        try:
            what = note(json.loads(line[6:]))
        except (ValueError, RecursionError):
            return
        now = time.monotonic()
        while self.sent and now - self.sent[0] > self.WINDOW:
            self.sent.popleft()
        if what is None or self.over or len(self.sent) >= self.MOST:
            return
        self.sent.append(now)
        self.push.tell(self.account, what)
