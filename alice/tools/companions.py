"""BUDDY and KAIROS tools: your buddy's state, petting/feeding; the background watch's status, on/off, wake now."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from alice.tools.base import READ, WRITE, Tool, ToolContext, ToolError, ToolResult, obj


class Buddy(Tool):
    name = "buddy"
    description = ("BUDDY, the user's little companion (a Tamagotchi). status: its drawing, name, species, rarity, "
                   "level and fullness/energy/mood. pet: pet it. feed: feed it. play: play a game. rename: new name. "
                   "reroll: draw a new species/companion.")
    parameters = obj({"action": {"type": "string", "enum": ["status", "pet", "feed", "play", "rename", "reroll"],
                                 "description": "What to do."},
                      "value": {"type": "string", "description": "rename: the new name."}}, ["action"])
    risk = READ

    def run(self, ctx: ToolContext, action: str, value: str = "") -> ToolResult:
        from alice import buddy

        if action == "status":
            return ToolResult(buddy.card(ctx.config))
        return ToolResult(buddy.act(action, value))


class Kairos(Tool):
    name = "kairos"
    description = ("KAIROS, ALICE's background watch: wakes up by itself to keep an eye on things and notifies only "
                   "when there is something useful; it only reads. status: whether it is on, the next sweep, today's "
                   "use and the last sweeps. on/off: turn it on or off. wake: sweep now (only while it is on).")
    parameters = obj({"action": {"type": "string", "enum": ["status", "on", "off", "wake"],
                                 "description": "What to do."}}, ["action"])
    risk = WRITE

    def risk_for(self, args: dict[str, Any]) -> str:
        return READ if args.get("action") == "status" else WRITE

    def run(self, ctx: ToolContext, action: str) -> ToolResult:
        from alice import kairos

        if action == "status":
            return ToolResult(describe(ctx.config))
        if action == "wake":
            if not kairos.request_wake(cfg=ctx.config):
                raise ToolError("KAIROS is off: turn it on first (action=on).")
            if not kairos.view(cfg=ctx.config)["core_running"]:
                return ToolResult("KAIROS will sweep once the core runs; the core isn't running now.")
            return ToolResult("KAIROS will sweep on the core's next tick.")
        if action in ("on", "off"):
            kairos.set_enabled(ctx.config, action == "on")
            return ToolResult("KAIROS " + ("turned on: the first sweep within a few minutes." if action == "on"
                                           else "turned off."))
        raise ToolError(f"unknown action: {action}")


def describe(cfg: Any) -> str:
    from alice import kairos

    v = kairos.view(cfg=cfg)
    on = kairos.is_enabled(cfg)
    rows = [f"KAIROS {'on' if on else 'off'}"]
    if on and not v["core_running"]:
        rows.append("the core isn't running, so nothing wakes it up")
    if v["running"]:
        rows.append("a sweep is running now")
    if on and v["next"]:
        rows.append("next sweep: " + datetime.fromtimestamp(v["next"]).strftime("%d.%m %H:%M"))
    if v["last"]:
        rows.append("last sweep: " + datetime.fromtimestamp(v["last"]).strftime("%d.%m %H:%M"))
    if v["skipped"]:
        rows.append(f"last postponed because: {v['skipped']}")
    rows.append(f"{v['wakes']}/{v['daily_wakes']} sweeps and {v['tokens']}/{v['daily_tokens']} tokens today")
    for h in v["history"][:8]:
        what = "; ".join(f"notified: {n.get('title', '')}" for n in h.get("notified") or [])
        what = " ".join(x for x in (h.get("summary", ""), what, h.get("error", "")) if x) or "silent"
        rows.append(f"- {datetime.fromtimestamp(h['ts']).strftime('%d.%m %H:%M')}: {what}")
    return "\n".join(rows)


TOOLS = [Buddy(), Kairos()]
