"""Guide mode HUD primitives (issue #1367): point, circle, arrow and label, snapped to live UIA / DOM rects.

Guide mode shows the user where to click instead of clicking. The annotations must sit exactly on the control, on any
monitor and DPI scale, and must never move the user's real mouse:

- every primitive takes a `Target`: a live accessibility element (`ui_elements` id), a browser element (`browser
  snapshot` id), or a fixed rect / point in physical screen pixels. Element rects are re-read right before drawing
  (`snap`), so a window that moved or a DPI scale change since the element list was read does not misplace them;
- shapes are clipped to the bounds of the monitors; a target wholly off screen, a degenerate (zero-size) box and a
  zero-length arrow are rejected instead of drawn;
- `point` is ALICE's own HUD pointer gliding to the target (the HUD draws it; the OS cursor is never touched);
- everything carries a ``guide:`` id and a TTL, `clear()` removes all of it at once, and the double-Esc kill switch
  clears it too.

Nothing here sends OS input: it only talks to the HUD process.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from alice.hud import client

PREFIX = "guide:"
TTL_DEFAULT = 8.0
MIN_SHAPE = 2.0  # px (same rule as the HUD model)
MIN_ARROW = 8.0  # px
Rect = tuple[float, float, float, float]  # left, top, right, bottom in physical screen pixels


@dataclass(frozen=True)
class Target:
    """What to annotate. Exactly one of element_id / browser_element / rect / point."""

    element_id: int | None = None  # from ui_elements (UI Automation / AX / AT-SPI)
    browser_element: int | None = None  # from browser snapshot
    rect: Rect | None = None
    point: tuple[float, float] | None = None

    def describe(self) -> str:
        if self.element_id is not None:
            return f"element [{self.element_id}]"
        if self.browser_element is not None:
            return f"page element [{self.browser_element}]"
        if self.rect is not None:
            return "rect " + ", ".join(str(round(v)) for v in self.rect)
        if self.point is not None:
            return f"point {round(self.point[0])}, {round(self.point[1])}"
        return "nothing"


class GuideError(ValueError):
    pass


def screen_bounds() -> Rect:
    """The union of all monitors (the virtual screen) in physical pixels."""
    try:
        from alice.tools.imaging import screen_capture

        with screen_capture() as sct:
            v = sct.monitors[0]
            return (float(v["left"]), float(v["top"]), float(v["left"] + v["width"]), float(v["top"] + v["height"]))
    except Exception:  # noqa: BLE001 - no capture backend: a generous default that still rejects absurd values
        return (-16384.0, -16384.0, 16384.0, 16384.0)


def clip_rect(r: Rect, bounds: Rect) -> Rect | None:
    """The part of `r` inside `bounds`; None when nothing (or less than MIN_SHAPE) of it is on screen."""
    l, t = max(r[0], bounds[0]), max(r[1], bounds[1])
    rr, b = min(r[2], bounds[2]), min(r[3], bounds[3])
    if rr - l < MIN_SHAPE or b - t < MIN_SHAPE:
        return None
    return (l, t, rr, b)


def clip_point(x: float, y: float, bounds: Rect) -> tuple[float, float] | None:
    if bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]:
        return (x, y)
    return None


def _uia_rect(ctx: Any, element_id: int) -> Rect:
    el = ((getattr(ctx, "state", None) or {}).get("ui_elems") or {}).get(element_id)
    if el is None:
        raise GuideError(f"element [{element_id}] is not in the last ui_elements list; call ui_elements first")
    try:
        r = el.rectangle()
    except Exception as e:  # noqa: BLE001 - the element is gone
        raise GuideError(f"element [{element_id}] is no longer on screen: {e}") from None
    return (float(r.left), float(r.top), float(r.right), float(r.bottom))


def _dom_rect(ctx: Any, ref: int) -> Rect:
    from alice.tools.browser import PLACE_JS, get_browser, screen_box

    b = get_browser(ctx)
    if getattr(b, "headless", False):
        raise GuideError("the browser is headless: nothing on screen to point at")
    box = screen_box(b.locator(ref).evaluate(PLACE_JS, timeout=2000))
    if box is None:
        raise GuideError(f"page element [{ref}] has no position on screen")
    x, y, w, h = box
    return (float(x), float(y), float(x + w), float(y + h))


def snap(ctx: Any, target: Target, *, uia: Callable[[Any, int], Rect] = _uia_rect,
         dom: Callable[[Any, int], Rect] = _dom_rect) -> Rect:
    """The target's rect, read live right now (physical screen pixels). A point becomes a 1x1 rect."""
    if target.element_id is not None:
        return uia(ctx, int(target.element_id))
    if target.browser_element is not None:
        return dom(ctx, int(target.browser_element))
    if target.rect is not None:
        l, t, r, b = (float(v) for v in target.rect)
        return (min(l, r), min(t, b), max(l, r), max(t, b))
    if target.point is not None:
        x, y = (float(v) for v in target.point)
        return (x, y, x + 1, y + 1)
    raise GuideError("no target: give an element id, a page element id, a rect or a point")


def _center(r: Rect) -> tuple[float, float]:
    return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)


class GuideOverlay:
    """Draws Guide annotations on the HUD. `send` and `bounds` are replaceable (tests, other displays)."""

    def __init__(self, ctx: Any = None, *, send: Callable[..., bool] | None = None,
                 bounds: Callable[[], Rect] | None = None, resolve: Callable[[Any, Target], Rect] | None = None,
                 ensure: Callable[[Any], str] | None = None):
        self.ctx = ctx
        self._send = send or client.show
        # The HUD is off by default and lives in another process: start it (or reach the core's) before drawing, or
        # say plainly that nothing can be shown (#1557). A test's own `send` needs none of that.
        self._ensure = ensure or (_ensure_hud if send is None else (lambda cfg: ""))
        self._bounds = bounds or (lambda: screen_bounds())
        self._resolve = resolve or snap
        self.drawn: list[dict[str, Any]] = []
        _register_kill_switch_clear()

    def _show(self, kind: str, key: str, ttl: float, **fields: Any) -> dict[str, Any]:
        cfg = getattr(self.ctx, "config", None)
        why = self._ensure(cfg)
        if why:
            raise GuideError(why)
        # Guide's tint in ALICE Live (#1538), or the one chosen in Settings → Computer control (#1557)
        fields.setdefault("tint", guide_tint(cfg))
        fields = {**guide_label(cfg), **fields}  # the label's size, background and place, chosen there too (#1572)
        msg = {"kind": kind, "id": PREFIX + key, "ttl": ttl, "severity": "info", **fields}
        if self._send is client.show:
            self._stay(msg)
        ok = self._send(kind, ttl=ttl, id=msg["id"], severity="info", **fields)
        out = {**msg, "sent": bool(ok)}
        self.drawn.append(out)
        return out

    @staticmethod
    def _stay(msg: dict[str, Any]) -> None:
        """The drawing goes along when what it is on moves, and goes away with it (alice/hud/follow.py)."""
        import time

        from alice.hud.companion import ALICE
        from alice.hud.follow import Mark

        if msg["kind"] == "guide_arrow":
            at = (msg["x2"] - 6, msg["y2"] - 6, msg["x2"] + 6, msg["y2"] + 6)
        elif msg["kind"] == "cursor":
            at = (msg["x"] - 6, msg["y"] - 6, msg["x"] + 6, msg["y"] + 6)
        elif "w" in msg:
            at = (msg["x"], msg["y"], msg["x"] + msg["w"], msg["y"] + msg["h"])
        else:
            return  # the label at the top of the screen is about no place
        ALICE.follower.place([Mark(msg["id"], at, time.monotonic() + msg["ttl"])])

    def _rect(self, target: Target) -> Rect:
        r = self._resolve(self.ctx, target)
        clipped = clip_rect(r, self._bounds()) if (r[2] - r[0] >= MIN_SHAPE and r[3] - r[1] >= MIN_SHAPE) else None
        if target.point is None and clipped is None:
            raise GuideError(f"{target.describe()} is off screen or has no size; nothing was drawn")
        return clipped or r

    def point(self, target: Target, label: str = "", ttl: float = TTL_DEFAULT) -> dict[str, Any]:
        """ALICE's HUD pointer glides to the target's centre (the real cursor stays where it is)."""
        x, y = _center(self._resolve(self.ctx, target))
        if clip_point(x, y, self._bounds()) is None:
            raise GuideError(f"{target.describe()} is off screen; nothing was drawn")
        return self._show("cursor", "pointer", ttl, x=round(x), y=round(y), action="point", text=label[:60])

    def box(self, target: Target, label: str = "", ttl: float = TTL_DEFAULT) -> dict[str, Any]:
        l, t, r, b = self._rect(target)
        return self._show("box", "box", ttl, x=round(l), y=round(t), w=round(r - l), h=round(b - t), text=label[:60])

    def circle(self, target: Target, label: str = "", ttl: float = TTL_DEFAULT, margin: float = 8.0) -> dict[str, Any]:
        l, t, r, b = self._rect(target)
        bounds = self._bounds()
        l, t = max(bounds[0], l - margin), max(bounds[1], t - margin)
        r, b = min(bounds[2], r + margin), min(bounds[3], b + margin)
        return self._show("circle", "circle", ttl, x=round(l), y=round(t), w=round(r - l), h=round(b - t),
                          text=label[:60])

    def arrow(self, source: Target, target: Target, label: str = "", ttl: float = TTL_DEFAULT) -> dict[str, Any]:
        """A curved arrow from `source` (an explanation, a previous step) to the edge of `target`."""
        bounds = self._bounds()
        sx, sy = _center(self._resolve(self.ctx, source))
        tr = self._rect(target)
        tx, ty = _center(tr)
        # Stop at the target's edge, not its middle: the arrow head must not cover the control's label.
        dx, dy = sx - tx, sy - ty
        half_w, half_h = (tr[2] - tr[0]) / 2, (tr[3] - tr[1]) / 2
        if dx or dy:
            scale = min(half_w / abs(dx) if dx else float("inf"), half_h / abs(dy) if dy else float("inf"))
            tx, ty = tx + dx * min(1.0, scale), ty + dy * min(1.0, scale)
        if clip_point(sx, sy, bounds) is None:
            sx, sy = min(max(sx, bounds[0]), bounds[2] - 1), min(max(sy, bounds[1]), bounds[3] - 1)
        if ((tx - sx) ** 2 + (ty - sy) ** 2) ** 0.5 < MIN_ARROW:
            raise GuideError("the arrow would have no length (its start is on the target); nothing was drawn")
        return self._show("guide_arrow", "arrow", ttl, x1=round(sx), y1=round(sy), x2=round(tx), y2=round(ty),
                          text=label[:60])

    def label(self, text: str, ttl: float = TTL_DEFAULT) -> dict[str, Any]:
        if not text.strip():
            raise GuideError("an empty label is not drawn")
        return self._show("label", "label", ttl, text=text[:120], icon="cursor")

    def clear(self) -> bool:
        return bool(client.send({"kind": "clear", "prefix": PREFIX})) if self._send is client.show else True


def _ensure_hud(cfg: Any) -> str:
    from alice.hud import ondemand

    return ondemand.ensure(cfg)


def guide_tint(cfg: Any) -> str:
    from alice.hud import ondemand

    return ondemand.guide_tint(cfg)


def guide_label(cfg: Any) -> dict[str, Any]:
    from alice.hud import ondemand

    return ondemand.guide_label(cfg)


_kill_hooked = False


def _register_kill_switch_clear() -> None:
    """Double Esc (the global kill switch) also takes every Guide annotation off the screen."""
    global _kill_hooked
    if _kill_hooked:
        return
    try:
        from alice.safety.killswitch import global_kill_switch

        from alice.hud.companion import ALICE

        global_kill_switch.register_callback(ALICE.wipe)
        _kill_hooked = True
    except Exception:  # noqa: BLE001 - no kill switch here: TTL and clear() still remove the annotations
        pass
