"""Phone bridge: access ALICE from the phone's browser and live watch data.

A separate server exposed to the local network (default port 8765). Address on the phone:
  http://<computer-IP>:8765/m?t=<token>         -> phone web app (chat, computer, screen)
  POST http://<IP>:8765/api/watch  (X-Alice-Token: <token>, JSON {"hr": 88})  -> live heart rate
The token is persisted in ~/.alice/phone-token; this way bookmarks and automation on the phone
work across restarts. Changed via `alice phone --new-token`.

The token is only carried in the URL on the first visit (QR / bookmark): the server converts it to an HttpOnly,
SameSite=Strict cookie and redirects to the tokenless URL; the page then communicates via cookie and
X-Alice-Token / "Authorization: Bearer" header (see phone_handler). At the LAN address the cookie and the page hold a
pass for that address (lan_pass) instead of the token, and the app asks for a proof (lan_proof) before it sends anything.
The connection is plain HTTP on the LAN: someone on the same network can sniff traffic. No built-in TLS (`cryptography` needed for self-signed certs is not
an ALICE dependency and Android WebView does not accept self-signed certificates without extra code); for access
outside the home or from untrusted networks, use the HTTPS relay server (relay.py, `alice relay`).

The Android app (android/) carries the same interface (bundled, #1214) and adds speech recognition, notifications,
calling, and QR pairing. The APK comes from GitHub Releases (APP_DOWNLOAD), and the app updates itself from there; the
computer no longer serves it. In the browser over plain HTTP, the microphone cannot open; voice input there uses the phone's
audio recorder.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import socket
import time
from pathlib import Path
from typing import Any

from alice.config import Config, alice_home
from alice.i18n import _


def lan_ip() -> str:
    """Local network IP of the computer (without sending packets, via routing table)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _hide(p: Path) -> None:
    """Prevent sandboxed (low-integrity) commands from reading the token: otherwise they could control the computer
    with full privileges via the phone server on 127.0.0.1."""
    try:
        from alice.sandbox import hide_from_sandbox

        hide_from_sandbox(p)
    except Exception:  # noqa: BLE001 - if labeling fails, token still works
        pass


def token(new: bool = False) -> str:
    p = alice_home() / "phone-token"
    if not new and p.exists():
        t = p.read_text(encoding="utf-8").strip()
        if len(t) >= 24:
            _hide(p)  # ensure files written by older versions are also labeled
            return t
    t = secrets.token_urlsafe(24)
    p.parent.mkdir(parents=True, exist_ok=True)
    # The old file (or a link planted in its place) is removed and a new one is created owner-only (0600) and
    # labelled for the sandbox while still empty: the key is never readable by another user or a sandboxed program,
    # not even for the moment between writing it and tightening it.
    for attempt in range(2):
        p.unlink(missing_ok=True)
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:  # another ALICE process wrote its key in between: replace it once more
            if attempt:
                raise
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        _hide(p)
        fh.write(t)
    return t


def pair_url(ip: str, port: int, tok: str) -> str:
    """Pairing URL for the phone. Includes the relay address if remote access is set up: phone uses LAN address
    at home and relay server when away."""
    from urllib.parse import quote

    from alice.app import relay

    url = f"http://{ip}:{port}/m?t={tok}"
    s = relay.settings()
    return url + (f"&r={quote(s['url'], safe='')}" if s else "")


def _relay_log(line: str) -> None:
    try:
        from datetime import datetime

        with (alice_home() / "relay.log").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
    except OSError:
        pass  # logging must not break the relay


# The latest published release's APK (drafts and pre-releases are never "latest").
APP_DOWNLOAD = "https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk"
COOKIE = "alice_phone"
COOKIE_MAX_AGE = 400 * 24 * 3600  # longest duration allowed by browsers: allows phone bookmark to work without QR
ENTRY_PAGES = ("/m", "/")  # QR/bookmark URLs: ?t= is accepted once here and converted to a cookie


# At home the app reaches this computer by an address that only means something on this network. So it asks first:
# GET /api/v1/lan/proof?n=<64 hex digits it just made up>, without any key. The answer {"until", "proof"} shows that this
# computer has the phone's key, at the address the phone dialled. From then on the app sends a pass, never the key: made
# from the key on both sides, for this address, until that time. docs/dev/phone-app.md describes it; the same is in
# android/.../LanProof.java and static/backend.js, and the tests of all three share one example.
LAN_PROOF = "/api/lan/proof"
LAN_PASS_TTL = 10 * 60  # seconds; the app asks again every minute
_NONCE = re.compile(r"[0-9a-f]{64}")
_PASS = re.compile(r"lan1\.([0-9]{1,12})\.([0-9a-f]{64})")


def _lan_mac(key: str, purpose: str, address: str, *rest: str) -> str:
    """Bound to its purpose: an answer to the question can't be used as a pass, nor as any other signature of the key."""
    return hmac.new(key.encode("utf-8"), "\n".join(("alice-lan/1", purpose, address, *rest)).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def lan_proof(key: str, address: str, nonce: str, until: int) -> str:
    return _lan_mac(key, "proof", address, nonce, str(until))


def lan_pass(key: str, address: str, until: int) -> str:
    """What opens ALICE at this address ("192.168.1.24:8765") until then, in the key's place."""
    return f"lan1.{until}.{_lan_mac(key, 'pass', address, str(until))}"


def lan_pass_ok(key: str, address: str, given: str, now: float) -> bool:
    m = _PASS.fullmatch(given)
    return bool(m and address and hmac.compare_digest(_lan_mac(key, "pass", address, m[1]), m[2]) and int(m[1]) >= now)


def lan_address(own: Any, peer: Any) -> str:
    """The address of this computer that a connection came in at, "" when it didn't come over the local network. The relay
    and the account hand their requests over on 127.0.0.1, and a forwarded port brings a public sender to a private
    address: a question passed on from elsewhere must not get an answer, and a pass is worth nothing there."""
    try:
        me, other = ipaddress.ip_address(own[0]), ipaddress.ip_address(peer[0])
    except ValueError:
        return ""
    if me.is_loopback or other.is_loopback or (other.is_global and not me.is_global):
        return ""
    return f"{own[0]}:{own[1]}"


def phone_handler(base: type, state) -> type:
    """Request handler for the phone server: prevents token leakage in URLs.

    - If an entry page (/m?t=..., /?t=...) arrives with the valid token, an HttpOnly + SameSite=Strict cookie is set
      and redirected (303) to the tokenless URL: token is not left in browser history, screenshots, or bookmarks.
    - On the local network the cookie is a pass for this address (lan_pass), also for a browser that still has the token
      itself: the token crosses the network once, with the QR code. A pass works wherever the token does.
    - Subsequent GETs are verified via cookie, API calls via X-Alice-Token or "Authorization: Bearer" header.
      POST requires header only: cookie alone is insufficient for state-changing requests (defense-in-depth against
      CSRF; SameSite already mitigates).
    - ?t= is still accepted on APIs: older app versions installed on phones (event stream, accessibility check) and
      watch automations use it; new frontend code does not include token in URL.
    """
    from http.cookies import CookieError, SimpleCookie
    from urllib.parse import parse_qs, urlencode, urlparse

    from alice.app.server import _same

    class PhoneHandler(base):  # type: ignore[misc, valid-type]
        phone = True  # routes only the PC itself may use (Settings → Connections → Cloud and phone) check this

        def _cookie_token(self) -> str:
            raw = self.headers.get("Cookie") or ""
            if not raw:
                return ""
            try:
                jar = SimpleCookie()
                jar.load(raw)
            except CookieError:
                return ""
            m = jar.get(COOKIE)
            return m.value if m is not None else ""

        def _lan(self) -> str:
            return lan_address(self.connection.getsockname(), self.client_address)

        def _opens(self, given: str) -> bool:
            if not given:
                return False
            return _same(given, state.token) or lan_pass_ok(state.token, self._lan(), given, time.time())

        def _token_ok(self, query: dict[str, list[str]]) -> bool:
            auth = self.headers.get("Authorization") or ""
            given = [auth[7:].strip() if auth[:7].lower() == "bearer " else "",
                     self.headers.get("X-Alice-Token") or (query.get("t") or [""])[0],
                     self._cookie_token() if self.command in ("GET", "HEAD") else ""]
            self._opened = next((g for g in given if self._opens(g)), "")
            return bool(self._opened)

        def _page_token(self) -> str:
            return self._opened  # a page opened with a pass gets that pass, never the key

        def _get(self) -> None:
            u = urlparse(self.path)
            if u.path == LAN_PROOF and self._host_ok() and self._origin_ok():
                return self._prove((parse_qs(u.query).get("n") or [""])[0])
            if u.path in ENTRY_PAGES and self._host_ok() and self._origin_ok():
                q = parse_qs(u.query, keep_blank_values=True)
                given = (q.get("t") or [""])[0]
                if self._opens(given):
                    return self._pair_redirect(u.path, q, given)
                if "t" not in q and _same(self._cookie_token(), state.token) and self._lan():
                    return self._pair_redirect(u.path, q, state.token)
            return super()._get()

        def _prove(self, nonce: str) -> None:
            address = self._lan()
            if not address or not _NONCE.fullmatch(nonce):
                return self._deny()
            until = int(time.time()) + LAN_PASS_TTL
            return self._json({"until": until, "proof": lan_proof(state.token, address, nonce, until)})

        def _pair_redirect(self, path: str, q: dict[str, list[str]], given: str) -> None:
            if _same(given, state.token) and self._lan():
                given = lan_pass(state.token, self._lan(), int(time.time()) + COOKIE_MAX_AGE)
            rest = urlencode([(k, v) for k, vs in q.items() if k != "t" for v in vs])
            host = (self.headers.get("Host") or "").split(":")[0]
            from alice.app import relay

            # Relay server is HTTPS: cookies originating from there must only go over HTTPS. LAN is plain HTTP (no Secure).
            secure = "; Secure" if host and host == relay.host() else ""
            self.send_response(303)
            self.send_header("Location", path + ("?" + rest if rest else ""))
            self.send_header("Set-Cookie", f"{COOKIE}={given}; Path=/; Max-Age={COOKIE_MAX_AGE}; HttpOnly; "
                                           f"SameSite=Strict{secure}")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", "0")
            self.end_headers()

    return PhoneHandler


class PhoneServer:
    def __init__(self, cfg: Config, store=None, port: int | None = None, new_token: bool = False, state=None):
        from alice.app.server import AppServer, AppState, start_mode
        from alice.core.store import Store

        self.ip = lan_ip()
        self.state = state or AppState(cfg, Path.home(), start_mode(cfg))
        self.state.token = token(new_token)
        self.state.allowed_hosts = {"127.0.0.1", "localhost", self.ip}
        from alice.app import relay

        relay_host = relay.host()
        if relay_host:  # requests coming from outside home via relay server (see relay.py)
            self.state.allowed_hosts.add(relay_host)
        self._own_store = store is None  # stop() closes the store only if we opened it ourselves
        self.state.watch_store = store or Store()
        self.port = int(port if port is not None else cfg.data.get("phone", {}).get("port", 8765))
        self.server = AppServer(self.state, self.port, host="0.0.0.0", owns_state=state is None)
        httpd = self.server.httpd
        if getattr(httpd, "RequestHandlerClass", None) is not None:  # can be a mock server in tests
            httpd.RequestHandlerClass = phone_handler(httpd.RequestHandlerClass, self.state)
        self.server.start()
        self.relay = relay.start_for(self.server.httpd.server_address[1], log=_relay_log)
        self.gateway = None
        if hasattr(type(self.state), "account"):  # a real AppState: tests often pass a stand-in
            from alice.app import gatewaybridge

            st = self.state
            self.gateway = gatewaybridge.start_for(self.server.httpd.server_address[1], st.account.client,
                                                   lambda: st.token)
        from alice.app import call

        calls = getattr(self.state, "calls", None)  # can be mock state in tests
        if calls is not None:
            call.register(calls)  # allow ALICE to place phone calls (phone_call tool)

    @property
    def url(self) -> str:
        return pair_url(self.ip, self.server.httpd.server_address[1], self.state.token)

    @property
    def app_url(self) -> str:
        return APP_DOWNLOAD

    @property
    def projects_url(self) -> str:
        return f"http://{self.ip}:{self.server.httpd.server_address[1]}/?t={self.state.token}#projects"

    @property
    def watch_url(self) -> str:
        return f"http://{self.ip}:{self.server.httpd.server_address[1]}/api/watch"

    def stop(self) -> None:
        from alice.app import call

        if call.current() is getattr(self.state, "_calls", None):
            call.register(None)
        if self.relay is not None:
            self.relay.stop()
        if self.gateway is not None:
            self.gateway.stop()
        self.server.stop()
        if self._own_store and self.state.watch_store is not None:
            self.state.watch_store.close()
            self.state.watch_store = None


def print_qr(console, text: str) -> None:
    try:
        import qrcode

        qr = qrcode.QRCode(border=1)
        qr.add_data(text)
        qr.make()
        for row in qr.get_matrix():
            console.print("".join("██" if c else "  " for c in row))
    except ImportError:
        from alice.deps import install_line

        console.print(_("(no QR code here: the qrcode package is missing. Open the link above on the phone, or: {how})", how=install_line("app")))


def phone_cmd(argv: list[str]) -> int:
    from rich.console import Console

    from alice.config import load_config

    console = Console(highlight=False)
    cfg = load_config()
    ps = PhoneServer(cfg, new_token="--new-token" in argv)
    console.print(_("[bold magenta]ALICE phone bridge[/] is on.\n"
                    "Scan the QR with the phone's camera (same Wi-Fi): [bold]{url}[/]\n"
                    "In the ALICE app, scan it with the app itself; the camera opens the page in the browser, and the app can be installed from there.\n"
                    "Android app (direct): {app_url}\n"
                    "Projects (watch, reply, approve): {projects_url}\n"
                    "Live watch data: POST {watch_url}  header X-Alice-Token: {token}  ",
                    url=ps.url, app_url=ps.app_url, projects_url=ps.projects_url, watch_url=ps.watch_url,
                    token=ps.state.token) + 'body {"hr": 88}')
    print_qr(console, ps.url)
    console.print("[dim]" + _("The Windows firewall may ask for permission on first start (private network).") + " " + _("Ctrl+C to quit") + "[/]")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass  # Ctrl+C: shut down quietly
    finally:
        ps.stop()
    return 0


def watch_cmd(argv: list[str]) -> int:
    """alice watch status | import <Gadgetbridge.db>"""
    from rich.console import Console

    from alice.core.store import Store
    from alice.health.watch import cadence, import_gadgetbridge

    console = Console(highlight=False)
    sub = argv[0] if argv else "status"
    with Store() as st:
        if sub == "import" and len(argv) > 1:
            added = import_gadgetbridge(Path(argv[1]).expanduser(), st)
            console.print("[green]" + _("imported:") + "[/] " + (", ".join(f"{k} {v}" for k, v in added.items()) or _("no new data")))
            sub = "status"
        if sub == "status":
            for key in ("watch.hr", "watch.steps", "watch.stress", "watch.spo2"):
                c = cadence(st, key)
                if not c["count"] and c["last_age_s"] is None:
                    continue
                age = c["last_age_s"]
                age_s = _("never") if age is None else (_("{n} s ago", n=f"{age:.0f}") if age < 120 else _("{n} min ago", n=f"{age / 60:.0f}")
                                                   if age < 7200 else _("{n} h ago", n=f"{age / 3600:.1f}"))
                gap = c.get("median_gap_s")
                gap_s = _(", typical gap {n} s", n=f"{gap:.0f}") if gap is not None else ""
                console.print((f"[bold]{key}[/]: " + _("{count} samples in the last 24 hours, last sample {age}", count=c['count'], age=age_s)
                              + f"{gap_s}\n  → {c['verdict']}"))
            if not st.keys("watch.*"):
                console.print("[yellow]" + _("no watch data yet.") + "[/] " + _("Turn on automatic export in Gadgetbridge, sync the file to the "
                              "computer and set \\[watch] export_path in the config; or run alice watch import <Gadgetbridge.db>"))
            return 0
        console.print(watch_cmd.__doc__, markup=False)
        return 2
