"""A small program with a window, only as a picture: what the live model sees and presses in the hard requests.

Nothing of it is on the user's screen and nothing is pressed on their computer: a step of the model changes this window, and the
answer carries the next picture of it.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from typing import Any, Callable

W, H = 1280, 720
FONTS = ("segoeui.ttf", "DejaVuSans.ttf", "Arial.ttf", "LiberationSans-Regular.ttf", "NotoSans-Regular.ttf")
_LOWER = str.maketrans("Iİ", "ıi")


def low(text: str) -> str:
    return " ".join(text.translate(_LOWER).lower().split())


@dataclass
class Thing:
    label: str
    x: int
    y: int
    w: int = 180
    h: int = 40
    kind: str = "button"  # button | field | check | text | row
    on: bool = False
    text: str = ""
    colour: str = ""
    key: str = ""  # its name in the check, when several look the same

    @property
    def id(self) -> str:
        return self.key or self.label


@dataclass
class World:
    title: str
    things: list[Thing]
    pressed: Callable[["World", Thing], None] | None = None  # what a press does beyond the usual
    keyed: Callable[["World", str], None] | None = None
    other: Callable[["World", str, dict[str, Any]], str | None] | None = None  # what a tool that is no hand comes to here (None: the usual)
    at: Thing | None = None  # has the keyboard
    log: list[str] = field(default_factory=list)  # what was done, in order: ids, "key:enter", "type:..."
    missed: int = 0

    def __getitem__(self, name: str) -> Thing:
        return next(t for t in self.things if t.id == name)

    def has(self, name: str) -> bool:
        return any(t.id == name for t in self.things)

    def drop(self, name: str) -> None:
        self.things = [t for t in self.things if t.id != name]

    # ------------------------------------------------------------------ seeing
    def jpeg(self, box: tuple[int, int, int, int] | None = None) -> str:
        from PIL import Image, ImageDraw, ImageFont

        def font(size: int) -> Any:
            for name in FONTS:
                try:
                    return ImageFont.truetype(name, size)
                except OSError:
                    continue
            return ImageFont.load_default(size)
        img = Image.new("RGB", (W, H), "#d8dee6")
        d = ImageDraw.Draw(img)
        plain, head = font(18), font(20)
        d.rectangle((40, 30, W - 40, H - 30), fill="white", outline="#8a94a0")
        d.rectangle((40, 30, W - 40, 72), fill="#2d3e50")
        d.text((56, 38), self.title, fill="white", font=head)
        for t in self.things:
            box_ = (t.x, t.y, t.x + t.w, t.y + t.h)
            if t.kind == "button":
                d.rounded_rectangle(box_, 6, fill="#bcd7f5" if t.on else "#eceff3", outline="#7d8894")
                if t.colour:
                    d.rectangle((t.x + 8, t.y + 10, t.x + 28, t.y + 30), fill=t.colour, outline="black")
                d.text((t.x + (38 if t.colour else 12), t.y + 9), t.label, fill="black", font=plain)
            elif t.kind == "check":
                d.rectangle((t.x, t.y + 10, t.x + 20, t.y + 30), fill="white", outline="black")
                if t.on:
                    d.line((t.x + 3, t.y + 20, t.x + 9, t.y + 27, t.x + 18, t.y + 12), fill="#0a7a2f", width=4)
                d.text((t.x + 32, t.y + 9), t.label, fill="black", font=plain)
            elif t.kind == "field":
                d.text((t.x, t.y - 24), t.label, fill="#444444", font=plain)
                d.rectangle(box_, fill="white", outline="#1a73e8" if t is self.at else "#7d8894", width=2)
                d.text((t.x + 8, t.y + 9), t.text, fill="black", font=plain)
            else:
                if t.kind == "row":
                    d.rectangle(box_, fill="#dcebfb" if t.on else "#fafbfc", outline="#c3cad2")
                d.text((t.x + 10, t.y + 9), t.label + (f"   {t.text}" if t.text else ""), fill=t.colour or "black", font=plain)
        if box is not None:
            img = img.crop(box).resize((1024, max(64, round(1024 * (box[3] - box[1]) / max(1, box[2] - box[0])))))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        return base64.b64encode(out.getvalue()).decode()

    # ------------------------------------------------------------------ doing
    def _point(self, at: Any) -> Thing | None:
        try:
            y, x = float(at[0]) * H / 1000, float(at[1]) * W / 1000
        except (TypeError, ValueError, IndexError):
            return None
        near = [t for t in self.things if t.kind != "text" and t.x - 6 <= x <= t.x + t.w + 6 and t.y - 6 <= y <= t.y + t.h + 6]
        return min(near, key=lambda t: t.w * t.h) if near else None

    def _named(self, goal: str) -> Thing | None:
        names = [low(n) for n in re.findall(r"[\"“]([^\"”]+)[\"”]", goal)] or [low(goal)]
        for n in names:
            hits = [t for t in self.things if t.kind != "text" and (low(t.label) == n or n in low(t.label))]
            if len(hits) == 1:
                return hits[0]
        return None

    def press(self, t: Thing | None) -> bool:
        if t is None:
            self.missed += 1
            return False
        self.log.append(t.id)
        if t.kind == "field":
            self.at = t
        elif t.kind == "check":
            t.on = not t.on
        elif t.kind == "row":
            for other in self.things:
                if other.kind == "row":
                    other.on = other is t
        if self.pressed is not None:
            self.pressed(self, t)
        return True

    def key(self, name: str) -> None:
        name = name.strip().lower()
        self.log.append(f"key:{name}")
        if self.at is not None and name in ("ctrl+a", "delete", "backspace"):
            self.at.text = "" if name != "ctrl+a" else self.at.text
        if self.keyed is not None:
            self.keyed(self, name)

    def type(self, text: str) -> bool:
        self.log.append(f"type:{text}")
        if self.at is None:
            return False
        self.at.text = text.strip("\n") if "key:ctrl+a" in self.log[-3:] or not self.at.text else self.at.text + text.strip("\n")
        return True

    def do(self, name: str, args: dict[str, Any]) -> tuple[str, str | None]:
        """What comes of a tool call: its result, and a close-up when it asked for one."""
        good = "RESULT: done; the screen changed. The newest picture shows it."
        if name == "reflex":
            ok = True
            if args.get("at") is not None or not (args.get("text") or args.get("keys")):
                t = self._point(args["at"]) if args.get("at") is not None else self._named(str(args.get("goal") or ""))
                ok = self.press(t)
            if not ok:
                return "NOT DONE: nothing to click at that point. Look at the newest picture and give the right one.", None
            for k in args.get("press_first") or []:
                self.key(str(k))
            if args.get("text") and not self.type(str(args["text"])):
                return "NOT TYPED: no field has the keyboard. Click it first.", None
            for k in args.get("keys") or []:
                self.key(str(k))
            return good, None
        if name == "hands":
            bad = 0
            for s in args.get("steps") or []:
                s = s if isinstance(s, dict) else {}
                what = str(s.get("do") or "")
                if "click" in what:
                    bad += sum(not self.press(self._point(p)) for p in s.get("points") or [])
                elif what == "type":
                    bad += not self.type(str(s.get("text") or ""))
                elif what == "key":
                    for k in str(s.get("keys") or "").split():
                        self.key(k)
            return (good if not bad else f"NOT DONE: {bad} of the points had nothing to click. Look at the newest picture."), None
        if name == "ui_elements":
            return "\n".join(f"[{i}] {t.kind} {t.label!r}{' (on)' if t.on else ''}" for i, t in enumerate(self.things)), None
        if name == "ui_act":
            try:
                t = self.things[int(args.get("element_id", -1))]
            except (ValueError, IndexError, TypeError):
                return "ERROR: no such element", None
            self.press(t)
            if args.get("text"):
                self.at = t
                self.type(str(args["text"]))
            return good, None
        if name == "look":
            try:
                top, left, bottom, right = (max(0.0, min(1000.0, float(v))) for v in args.get("box") or ())
                box = (int(left * W / 1000), int(top * H / 1000), max(int(right * W / 1000), int(left * W / 1000) + 20), max(int(bottom * H / 1000), int(top * H / 1000) + 20))
            except (TypeError, ValueError):
                return "ERROR: box needs four numbers", None
            return "The close-up comes with this.", self.jpeg(box)
        self.log.append(f"{name}:{low(' '.join(str(v) for v in args.values()))}")
        if self.other is not None and (said := self.other(self, name, args)) is not None:
            return said, None
        if name == "ask_user":
            return "The user hasn't answered yet.", None
        if name == "windows":
            t = self._named(f'"{args.get("target") or args.get("title") or ""}"')
            if t is not None:
                self.press(t)
            return "RESULT: done.", None
        return "RESULT: done.", None
