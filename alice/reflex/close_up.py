"""A close-up of one part of the screen, for a small or unclear target (#1605).

The picture a model gets of a whole screen is made smaller, so two small icons side by side blur into one. A close-up is
taken again from the screen, at its own pixels, and made larger. Its points are 0-1000 like those of the whole picture;
`Region.point` is the one place that turns them back into pixels, whichever monitor the part is on (a monitor left of
the main one has negative pixels) and however the picture was scaled.

It is a look and nothing else: whoever clicks from it checks with `same_spot` that the screen is still the same there.
Every capture goes through alice.tools.imaging.screen_capture, so apps in [safety] never_capture_apps are black here too.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

SIZE, SIZE_MIN, SIZE_MAX = 250.0, 80.0, 500.0  # thousandths of the picture's width and height
WIDE = 1400  # px the close-up is made wide...
ENLARGE = 3.0  # ...but no more than this many times: beyond it there is only blur
SPOT = 24  # px each way round the target that must not have changed
CHANGED = 12.0  # 0-255: a mean difference above this is another thing in that place


@dataclass(frozen=True)
class Region:
    """A part of the screen in physical pixels."""

    left: int
    top: int
    width: int
    height: int

    def point(self, y: float, x: float) -> tuple[int, int]:
        """A point of its picture (0-1000, y first) -> the pixel (x, y) on the screen. A model that answers in pixels
        never gets outside the region."""
        y, x = (min(1000.0, max(0.0, float(v))) for v in (y, x))
        return round(self.left + x / 1000 * self.width), round(self.top + y / 1000 * self.height)

    def part(self, y: float, x: float, size: float = SIZE) -> "Region":
        """The part round a point, `size` thousandths wide and high, moved inside where it would stick out."""
        size = min(SIZE_MAX, max(SIZE_MIN, float(size)))
        w, h = max(1, round(self.width * size / 1000)), max(1, round(self.height * size / 1000))
        cx, cy = self.point(y, x)
        left = min(max(self.left, cx - w // 2), self.left + self.width - w)
        top = min(max(self.top, cy - h // 2), self.top + self.height - h)
        return Region(left, top, w, h)

    def within(self, top: float, left: float, bottom: float, right: float) -> "Region":
        """The part inside a box (0-1000, top first, as vision models give boxes); a tiny one is widened."""
        cy, cx = (top + bottom) / 2, (left + right) / 2
        if not (0 <= cy <= 1000 and 0 <= cx <= 1000) or bottom <= top or right <= left:
            raise ValueError("box is [top, left, bottom, right], each 0-1000 of the picture")
        (x0, y0), (x1, y1) = self.point(top, left), self.point(bottom, right)
        least = self.part(cy, cx, SIZE_MIN)
        x0, y0 = min(x0, least.left), min(y0, least.top)
        x1, y1 = max(x1, least.left + least.width), max(y1, least.top + least.height)
        return Region(x0, y0, x1 - x0, y1 - y0)

    def holds(self, x: float, y: float) -> bool:
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height


FOR = 90.0  # s a close-up can be pointed into
AROUND = (420, 236)  # px at 1080p: what stands next to a thing must be in its close-up, or it can't be recognised


def keep(ctx: Any, region: Region) -> None:
    """The model has been shown this part: its next point may be one of this picture."""
    ctx.state["close_up"] = (region, time.monotonic())


def last(ctx: Any) -> Region:
    from alice.tools.base import ToolError

    part, at = ctx.state.get("close_up") or (None, 0.0)
    if part is None or time.monotonic() - at > FOR:
        raise ToolError("you have no close-up to point into: give the place in the newest whole picture of the screen, or call look first")
    return part


def around(screen: Region, x: int, y: int, times: float = 1.0) -> Region:
    """The part round a pixel in which a thing can be told from what stands next to it. `times`: so much wider and higher."""
    k = max(1.0, screen.height / 1080) * times
    w, h = min(screen.width, round(AROUND[0] * k)), min(screen.height, round(AROUND[1] * k))
    return Region(min(max(screen.left, x - w // 2), screen.left + screen.width - w),
                  min(max(screen.top, y - h // 2), screen.top + screen.height - h), w, h)


def show_point(ctx: Any, screen: Region, x: int, y: int) -> bool:
    """Leave a live model a close-up of the place it points at, with the point in it. False: it isn't one, or no picture."""
    from PIL import ImageDraw

    shots = ctx.state.get("close_looks")
    if not isinstance(shots, list):
        return False
    part = around(screen, x, y)
    w, h = part.width, part.height
    try:
        img = enlarged(capture(part))
    except Exception:  # noqa: BLE001 - no picture of this screen
        return False
    px, py = (x - part.left) * img.width / w, (y - part.top) * img.height / h
    draw = ImageDraw.Draw(img)
    for ink, r, wide in (((255, 255, 255), 17, 7), ((255, 0, 170), 15, 3)):
        draw.ellipse((px - r, py - r, px + r, py + r), outline=ink, width=wide)
    shots.append(jpeg(img))
    keep(ctx, part)
    return True


def capture(region: Region) -> Any:
    """The region as it is on the screen now, at its own pixels."""
    from PIL import Image

    from alice.tools.imaging import screen_capture

    with screen_capture() as sct:
        raw = sct.grab({"left": region.left, "top": region.top, "width": region.width, "height": region.height})
    return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def jpeg(img: Any) -> str:
    """The close-up as a model gets it: made larger, base64."""
    import base64
    import io

    buf = io.BytesIO()
    enlarged(img).save(buf, "JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def enlarged(img: Any) -> Any:
    from PIL import Image

    k = min(ENLARGE, WIDE / img.width)
    return img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS) if k > 1 else img


def same_spot(before: Any, now: Any, region: Region, x: int, y: int) -> bool:
    """Is the screen at (x, y) still what the close-up `before` showed? A caret blinking elsewhere in it doesn't matter."""
    from PIL import ImageChops, ImageStat

    if before.size != now.size:
        return False
    # The capture can have other pixels than the region (macOS: points and pixels).
    kx, ky = before.width / region.width, before.height / region.height
    cx, cy = (x - region.left) * kx, (y - region.top) * ky
    box = (max(0, round(cx - SPOT * kx)), max(0, round(cy - SPOT * ky)),
           min(before.width, round(cx + SPOT * kx)), min(before.height, round(cy + SPOT * ky)))
    if box[2] <= box[0] or box[3] <= box[1]:
        return False
    diff = ImageChops.difference(before.crop(box).convert("L"), now.crop(box).convert("L"))
    return ImageStat.Stat(diff).mean[0] <= CHANGED
