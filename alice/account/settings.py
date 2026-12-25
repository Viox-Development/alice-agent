"""The account server's own settings: [server], [server.mail], [server.google],
[server.google_tools] and [server.web] in <ALICE_SERVER_ROOT>/config.toml.

Secrets are never in that file: `password_file` and `client_secret_file` name files that only the server's user can
read, outside its data folder (the deploy keeps them in /etc/alice, which the account cores can't see). A part that
isn't set up, or whose secret can't be read, is off: its button doesn't show, and the server says why once at start.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_ACCOUNTS = 50  # accounts a server takes when its config doesn't say (one small machine)
MAX_LOGO = 64 * 1024
DEFAULT_SIGNUPS = 20  # new accounts a day, from everywhere together


@dataclass(frozen=True)
class Mail:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    sender: str  # the From address
    per_day: int = 90  # codes a day, all addresses together (Resend's free plan stops at 100)


GOOGLE_SERVICES = ("google_calendar", "google_workspace", "gmail")


@dataclass(frozen=True)
class Google:
    client_id: str
    client_secret: str = field(repr=False)
    logo: bytes = field(default=b"", repr=False)  # Google's own picture for its button: an SVG or a PNG


@dataclass(frozen=True)
class GoogleTools:
    """The Google client ALICE's users sign in to Gmail, Calendar and Drive with (alice/account/google_tools.py)."""

    client_id: str
    client_secret: str = field(repr=False)
    services: tuple[str, ...]


@dataclass(frozen=True)
class Web:
    """ALICE Lumière in a browser (alice/account/web.py), at https://<public_host>/lumiere."""

    origin: str = ""  # https://<public_host>, which serve.build() fills in; http only in development, on this machine
    running: int = 8  # people's ALICEs running at once
    idle: float = 900.0  # seconds one runs on after its last tab was closed
    new_account_tools: bool = True  # may an account's ALICE run programs, in the account's own container
    site: Path | None = None  # the public site's files: its page about ALICE Lumière is what someone signed out sees

    def __post_init__(self) -> None:
        if not self.origin:
            return
        url = urlsplit(self.origin)
        if not (url.scheme == "https" or (url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost"))):
            raise ValueError("the web address must be https")

    @property
    def host(self) -> str:
        return urlsplit(self.origin).netloc

    @property
    def secure(self) -> bool:
        return self.origin.startswith("https://")


@dataclass(frozen=True)
class Settings:
    signup: bool = True
    max_accounts: int = DEFAULT_ACCOUNTS  # 0: no limit
    signups_per_day: int = DEFAULT_SIGNUPS
    new_account_tools: bool = False  # may a new account's cloud chats run commands and edit files
    former_hosts: tuple[str, ...] = ()  # names this server had before public_host; its pages send people on to that one
    notice: str = ""  # a text file shown on the sign-in page: what is kept and who can read it
    mail: Mail | None = None
    google: Google | None = None
    web: Web | None = None
    google_tools: GoogleTools | None = None
    password_signup: bool = False  # tests only: /v1/signup without the owner's invitation; no config key turns it on
    problems: tuple[str, ...] = ()


def path(root: Path) -> Path:
    return Path(os.environ.get("ALICE_SERVER_ROOT") or root) / "config.toml"


def table(root: Path) -> dict[str, Any]:
    """The [server] table; {} when there is no config. ValueError when it doesn't read."""
    file = path(root)
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8-sig")) if file.exists() else {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"{file} doesn't read: {e}") from None
    server = data.get("server", {})
    if not isinstance(server, dict):
        raise ValueError(f"[server] in {file} must be a table")
    return server


def _secret(name: Any, what: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError(f"{what} must name a file that holds the secret")
    file = Path(name)
    try:
        if sys.platform != "win32" and stat.S_IMODE(file.stat().st_mode) & 0o007:
            raise ValueError(f"{what}: everyone can read {file}; chmod 640 or less")
        value = file.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise ValueError(f"{what} can't be read: {e}") from None
    if not value or "\n" in value:
        raise ValueError(f"{what}: {file} must hold one line, the secret")
    return value


def _mail(t: dict[str, Any]) -> Mail:
    host, user, sender = (str(t.get(k) or "").strip() for k in ("host", "user", "from"))
    port, per_day = t.get("port", 465), t.get("per_day", 90)
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host) or not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", sender):
        raise ValueError("[server.mail] needs host and from (an address)")
    if port not in (465, 587) or not isinstance(per_day, int) or per_day < 1:
        raise ValueError("[server.mail] port is 465 or 587, per_day a whole number")
    return Mail(host, port, user, _secret(t.get("password_file"), "[server.mail] password_file"), sender, per_day)


def _client_id(t: dict[str, Any], what: str) -> str:
    client = str(t.get("client_id") or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z._-]+\.apps\.googleusercontent\.com", client):
        raise ValueError(f"[{what}] needs client_id (…apps.googleusercontent.com)")
    return client


def _google_tools(t: dict[str, Any]) -> GoogleTools:
    services = t.get("services")
    if not isinstance(services, list) or not services or not set(map(str, services)) <= set(GOOGLE_SERVICES):
        raise ValueError(f"[server.google_tools] services must list some of {', '.join(GOOGLE_SERVICES)}")
    return GoogleTools(_client_id(t, "server.google_tools"),
                       _secret(t.get("client_secret_file"), "[server.google_tools] client_secret_file"), tuple(services))


def _google(t: dict[str, Any]) -> Google:
    client = _client_id(t, "server.google")
    logo = b""
    if t.get("logo"):
        try:
            logo = Path(str(t["logo"])).read_bytes()[:MAX_LOGO + 1]
        except OSError as e:
            raise ValueError(f"[server.google] logo can't be read: {e}") from None
        if len(logo) > MAX_LOGO or not (logo.startswith(b"\x89PNG\r\n") or b"<svg" in logo[:1000]):
            raise ValueError(f"[server.google] logo must be an SVG or a PNG of at most {MAX_LOGO // 1024} KB")
    return Google(client, _secret(t.get("client_secret_file"), "[server.google] client_secret_file"), logo)


def _web(t: dict[str, Any]) -> Web | None:
    on, running, idle, site = t.get("on", False), t.get("max_running", Web.running), t.get("idle_minutes", Web.idle / 60), t.get("site", "")
    if type(on) is not bool:
        raise ValueError("[server.web] on must be true or false")
    if type(running) is not int or running < 1 or type(idle) not in (int, float) or not 0 < idle < 1e6:
        raise ValueError("[server.web] max_running and idle_minutes must be numbers above 0")
    tools = t.get("new_account_tools", Web.new_account_tools)
    if type(tools) is not bool:
        raise ValueError("[server.web] new_account_tools must be true or false")
    if not isinstance(site, str) or (site and not Path(site).is_absolute()):
        raise ValueError("[server.web] site must be a folder, with its whole path")
    return Web("", running, idle * 60, tools, Path(site) if site else None) if on else None


def load(root: Path) -> Settings:
    problems: list[str] = []
    try:
        t = table(root)
    except ValueError as e:
        # A config that doesn't read must not open the door wider than its owner meant.
        return Settings(signup=False, problems=(str(e) + "; new accounts are off until it does",))
    most = t.get("max_accounts", DEFAULT_ACCOUNTS)
    if not isinstance(most, int) or isinstance(most, bool) or most < 0:
        problems.append(f"[server] max_accounts must be a whole number; using {DEFAULT_ACCOUNTS}")
        most = DEFAULT_ACCOUNTS
    daily = t.get("signups_per_day", DEFAULT_SIGNUPS)
    if not isinstance(daily, int) or isinstance(daily, bool) or daily < 1:
        problems.append(f"[server] signups_per_day must be a whole number from 1; using {DEFAULT_SIGNUPS}")
        daily = DEFAULT_SIGNUPS
    parts: dict[str, Any] = {}
    for name, make in (("mail", _mail), ("google", _google), ("web", _web), ("google_tools", _google_tools)):
        if isinstance(t.get(name), dict):
            try:
                parts[name] = make(t[name])
            except ValueError as e:
                problems.append(str(e))
    notice = ""
    if t.get("notice"):
        try:
            notice = Path(str(t["notice"])).read_text(encoding="utf-8")[:20_000]
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"[server] notice can't be read: {e}")
    former = t.get("former_hosts", [])
    if not isinstance(former, list) or not all(isinstance(h, str) and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", h) for h in former):
        problems.append("[server] former_hosts must be a list of host names")
        former = []
    return Settings(former_hosts=tuple(h.lower() for h in former), signup=t.get("signup", True) is not False, max_accounts=most, signups_per_day=daily,
                    new_account_tools=t.get("new_account_tools", False) is True, notice=notice,
                    problems=tuple(problems), **parts)
