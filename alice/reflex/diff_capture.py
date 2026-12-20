"""Event-driven screen diffing and incremental dirty-region perception (issue #1358).

Re-reading a whole window every step (full UIA tree walk + full-frame OCR) costs the same whether one text field
changed or nothing did. This module makes perception incremental:

- `TileCache` keeps a reduced grayscale copy of the last frame and splits the screen into a tile grid. Comparing a
  new frame with it gives the dirty tiles, merged into dirty regions (fractions of the frame). The comparison runs on a
  quarter-size image, so it costs a few milliseconds even at 1440p, while a single changed digit still shows.
- `compute_dirty_regions(prev, cur)` is the same comparison on two images (None when they cannot be compared).
- `settle(grab, ...)` waits for the screen to settle after an action and returns as soon as it has: it first waits
  (briefly) for the change to start, then until the dirty region stays empty for one poll. A screen that never
  changes ends after the short reaction window instead of the full fixed wait; small motion (a blinking caret, a
  clock) below `STABLE_SHARE` does not count as unsettled.

`DesktopObserver` uses the cache to skip OCR on an unchanged frame and to re-read only the dirty regions otherwise,
merging the unchanged lines from the cached observation (with a full re-read as a heartbeat every
`HEARTBEAT_SECONDS`, or when most of the screen changed). Where the OS can push change events (UIA focus/structure
changed), `settle` takes an `event` callable that wakes it immediately instead of waiting for the next poll.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

Rect = tuple[float, float, float, float]

GRID = (16, 9)  # tiles across and down (16:9 screens get square tiles)
SCALE = 4  # the comparison runs on a frame reduced this many times in each direction
# A reduced pixel whose gray value moved this much is changed. Lower than perceive.DIFF_PIXEL (30, full resolution):
# the box filter averages a thin glyph stroke with its background, so one changed digit moves a reduced pixel by ~15.
PIXEL = 8
TILE_SHARE = 0.001  # a tile is dirty when this share of its reduced pixels changed: in practice any one of them
FULL_SHARE = 0.5  # past this share of dirty area, a full re-read is cheaper than many crops
# At most this dirty share (about one tile) the screen counts as settled: a blinking caret or a ticking clock must
# not hold the wait open until max_wait.
STABLE_SHARE = 1.5 / (GRID[0] * GRID[1])
HEARTBEAT_SECONDS = 5.0  # a full re-read at least this often, whatever the diff says


def reduce(img: Any, scale: int = SCALE) -> Any:
    """Grayscale copy of the frame, `scale` times smaller (box filter: every source pixel counts)."""
    from PIL import Image

    w, h = img.size
    return img.convert("L").resize((max(1, w // scale), max(1, h // scale)), Image.BOX)


def _dirty_tiles(prev_small: Any, cur_small: Any, grid: tuple[int, int]) -> set[tuple[int, int]]:
    from PIL import Image, ImageChops

    diff = ImageChops.difference(prev_small, cur_small).point(lambda v: 255 if v > PIXEL else 0)
    gw, gh = grid
    cells = diff.resize((gw, gh), Image.BOX).load()
    return {(x, y) for y in range(gh) for x in range(gw) if cells[x, y] > 255 * TILE_SHARE}


def merge_tiles(tiles: set[tuple[int, int]], grid: tuple[int, int]) -> list[Rect]:
    """Neighbouring dirty tiles merged into boxes (fractions of the frame), top to bottom."""
    gw, gh = grid
    hot = set(tiles)
    out: list[Rect] = []
    while hot:
        stack, comp = [hot.pop()], []
        while stack:
            x, y = stack.pop()
            comp.append((x, y))
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n in hot:
                    hot.remove(n)
                    stack.append(n)
        xs, ys = [c[0] for c in comp], [c[1] for c in comp]
        out.append((min(xs) / gw, min(ys) / gh, (max(xs) + 1) / gw, (max(ys) + 1) / gh))
    return sorted(out, key=lambda r: (r[1], r[0]))


def area(regions: list[Rect] | None) -> float:
    """Share of the frame the regions cover (1.0 for None: everything is new)."""
    if regions is None:
        return 1.0
    return min(1.0, sum((r[2] - r[0]) * (r[3] - r[1]) for r in regions))


def compute_dirty_regions(prev: Any, cur: Any, grid: tuple[int, int] = GRID, scale: int = SCALE) -> list[Rect] | None:
    """Dirty regions between two full frames; [] when nothing changed, None when they cannot be compared."""
    if prev is None or cur is None or prev.size != cur.size:
        return None
    return merge_tiles(_dirty_tiles(reduce(prev, scale), reduce(cur, scale), grid), grid)


def _touches(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def reread_regions(img: Any, old: list[tuple[str, Rect]], regions: list[Rect],
                   ocr: Callable[[Any], list[tuple[str, Rect]]]) -> list[tuple[str, Rect]]:
    """The cached OCR lines that no dirty region touches, plus `ocr` (fractions of the crop) run on each dirty region
    grown to cover the old lines it touches, so a half-changed line is read whole. Results are mapped back to
    fractions of the whole frame."""
    keep, grown = list(old), []
    for reg in regions:
        hit = [ln for ln in keep if _touches(ln[1], reg)]
        keep = [ln for ln in keep if ln not in hit]
        grown.append((min([reg[0]] + [h[1][0] for h in hit]), min([reg[1]] + [h[1][1] for h in hit]),
                      max([reg[2]] + [h[1][2] for h in hit]), max([reg[3]] + [h[1][3] for h in hit])))
    w, h = img.size
    out = keep
    for l, t, r, b in grown:
        box = (int(l * w), int(t * h), min(w, max(int(r * w), int(l * w) + 40)), min(h, max(int(b * h), int(t * h) + 40)))
        crop = img.crop(box)
        cw, ch = crop.size
        for text, (cl, ct, cr, cb) in ocr(crop):
            out.append((text, ((box[0] + cl * cw) / w, (box[1] + ct * ch) / h, min(1.0, (box[0] + cr * cw) / w),
                               min(1.0, (box[1] + cb * ch) / h))))
    return out


@dataclass
class Diff:
    regions: list[Rect] | None  # None: no comparable previous frame (first frame, resize): all of it is new
    ms: float  # time spent reducing and comparing

    @property
    def unchanged(self) -> bool:
        return self.regions is not None and not self.regions

    @property
    def share(self) -> float:
        return area(self.regions)


@dataclass
class TileCache:
    """The last frame (reduced) and what was read from it, so the next observation re-reads only what changed."""

    grid: tuple[int, int] = GRID
    scale: int = SCALE
    small: Any = None
    size: tuple[int, int] | None = None
    lines: list[tuple[str, Rect]] = field(default_factory=list)  # OCR lines of the cached frame
    full_at: float = 0.0  # monotonic time of the last full read
    stats: dict[str, int] = field(default_factory=lambda: {"frames": 0, "skipped": 0, "partial": 0, "full": 0})

    def update(self, img: Any) -> Diff:
        """Compare `img` with the cached frame and keep it as the new reference."""
        t0 = time.perf_counter()
        small = reduce(img, self.scale)
        regions: list[Rect] | None = None
        if self.small is not None and self.size == img.size:
            regions = merge_tiles(_dirty_tiles(self.small, small, self.grid), self.grid)
        self.small, self.size = small, img.size
        self.stats["frames"] += 1
        return Diff(regions, (time.perf_counter() - t0) * 1000)

    def needs_full(self, diff: Diff, now: float | None = None) -> bool:
        """A full re-read: no reference frame, most of it changed, or the heartbeat is due."""
        now = time.monotonic() if now is None else now
        return diff.regions is None or diff.share > FULL_SHARE or now - self.full_at >= HEARTBEAT_SECONDS

    def read(self, img: Any, ocr_full: Callable[[Any], list[tuple[str, Rect]]],
             ocr_regions: Callable[[Any, list[tuple[str, Rect]], list[Rect]], list[tuple[str, Rect]]],
             now: float | None = None) -> tuple[list[tuple[str, Rect]], Diff]:
        """Compare `img` with the cached frame, then `read_lines`."""
        diff = self.update(img)
        return self.read_lines(img, diff, ocr_full, ocr_regions, now), diff

    def read_lines(self, img: Any, diff: Diff, ocr_full: Callable[[Any], list[tuple[str, Rect]]],
                   ocr_regions: Callable[[Any, list[tuple[str, Rect]], list[Rect]], list[tuple[str, Rect]]],
                   now: float | None = None) -> list[tuple[str, Rect]]:
        """OCR lines of `img` (already compared: `diff`): the cached lines when nothing changed, a re-read of the
        dirty regions merged with the unchanged cached lines, or a full read (first frame, big change, heartbeat)."""
        now = time.monotonic() if now is None else now
        if self.needs_full(diff, now):
            self.lines = ocr_full(img)
            self.full_at = now
            self.stats["full"] += 1
        elif diff.unchanged:
            self.stats["skipped"] += 1
        else:
            self.lines = ocr_regions(img, self.lines, diff.regions or [])
            self.stats["partial"] += 1
        return list(self.lines)

    def reset(self) -> None:
        self.small, self.size, self.lines, self.full_at = None, None, [], 0.0


def settle(grab: Callable[[], Any], max_wait: float = 0.8, every: float = 0.03, react: float = 0.15, *,
           event: Callable[[float], bool] | None = None, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], Any] = time.sleep, aborted: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Wait until the screen settles after an action. Returns {"elapsed": s, "changed": bool, "frames": n}.

    Phase 1 (up to `react` seconds): wait for the change to start; a screen that never changes ends here, instead of
    sleeping the whole `max_wait`. Phase 2: as soon as one poll shows no dirty region (below `STABLE_SHARE`), it has
    settled. `event(timeout)` (optional, e.g. a UIA focus/structure-changed listener) is waited on instead of a plain
    sleep, so an OS notification wakes the check at once. `aborted()` (the kill switch) ends the wait immediately."""
    t0 = clock()
    cache = TileCache()
    first = grab()
    if first is None:
        return {"elapsed": 0.0, "changed": False, "frames": 0}
    cache.update(first)
    frames, changed = 1, False
    while clock() - t0 < max_wait:
        if aborted is not None and aborted():
            break
        if event is not None:
            event(every)
        else:
            sleep(every)
        img = grab()
        if img is None:
            break
        frames += 1
        d = cache.update(img)
        moving = d.regions is None or d.share > STABLE_SHARE
        if moving:
            changed = True
            continue
        if changed or clock() - t0 >= react:
            break  # settled after the change, or nothing happened within the reaction window
    return {"elapsed": clock() - t0, "changed": changed, "frames": frames}
