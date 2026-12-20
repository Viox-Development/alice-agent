from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image


def screen_capture():
    """Open an mss screen capture object. mss 10 added ``mss.MSS`` and deprecated ``mss.mss()``; older releases only
    have the latter. The caller owns the object (use it as a context manager, or keep it open and reuse it).

    Every grab() goes through the per-app privacy guard (#1380): windows of apps in [safety] never_capture_apps /
    private_target_only are painted black before the caller sees the pixels. This is the one place every screen
    capture passes, so no caller can forget it."""
    import mss

    from alice.safety.privacy import GuardedCapture

    return GuardedCapture(mss.MSS() if hasattr(mss, "MSS") else mss.mss())


def image_to_png_b64(img: Image.Image, max_width: int) -> tuple[str, float]:
    """Resize image to max_width, return base64 PNG and scale ratio (original/resized)."""
    scale = 1.0
    if img.width > max_width:
        scale = img.width / max_width
        # A thin strip (10000x3 at 1000 wide) would round to 0 rows, which PIL refuses.
        img = img.resize((max_width, max(1, round(img.height / scale))), Image.BILINEAR)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=4)
    return base64.b64encode(buf.getvalue()).decode("ascii"), scale


def file_to_png_b64(path: Path, max_width: int) -> str:
    with Image.open(path) as img:
        return image_to_png_b64(img, max_width)[0]
