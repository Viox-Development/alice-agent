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


# Size limits the model APIs put on a picture. Claude: 8000 px per side, 2000 px per side when a request carries more
# than 20 pictures, 5 MB per picture. One 430x9000 full-page screenshot over the first limit made Claude refuse the
# request; the router took that for "this model can't see" and dropped every picture of the session for the rest of the
# day (#1211). Pictures are now fitted before they are sent.
MAX_SIDE = 7900
MAX_SIDE_MANY = 1990
MANY_IMAGES = 20
MAX_BYTES = 4_800_000


def _image_parts(messages: list[dict[str, Any]]) -> int:
    n = 0
    for m in messages:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, list):
            n += sum(1 for p in c if isinstance(p, dict) and p.get("type") in ("image_url", "image"))
    return n


def fit_b64(b64: str, max_side: int = MAX_SIDE, max_bytes: int = MAX_BYTES) -> tuple[str, str] | None:
    """(media type, base64) of the picture scaled down to fit max_side and max_bytes; None when it already fits or
    can't be read (then it is sent as it is)."""
    try:
        raw = base64.b64decode("".join((b64 or "").split()), validate=False)
    except (binascii.Error, ValueError):
        return None
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
            if max(w, h) <= max_side and len(raw) <= max_bytes:
                return None
            scale = min(1.0, max_side / max(w, h))
            img = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
            if scale < 1.0:
                img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            mime = "image/png"
            if buf.tell() > max_bytes:  # a photo: JPEG is far smaller and the model reads it as well
                buf = io.BytesIO()
                img.convert("RGB").save(buf, "JPEG", quality=85)
                mime = "image/jpeg"
            q = 85
            while buf.tell() > max_bytes and q > 40:
                q -= 15
                buf = io.BytesIO()
                img.convert("RGB").save(buf, "JPEG", quality=q)
                mime = "image/jpeg"
            return mime, base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001 - not a picture PIL knows (or PIL missing): send it unchanged
        return None


def fit_messages(messages: list[dict[str, Any]], max_side: int | None = None) -> list[dict[str, Any]]:
    """Messages with every data: picture scaled down to the API limits (smaller sides when the request carries many
    pictures). Unchanged messages are the same objects; the caller's history is not touched."""
    if max_side is None:
        max_side = MAX_SIDE_MANY if _image_parts(messages) > MANY_IMAGES else MAX_SIDE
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
                if isinstance(url, str) and url.startswith("data:") and ";base64," in url:
                    fitted = fit_b64(url.partition(",")[2], max_side)
                    if fitted:
                        new = f"data:{fitted[0]};base64,{fitted[1]}"
                        p = {**p, "image_url": {**iu, "url": new} if isinstance(iu, dict) else new}
                        changed = True
            elif isinstance(p, dict) and p.get("type") == "image" and isinstance(p.get("data"), str):
                fitted = fit_b64(p["data"], max_side)  # MCP image parts in tool results
                if fitted:
                    p = {**p, "mimeType": fitted[0], "data": fitted[1]}
                    changed = True
            parts.append(p)
        out.append({**m, "content": parts} if changed else m)
    return out


def is_size_error(error: str) -> bool:
    """A provider error that says a picture is too big (pixels or bytes): the model can see, the picture must shrink."""
    low = (error or "").lower()
    return ("image" in low and any(w in low for w in (
        "exceed", "too large", "too big", "max allowed size", "dimensions", "image_dimensions_too_large", "5 mb")))


def is_type_mismatch(error: str) -> bool:
    """A provider error that says a picture's label does not match its bytes (not that the model can't see)."""
    # Only Claude's wording ("specified using the image/png media type, but the image appears to be a image/jpeg
    # image"): "MIME type does not match the allowed types" means the model refuses that kind of picture.
    low = (error or "").lower()
    return ("media type" in low or "media_type" in low) and "appears to be a" in low
