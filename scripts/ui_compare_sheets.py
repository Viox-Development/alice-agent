"""Puts the pictures of scripts/ui_compare.mjs side by side: the desktop app on the left, its web version on the right.

    python scripts/ui_compare_sheets.py out/

reads out/pages.json and out/raw/, and writes out/send/:

    pair-<page>-<theme>.jpg   one page, whole: when it was shot screen by screen, the screens stand under each other
    sheet-<device>-<theme>-<n>.jpg   4 pages of the desktop or 6 of the phone, 1600 pixels wide, with the pages' names
    table.txt                 one line per page: how many pixels differ, where, and what is missing
    report.txt                the run's own report (what is missing, console errors, failed requests)

The pictures go into the job's log (scripts/ui_shots_log.py), the only way back from there, so all of them together stay
under a budget (SHOTS_BUDGET_MB, before base64): the best JPEG quality that fits is taken for all.

A pixel differs when one of its colours is more than 24 of 255 away: the edges of letters drawn a hair apart stay under
it. The share is of the whole page; the places are the blocks of 80 pixels (of a 1x screen) that differ most."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FONT = ROOT / "alice" / "app" / "static" / "Geist.woff2"
LEFT, RIGHT = "Masaüstü uygulaması", "Tarayıcı"
BACK, INK, PALE = (255, 255, 255), (40, 40, 40), (238, 238, 238)
OFF = 24  # how far a colour may be off before the pixel counts as different
GAP = 16
QUALITIES = (84, 78, 72, 66, 60, 52, 44)
# the width of one half: in a page's own picture, and in a sheet; how many pages a sheet holds, in how many columns
SIZES = {"desktop": {"half": 1080, "sheet_half": 776, "each": 4, "columns": 1}, "phone": {"half": 520, "sheet_half": 380, "each": 6, "columns": 2}}
SHEET = 1600


def font(size: int) -> Any:
    try:
        return ImageFont.truetype(str(FONT), size)
    except OSError:  # a Pillow without WOFF2: its own font, which has the Turkish letters too
        return ImageFont.load_default(size)


def difference(a: Image.Image, b: Image.Image, scale: int = 1) -> dict[str, Any]:
    """How much two pictures differ: {"share": percent of the pixels, "where": [(x, y, percent of that block)]}, in the
    pixels of a 1x screen. Where only one of them has a pixel (another height), it counts as different."""
    w, h = max(a.width, b.width), max(a.height, b.height)
    both = []
    for im in (a, b):
        page = Image.new("RGB", (w, h), (255, 0, 255))
        page.paste(im.convert("RGB"), (0, 0))
        both.append(page)
    red, green, blue = ImageChops.difference(*both).split()
    off = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v > OFF else 0)
    for im in (a, b):  # what lies outside one of them
        if im.width < w:
            off.paste(255, (im.width, 0, w, h))
        if im.height < h:
            off.paste(255, (0, im.height, w, h))
    share = 100 * off.histogram()[255] / (w * h)
    block = 80 * scale
    grid = off.resize((max(1, -(-w // block)), max(1, -(-h // block))), Image.Resampling.BOX)
    cells = sorted(((v, i) for i, v in enumerate(grid.tobytes()) if v), key=lambda c: (-c[0], c[1]))[:3]
    wide, high = w / grid.width / scale, h / grid.height / scale
    return {"share": share, "where": [(round(i % grid.width * wide), round(i // grid.width * high), round(100 * v / 255)) for v, i in cells]}


def stack(files: list[Path]) -> Image.Image:
    """The screens of one page under each other, a thin line between them."""
    shots = [Image.open(f).convert("RGB") for f in files]
    out = Image.new("RGB", (max(s.width for s in shots), sum(s.height for s in shots) + 4 * (len(shots) - 1)), (150, 150, 150))
    y = 0
    for s in shots:
        out.paste(s, (0, y))
        y += s.height + 4
    return out


def fit(im: Image.Image, width: int) -> Image.Image:
    if im.width == width:
        return im
    return im.resize((width, max(1, round(im.height * width / im.width))), Image.Resampling.LANCZOS)


def missing(width: int, height: int, why: str) -> Image.Image:
    """In place of a picture that could not be taken: plain words."""
    im = Image.new("RGB", (width, height), PALE)
    draw, face = ImageDraw.Draw(im), font(max(18, 12 + width // 60) if width > 1000 else width // 26)
    lines, line = [], ""
    for word in ("Bu sayfa açılamadı: " + why).split():
        if line and draw.textlength(f"{line} {word}", font=face) > width - 48:
            lines.append(line)
            line = ""
        line = f"{line} {word}".strip()
    draw.multiline_text((24, 24), "\n".join([*lines, line]), font=face, fill=INK, spacing=8)
    return im


def pair(left: Image.Image, right: Image.Image, half: int, name: str = "") -> Image.Image:
    """Two pictures beside each other, a label over each. name: the page's, over both (sheets only)."""
    left, right = fit(left, half), fit(right, half)
    face, top = font(17), 26 if name else 0
    bar = top + 30
    out = Image.new("RGB", (2 * half + GAP, bar + max(left.height, right.height)), BACK)
    draw = ImageDraw.Draw(out)
    if name:
        draw.text((2, 4), name, font=face, fill=INK)
    draw.text((2, top + 5), LEFT, font=face, fill=INK)
    draw.text((half + GAP + 2, top + 5), RIGHT, font=face, fill=INK)
    out.paste(left, (0, bar))
    out.paste(right, (half + GAP, bar))
    return out


def sheet(pairs: list[Image.Image], columns: int) -> Image.Image:
    rows = [pairs[i:i + columns] for i in range(0, len(pairs), columns)]
    out = Image.new("RGB", (SHEET, sum(max(p.height for p in row) for row in rows) + GAP * (len(rows) + 1)), BACK)
    y = GAP
    for row in rows:
        for i, p in enumerate(row):
            out.paste(p, (GAP + i * (SHEET - GAP) // columns, y))
        y += max(p.height for p in row) + GAP
    return out


def halves(row: dict[str, Any], raw: Path, screens: int | None = None) -> tuple[Image.Image, Image.Image]:
    """The two sides of a page (their first `screens` screens), the missing one in words and as large as the other."""
    got = {}
    for side in ("app", "web"):
        files = [raw / f for f in (row.get(side) or {}).get("files", [])][:screens]
        got[side] = stack(files) if files else None
    w, h = next((im.size for im in got.values() if im), (1440, 900) if row["device"] == "desktop" else (780, 1688))
    return tuple(got[s] or missing(w, min(h, w * 2), (row.get(s) or {}).get("missing") or "?") for s in ("app", "web"))  # type: ignore[return-value]


def line(row: dict[str, Any], diff: dict[str, Any] | None) -> str:
    head = f"{row['id']:<26} {row['theme']:<5} "
    if diff is None:
        return head + "  MISSING  " + "; ".join(f"{s}: {row[s]['missing']}" for s in ("app", "web") if (row.get(s) or {}).get("missing"))
    parts = [len(row[s]["files"]) for s in ("app", "web")]
    where = ", ".join(f"{x},{y} ({p}%)" for x, y, p in diff["where"])
    more = [f"at {where}"] if where else []
    if parts[0] != parts[1]:
        more.append(f"the app has {parts[0]} screens, the web version {parts[1]}")
    if not all(row[s].get("still", True) for s in ("app", "web")):
        more.append("never stood still")
    return head + f"{diff['share']:8.3f} %  " + "; ".join(more)


def save(pictures: dict[str, Path], out: Path, budget: int) -> int:
    """All pictures as JPEG in the best quality that keeps them within the budget (bytes). Returns the quality."""
    for quality in QUALITIES:
        data = {}
        for name, f in pictures.items():
            buf = io.BytesIO()
            Image.open(f).save(buf, "JPEG", quality=quality, optimize=True, subsampling=0 if quality >= 72 else 2)
            data[name] = buf.getvalue()
        if sum(map(len, data.values())) <= budget or quality == QUALITIES[-1]:
            for name, body in data.items():
                (out / name).write_bytes(body)
            return quality
    return 0


def main() -> None:
    top = Path(sys.argv[1] if len(sys.argv) > 1 else "ui-compare")
    raw, out, work = top / "raw", top / "send", top / "work"
    for folder in (out, work):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    rows = json.loads((top / "pages.json").read_text(encoding="utf-8"))
    pictures: dict[str, Path] = {}
    groups: dict[tuple[str, str], list[Image.Image]] = {}
    table: list[tuple[float, str]] = []

    def keep(name: str, im: Image.Image) -> None:
        im.save(work / f"{name}.png", compress_level=1)
        pictures[f"{name}.jpg"] = work / f"{name}.png"

    for row in rows:
        size = SIZES[row["device"]]
        gone = any((row.get(s) or {}).get("missing") or not row.get(s) for s in ("app", "web"))
        left, right = halves(row, raw)
        diff = None if gone else difference(left, right, 2 if row["device"] == "phone" else 1)
        table.append((101.0 if diff is None else diff["share"], line(row, diff)))
        keep(f"pair-{row['id']}-{row['theme']}", pair(left, right, size["half"]))
        first = halves(row, raw, 1)
        groups.setdefault((row["device"], row["theme"]), []).append(pair(*first, size["sheet_half"], row["title"]))
    for (device, theme), pairs in groups.items():
        size = SIZES[device]
        for n, i in enumerate(range(0, len(pairs), size["each"]), 1):
            keep(f"sheet-{device}-{theme}-{n:02d}", sheet(pairs[i:i + size["each"]], size["columns"]))
    budget = int(float(os.environ.get("SHOTS_BUDGET_MB") or 12) * 1_000_000)
    quality = save(pictures, out, budget)
    total = sum(f.stat().st_size for f in out.iterdir())
    shutil.rmtree(work)
    text = ["page                       theme  differs  (most different first)", *[t for _, t in sorted(table, key=lambda r: -r[0])]]
    (out / "table.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    if (top / "report.txt").is_file():
        shutil.copy(top / "report.txt", out / "report.txt")
    print("\n".join(text))
    print(f"{len(pictures)} pictures, {total / 1e6:.1f} MB, JPEG quality {quality}")


if __name__ == "__main__":
    main()
