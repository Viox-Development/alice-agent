"""The pictures sent with a message, to show them again when a chat is opened (GET /api/picture).

A saved chat leaves pictures out, so what is left is: the message of a chat that is still in memory, the pictures that
were pasted or photographed (kept beside the chat, at most CHAT_MOST of them), and picture files that came as attachments
and are still in the attachments folder. The page names a chat, a message and a number; which
file that is comes from the chat itself, never from the request.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from pathlib import Path
from typing import Any

from alice import hosts
from alice import session as sess
from alice.app import attachments

MAX_BYTES = 8_000_000
CHAT_MOST = 40_000_000  # bytes of pasted pictures one chat keeps; the oldest go first
SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _type(data: bytes) -> str:
    """The picture's type by its first bytes; "" for anything a page shouldn't draw (SVG, say)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def keep(sid: str, urls: list[str]) -> list[str]:
    """Write a message's pasted pictures into the chat's own folder; the files' paths. One that can't be kept is left out:
    the message goes all the same. On a server nothing is kept: many people share its disk."""
    kept: list[str] = []
    if hosts.place() == hosts.WEB or hosts.is_cloud(hosts.this_host()):
        return kept
    home = sess.pictures_path(sid)
    for url in urls:
        try:
            data = base64.b64decode(url.rpartition(",")[2], validate=True)
            kind = _type(data)
            if not kind or len(data) > MAX_BYTES:
                continue
            home.mkdir(parents=True, exist_ok=True)
            path = home / f"{hashlib.sha256(data).hexdigest()[:24]}.{kind.partition('/')[2]}"
            path.write_bytes(data)
            kept.append(str(path))
        except (OSError, binascii.Error, ValueError):
            continue
    if kept:
        _trim(home)
    return kept


def _trim(home: Path) -> None:
    try:
        files = sorted(((f.stat().st_mtime, f.stat().st_size, f) for f in home.iterdir()), reverse=True)
        total = 0
        for _at, size, f in files:
            total += size
            if total > CHAT_MOST:
                f.unlink(missing_ok=True)
    except OSError:
        pass  # tried again with the next picture


def _kept(path: Any) -> Path | None:
    """The file again, only when it is a chat's kept picture or one of the kept attachments (attachments/<id>/<name>)."""
    p = Path(str(path))
    if p.suffix.lower() not in SUFFIXES:
        return None
    if p.parent.suffix == ".pictures" and p.parent.parent == sess.sessions_dir():
        return p if p.is_file() else None
    if p.parent.parent != attachments.folder():
        return None
    home = attachments.find(p.parent.name)
    return home if home is not None and home.name == p.name else None


def sources(message: dict[str, Any]) -> list[str | Path]:
    """What can still be shown of the user's message: data addresses while the chat is in memory, else kept files."""
    if message.get("role") != "user" or not message.get("_user_images"):
        return []  # a screenshot of a tool is not a picture the user sent
    content = message.get("content")
    if isinstance(content, list):
        urls = [str((p.get("image_url") or {}).get("url", "")) for p in content if p.get("type") == "image_url"]
        if urls:
            return [u for u in urls if u.startswith("data:")]
    return [f for f in map(_kept, message.get("_pictures") or []) if f is not None]


def data_url(message: dict[str, Any], n: int) -> str:
    """Picture n of the message as a data address, or ""."""
    found = sources(message)
    if not 0 <= n < len(found):
        return ""
    source = found[n]
    try:
        if isinstance(source, Path):
            if source.stat().st_size > MAX_BYTES:
                return ""
            data = source.read_bytes()
        else:
            data = base64.b64decode(source.partition(",")[2], validate=True)
    except (OSError, binascii.Error, ValueError):
        return ""
    kind = _type(data)
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}" if kind and len(data) <= MAX_BYTES else ""
