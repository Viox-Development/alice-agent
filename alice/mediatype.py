"""The real type of a picture, read from its first bytes.

Pictures reached the model labelled by where they came from, not by what they are: every picture sent in the chat
(phone camera JPEGs included) was built as `data:image/png;base64,...`. Claude checks the bytes and refused the whole
request ("The image was specified using the image/png media type, but the image appears to be a image/jpeg image"),
and the router then took the model for one without vision and dropped every later picture of the session (#966).
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

# Enough base64 for the longest signature below (WebP needs 12 bytes): 16 characters decode to 12 bytes.
_HEAD_CHARS = 24


def sniff(data: bytes) -> str:
    """The picture's media type from its magic bytes; "" if it is not one of the types the model APIs take."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def sniff_b64(b64: str) -> str:
    """sniff() for base64 text, decoding only its start."""
    head = "".join((b64 or "")[:_HEAD_CHARS].split())
    head = head[: len(head) // 4 * 4]
    try:
        return sniff(base64.b64decode(head, validate=False)) if head else ""
    except (binascii.Error, ValueError):
        return ""


def data_url(b64: str, fallback: str = "image/png") -> str:
    """A data: URL for base64 picture bytes, with the type the bytes really have."""
    return f"data:{sniff_b64(b64) or fallback};base64,{b64}"


def fix_data_url(url: str) -> str:
    """A base64 data: URL whose label disagrees with its bytes, relabelled; any other URL unchanged."""
    if not isinstance(url, str) or not url.startswith("data:"):
        return url
    head, sep, data = url.partition(",")
    if not sep or ";base64" not in head:
        return url
    real = sniff_b64(data)
    label = head[5:].split(";")[0]
    if not real or real == label:
        return url
    return f"data:{real}{head[5 + len(label):]},{data}"


def fix_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Messages with every picture labelled by its bytes (image_url parts and MCP image parts). Unchanged messages
    are the same objects; a message with a fixed picture is a copy, so the caller's history is not touched."""
    out: list[dict[str, Any]] = []
    for m in messages:
        c = m.get("content") if isinstance(m, dict) else None
        if not isinstance(c, list):
            out.append(m)
            continue
        parts: list[Any] = []
        changed = False
        for p in c:
            if isinstance(p, dict) and p.get("type") == "image_url":
                iu = p.get("image_url")
                url = iu.get("url") if isinstance(iu, dict) else iu
                fixed = fix_data_url(url) if isinstance(url, str) else url
                if fixed != url:
                    p = {**p, "image_url": {**iu, "url": fixed} if isinstance(iu, dict) else fixed}
                    changed = True
            elif isinstance(p, dict) and p.get("type") == "image" and isinstance(p.get("data"), str):
                real = sniff_b64(p["data"])
                if real and real != p.get("mimeType"):
                    p = {**p, "mimeType": real}
                    changed = True
            parts.append(p)
        out.append({**m, "content": parts} if changed else m)
    return out


def is_type_mismatch(error: str) -> bool:
    """A provider error that says a picture's label does not match its bytes (not that the model can't see)."""
    # Only Claude's wording ("specified using the image/png media type, but the image appears to be a image/jpeg
    # image"): "MIME type does not match the allowed types" means the model refuses that kind of picture.
    low = (error or "").lower()
    return ("media type" in low or "media_type" in low) and "appears to be a" in low
