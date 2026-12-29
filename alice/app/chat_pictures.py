"""The pictures sent with a message, to show them again when a chat is opened (GET /api/picture).

A saved chat leaves pictures out, so what is left is: the message of a chat that is still in memory, and picture files
that came as attachments and are still in the attachments folder. The page names a chat, a message and a number; which
file that is comes from the chat itself, never from the request.
"""

from __future__ import annotations

import base64
import binascii
from pathlib import Path
from typing import Any

from alice.app import attachments

MAX_BYTES = 8_000_000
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


def _kept(path: Any) -> Path | None:
    """The file again, only when it is one of the kept attachments (attachments/<id>/<name>)."""
    p = Path(str(path))
    if p.suffix.lower() not in SUFFIXES or p.parent.parent != attachments.folder():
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
