"""HTTP hooks: send an event to an address of the user's (Discord, ntfy, an own server) instead of running a command.

  [[hooks.TaskEnd]]
  type = "http"
  url = "${DISCORD_WEBHOOK}"        # the address, or a name from ~/.alice/.env, since such an address is often a secret
  fields = ["name", "ok"]           # what is sent besides the event's name; nothing else leaves the computer
  format = "discord"                # json (default) | text (ntfy) | discord

An event can hold private things (arguments, file contents, answers), so this is strict:
- Off until the user turns it on ([agent] http_hooks), and only with addresses from the user's own config or Settings.
  The hooks tool can't add one; a change to the files or the switch in another way asks first (_own_safety in
  alice/permissions.py, which reads the command and so can't catch every trick).
- Only the chosen fields are sent, shortened, and with keys in them masked.
- https, or http inside the own network. A redirect is not followed: it would take the event to an address nobody chose.
- The answer is not read. The address never appears in an error, in the history or in what the model sees, only its host.
"""

from __future__ import annotations

import http.client
import ipaddress
import itertools
import json
import os
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

from alice.filelock import file_lock

FIELDS = ("tool", "cwd", "args", "result", "is_error", "prompt", "reply", "kind", "id", "name", "ok", "code", "secs", "status",
          "summary", "risk", "level", "note", "ended", "session", "messages")
FORMATS = ("json", "text", "discord")
_keeping = threading.Lock()
MAX_TEXT = 2000  # characters of one value
MAX_ITEMS = 50
_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PART = re.compile(r"[A-Za-z_][\w-]*")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirect)
# http is only for the own network: a proxy outside it would get the address and the event in plain text.
_direct = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


def _own_network(host: str) -> bool:
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def _check(url: str) -> None:
    try:
        u = urlsplit(url)
        host, _port = u.hostname or "", u.port
    except ValueError:
        raise ValueError("the address is not valid") from None  # never with the address in it
    if re.search(r"[\s\x00-\x1f\x7f\"']", url) or not host:
        raise ValueError("the address is not valid")
    if u.username is not None or u.password is not None:
        raise ValueError("put no name or password in the address")
    if u.scheme != "https" and not (u.scheme == "http" and _own_network(host)):
        raise ValueError("the address must start with https:// (http:// only inside your own network)")


def _filled(url: str) -> str:
    """The address with ${NAME} filled in from the environment, or from ~/.alice/.env when it was added after the start."""
    from alice.config import read_env

    def fill(m: re.Match[str]) -> str:
        value = os.environ.get(m[1], "").strip() or read_env().get(m[1], "").strip()
        if not value:
            raise ValueError(f"{m[1]} is not set in ~/.alice/.env")
        return value

    url = _NAME.sub(fill, url.strip())
    _check(url)
    return url


def check(url: str, fields: Iterable[str], form: str) -> None:
    """Raises ValueError when an HTTP hook can't be saved like this. A name that isn't set yet is fine."""
    if not url.strip():
        raise ValueError("the address is empty")
    if _NAME.search(url) is None:
        _check(url.strip())
    if form not in FORMATS:
        raise ValueError(f"unknown format: {form} (formats: {', '.join(FORMATS)})")
    for f in fields:
        first, *rest = f.split(".")
        if first not in FIELDS or not all(_PART.fullmatch(p) for p in rest):
            raise ValueError(f"unknown field: {f} (fields: {', '.join(FIELDS)}; args.path for one argument)")


@contextmanager
def saving() -> Iterator[None]:
    """Hold this from keep() until the hook is saved. Two windows saving at once must not take the same name (one hook
    would send to the other's address) or clear a name the other is about to use."""
    from alice.config import alice_home

    alice_home().mkdir(parents=True, exist_ok=True)
    with _keeping, file_lock(alice_home() / "hook-urls.lock"):
        yield


def keep(url: str) -> str:
    """Put an address typed in Settings into ~/.alice/.env and give back the ${NAME} to save: hooks.toml can be read by
    the model and is easily shared, .env is neither."""
    from alice.config import read_env, set_env_value

    url = url.strip()
    if _NAME.search(url):
        return url
    saved = read_env()
    name = next((k for k, v in saved.items() if k.startswith("HOOK_URL_") and v == url), "")
    if not name:
        name = next(f"HOOK_URL_{n}" for n in itertools.count(1) if f"HOOK_URL_{n}" not in saved | dict(os.environ))
        set_env_value(name, url)
    return f"${{{name}}}"


def forget_unused(urls: Iterable[str]) -> None:
    """Clear the addresses keep() saved that no hook uses any more. Not right when a hook is deleted: Undo needs it."""
    from alice.config import read_env, set_env_value

    used = {n for url in urls for n in _NAME.findall(url)}
    for name in [k for k in read_env() if re.fullmatch(r"HOOK_URL_\d+", k) and k not in used]:
        set_env_value(name, "")


def label(url: str) -> str:
    """The address as it may be shown: a webhook's path is its key, so only the host, and the name it is kept under."""
    names = " ".join(m[0] for m in _NAME.finditer(url))
    try:
        u = urlsplit(_filled(url))
        return f"POST {u.scheme}://{u.hostname}/…" + (f" ({names})" if names else "")
    except ValueError:
        return f"POST {names}" if names else "POST (the address is not valid)"


def _clean(value: Any, secrets: list[str], depth: int = 0) -> Any:
    from alice.providers.openai_compat import redact

    if isinstance(value, str):
        text = redact(value, *secrets)
        return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 4:
        return "…"
    if isinstance(value, dict):
        return {str(_clean(str(k), secrets))[:100]: _clean(v, secrets, depth + 1) for k, v in list(value.items())[:MAX_ITEMS]}
    if isinstance(value, (list, tuple)):
        return [_clean(v, secrets, depth + 1) for v in value[:MAX_ITEMS]]
    return _clean(str(value), secrets)


def chosen(data: dict[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    """What is sent: the event's name and the chosen fields that this event has."""
    from alice.config import read_env

    secrets = sorted((v for v in read_env().values() if len(v) >= 8), key=len, reverse=True)
    out: dict[str, Any] = {"event": data.get("event", "")}
    for f in fields:
        value: Any = data
        for part in f.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if value is not None:
            out[f] = _clean(value, secrets)
    return out


def _body(sent: dict[str, Any], form: str) -> tuple[bytes, str]:
    if form == "json":
        return json.dumps(sent, ensure_ascii=False).encode("utf-8", "replace"), "application/json"
    lines = [f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in sent.items()]
    text = "\n".join(lines)
    if form == "text":
        return text[:4000].encode("utf-8", "replace"), "text/plain; charset=utf-8"
    # A result with @everyone in it must not call everybody.
    body = {"content": text[:1900], "allowed_mentions": {"parse": []}}
    return json.dumps(body, ensure_ascii=False).encode("utf-8", "replace"), "application/json"


def send(url: str, fields: Iterable[str], form: str, data: dict[str, Any], timeout: float) -> str:
    """Send one event. "": it arrived; else why not, without the address."""
    try:
        fields = tuple(fields)
        check(url, fields, form)  # a hook written by hand hasn't been checked
        address = _filled(url)
    except ValueError as e:
        return str(e)
    body, kind = _body(chosen(data, fields), form)
    request = urllib.request.Request(address, data=body, method="POST",
                                     headers={"Content-Type": kind, "User-Agent": "ALICE-hook"})
    try:
        with (_opener if address.startswith("https:") else _direct).open(request, timeout=timeout) as answer:
            code = answer.status
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
    except urllib.error.URLError as e:
        return f"no answer ({type(e.reason).__name__})"
    except (OSError, ValueError, http.client.HTTPException) as e:
        return f"no answer ({type(e).__name__})"
    if 200 <= code < 300:
        return ""
    return f"answered with {code}" + (", a redirect, which is not followed" if 300 <= code < 400 else "")
