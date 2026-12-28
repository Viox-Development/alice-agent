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
        "- clear removes every annotation; they also fade out after ttl seconds.\n"
        "- steps: a guide the user does themselves: step 1 is shown, the window watched (never clicked) until they "
        "did it, then the next one; a wrong control gets the step explained again. Each step: {text, target "
        "(control label or id), until}. next / stop / status control it; Esc twice ends it."
    )
    parameters = obj({
        "action": {"type": "string", "enum": ["point", "circle", "box", "arrow", "label", "clear", "steps", "next",
                                              "stop", "status"],
                   "description": "point: glide the HUD pointer to the target | circle / box: ring the target | "
                                  "arrow: curved arrow to the target | label: a short line on the HUD | clear | "
                                  "steps: start a step-by-step guide the user follows | next / stop / status: of "
                                  "that guide."},
        "steps": {"type": "array", "description": "For action=steps: the steps, in order (at most 12).",
                  "items": {"type": "object", "properties": {
                      "text": {"type": "string", "description": "What the user should do, one short sentence."},
                      "target": {"type": "string", "description": "The control's label or accessibility id."},
                      "until": {"type": "object", "description": "Done when: {value: text} the control holds text (\"\": "
                                                                "any), {shows: text} the text is on screen; left out: "
                                                                "the screen changes."}},
                      "required": ["text"]}},
        "window": {"type": "string", "description": "For action=steps: the window's title (default: the one in "
                                                    "front)."},
        "page": {"type": "boolean", "description": "For action=steps: the tutorial is in ALICE's browser page."},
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
            text: str = "", ttl: float | None = None, steps: list[dict[str, Any]] | None = None,
            window: str | None = None, page: bool = False) -> ToolResult:
        from alice.hud import ondemand
        from alice.hud.guide_overlay import GuideError, GuideOverlay, Target

        if action in ("next", "stop", "status"):
            return _control(ctx, action)
        if action != "clear" and not _on(ctx):
            return ToolResult("showing the steps on the screen is turned off in the settings ([computer_use] guide_mode); "
                              "tell the user the steps in words", is_error=True)
        # The HUD is off by default and runs in another process: reach it, or start it for the drawings (#1557)
        why = ondemand.ensure(ctx.config)
        if why:
            return ToolResult(why, is_error=True)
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
            if action == "steps":
                return _start(ctx, steps or [], window, bool(page))
            if action == "clear":
                _control(ctx, "stop")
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


RUN_KEY = "guide_run"
MAX_STEPS = 12


def _start(ctx: ToolContext, raw: list[dict[str, Any]], window: str | None, page: bool) -> ToolResult:
    """A step-by-step guide (#1368) in a background thread: it watches the window and moves the ink by itself."""
    import threading

    from alice.modes.guide import GuideRun, GuideSession, GuideStep, hud_drawer

    steps = []
    for s in raw[:MAX_STEPS]:
        if not isinstance(s, dict) or not str(s.get("text") or "").strip():
            raise ToolError("each step needs its text")
        until = s.get("until") if isinstance(s.get("until"), dict) else None
        if until is not None:
            until = {k: str(v) for k, v in until.items() if k in ("value", "shows")} or None
        steps.append(GuideStep(str(s["text"]).strip()[:200], str(s.get("target") or "")[:120], until))
    if not steps:
        raise ToolError("give the steps: [{text, target, until}]")
    _control(ctx, "stop")  # one guide at a time
    import copy

    from alice.modes.policy import STATE_KEY
    from alice.reflex.observers import BrowserObserver, DesktopObserver

    # The observer reads the screen in Guide mode whatever mode the chat is in: no window is brought to the front and
    # no input is sent while the user works, for as long as the guide runs.
    gctx = copy.copy(ctx)
    gctx.state = {**ctx.state, STATE_KEY: "guide"}
    observer = BrowserObserver(gctx, None) if page else DesktopObserver(gctx, window, steps[0].instruction)
    draw, clear = hud_drawer(ctx)
    session = GuideSession(observer, steps, draw=draw, clear=clear)
    _tell_the_bar(ctx, session)
    session.start()
    thread = threading.Thread(target=session.run, name="alice-guide", daemon=True)
    ctx.state[RUN_KEY] = GuideRun(session, thread, steps)
    thread.start()
    return ToolResult(f"guide started with {len(steps)} steps; step 1 is on the screen: {steps[0].instruction}. "
                      "It moves to the next step by itself when the user has done one; nothing is clicked or typed. "
                      "Use action=status to see where the user is.")


def _tell_the_bar(ctx: ToolContext, session: Any) -> None:
    """A guide of ALICE Live's own chat stands in its bar, with Next and Stop."""
    from alice.session import LIVE_SID

    publish = ctx.state.get("publish")
    if callable(publish) and ctx.state.get("session_id") == LIVE_SID:
        session.on_change = lambda: publish({"type": "live", "guide": session.snapshot(), "guide_end": session.state if session.done else ""})


def _on(ctx: ToolContext) -> bool:
    """[computer_use] guide_mode, or the user chose the Guide mode for this chat: that asks for the drawings itself."""
    from alice.feature_flags import enabled
    from alice.modes.policy import current_mode

    return enabled("guide_mode", ctx.config) or current_mode(ctx) == "guide"


def _control(ctx: ToolContext, action: str) -> ToolResult:
    run = ctx.state.get(RUN_KEY)
    if run is None:
        return ToolResult("no step-by-step guide is running", is_error=action != "stop")
    if action == "next":
        run.session.next()
    elif action == "stop":
        run.session.stop("stopped by ALICE")
    return ToolResult(run.summary())


TOOLS = [Guide()]
