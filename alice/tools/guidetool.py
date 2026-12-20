"""The `guide` tool (issue #1367): show the user where to click, on the HUD, without touching anything."""

from __future__ import annotations

from typing import Any

from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj


class Guide(Tool):
    name = "guide"
    description = (
        "Shows the user where something is on screen instead of doing it (Guide mode): ALICE's HUD pointer glides to "
        "it, or a circle, box or curved arrow is drawn around it, with a short label. Never clicks, types or moves the "
        "real mouse.\n"
        "- Target an element by element_id (from ui_elements) or browser_element (from browser snapshot): its position "
        "is re-read right before drawing; or give x, y (and w, h) in screen pixels.\n"
        "- arrow: from_element_id / from_x,from_y (the step or explanation) to the target.\n"
        "- clear removes every annotation; they also fade out after ttl seconds."
    )
    parameters = obj({
        "action": {"type": "string", "enum": ["point", "circle", "box", "arrow", "label", "clear"],
                   "description": "point: glide the HUD pointer to the target | circle / box: ring the target | "
                                  "arrow: curved arrow to the target | label: a short line on the HUD | clear."},
        "element_id": {"type": "integer", "description": "Target from ui_elements."},
        "browser_element": {"type": "integer", "description": "Target from browser snapshot."},
        "x": {"type": "number", "description": "Target x (screen pixels)."},
        "y": {"type": "number", "description": "Target y (screen pixels)."},
        "w": {"type": "number", "description": "Target width (screen pixels), for circle / box."},
        "h": {"type": "number", "description": "Target height (screen pixels), for circle / box."},
        "from_element_id": {"type": "integer", "description": "Arrow start from ui_elements."},
        "from_x": {"type": "number", "description": "Arrow start x (screen pixels)."},
        "from_y": {"type": "number", "description": "Arrow start y (screen pixels)."},
        "text": {"type": "string", "description": "Short label, e.g. 'Click Save here'."},
        "ttl": {"type": "number", "description": "Seconds the annotation stays (1-60). Default 8."},
    }, ["action"])
    risk = READ  # draws on ALICE's own HUD only: allowed in Guide mode

    def run(self, ctx: ToolContext, action: str, element_id: int | None = None, browser_element: int | None = None,
            x: float | None = None, y: float | None = None, w: float | None = None, h: float | None = None,
            from_element_id: int | None = None, from_x: float | None = None, from_y: float | None = None,
            text: str = "", ttl: float | None = None) -> ToolResult:
        from alice.hud import client
        from alice.hud.guide_overlay import GuideError, GuideOverlay, Target

        if not client.active:
            return ToolResult("the HUD is off, so nothing can be shown on screen; describe the step in words instead",
                              is_error=True)
        life = max(1.0, min(float(ttl), 60.0)) if ttl is not None else 8.0
        g = GuideOverlay(ctx)

        def target_of(eid: Any, bid: Any, px: Any, py: Any, pw: Any = None, ph: Any = None) -> Target:
            if eid is not None:
                return Target(element_id=int(eid))
            if bid is not None:
                return Target(browser_element=int(bid))
            if px is not None and py is not None:
                if pw is not None and ph is not None:
                    return Target(rect=(float(px), float(py), float(px) + float(pw), float(py) + float(ph)))
                return Target(point=(float(px), float(py)))
            raise ToolError("give a target: element_id, browser_element, or x and y")

        try:
            if action == "clear":
                g.clear()
                return ToolResult("guide annotations cleared")
            if action == "label":
                g.label(text, life)
                return ToolResult(f"label shown: {text[:60]}")
            target = target_of(element_id, browser_element, x, y, w, h)
            if action == "point":
                out = g.point(target, text, life)
                where = f"{out['x']}, {out['y']}"
            elif action in ("circle", "box"):
                out = (g.circle if action == "circle" else g.box)(target, text, life)
                where = f"{out['x']}, {out['y']} {out['w']}x{out['h']}"
            elif action == "arrow":
                source = target_of(from_element_id, None, from_x, from_y)
                out = g.arrow(source, target, text, life)
                where = f"{out['x1']}, {out['y1']} -> {out['x2']}, {out['y2']}"
            else:
                raise ToolError(f"unknown action: {action}")
        except GuideError as e:
            return ToolResult(str(e), is_error=True)
        return ToolResult(f"{action} shown at {where} ({target.describe()})"
                          + ("" if out.get("sent") else " - the HUD did not confirm it"))


TOOLS = [Guide()]
