"""Screen jobs in a live voice conversation: one tool, one path, whatever backend is talking.

ChatGPT Realtime had no tool that could click. "Ekrandaki videoya tıkla" went to the YouTube tool, which searched for a
video and opened it, or to `think`, where a large model took 12 seconds and more. Gemini Live had `reflex`, but its
prompt sent web pages to the browser tool's browser, which may not be the one the user is looking at.

Both now do it the same way: the `reflex` tool on the window the user sees, with the target found by the rules of
alice/reflex/target.py where they are enough. `reroute` catches the call when the model picks another tool all the same,
`prepare` reads the screen while the model is still writing the call, and `record` writes how long each stage took.
"""

from __future__ import annotations

from typing import Any

from alice.reflex.target import on_screen_request

MAX_STEPS = 8  # a longer job belongs to `think`
# Tools a live model has picked for "click the video on the screen" instead of clicking it.
WRONG_TOOLS = {"youtube", "browser", "web_search", "web_fetch", "windows", "think", "computer_task", "computer",
               "spotify", "media"}
# ...but not when they do what was said: these actions act on something already open.
RIGHT_ACTIONS = {"seek", "play_pause", "next", "prev", "previous", "pause", "resume", "stop", "volume", "mute", "close",
                 "minimize", "maximize", "left", "right", "other_screen", "focus", "switch_tab", "list", "move", "snap", "click"}

TOOL = {
    "type": "function",
    "name": "on_screen",
    "description": ("Do something on the screen the user is looking at, in any app or web page: click a video, link, "
                    "button, picture or tab, type into a field, scroll. Takes about a second. The only tool that can "
                    "click. If it says several things fit, ask the user which one and call it again."),
    "parameters": {"type": "object", "properties": {
        "goal": {"type": "string", "description": "What the user asked for in their own words, with every detail that "
                                                  "says which one: names, 'second', 'on the right', 'this' (e.g. "
                                                  "'ekrandaki ikinci videoya tıkla'). Don't translate, don't add steps."},
        "text": {"type": "string", "description": "Only to type: the text to type with the keyboard."}},
        "required": ["goal"]},
}

# For the instructions of the live models.
RULE = """If the user asks for something they can see ("ekrandaki", "şuna tıkla", "sağdaki video", "click that link"), it is
ALREADY on their screen: call `on_screen` with their words. Never search for it, never open a new one with `youtube` or
`windows`, never hand it to `think`. `youtube` is only for a video that is not on the screen."""


def reflex_args(goal: str, text: str = "") -> dict[str, Any]:
    args: dict[str, Any] = {"goal": goal, "target": "desktop", "max_steps": MAX_STEPS}
    if text:
        args["text"] = text
    return args


def plain_args(words: str, ctx: Any, cfg: Any) -> dict[str, Any] | None:
    """The `reflex` arguments when the words alone say the whole step and it can be done here and now: "aşağı kaydır",
    "sonraki sekme", "Spotify'ı aç" (alice/reflex/instant.py). Only in Drive: Preview plans, and Background leaves the window
    in front alone, so there the chat model decides as before. Guide shows: "kaydet nerede?" is answered there too."""
    from alice.feature_flags import enabled
    from alice.modes.policy import current_mode
    from alice.reflex import instant

    mode = current_mode(ctx)
    if mode not in ("drive", "guide") or not enabled("instant_commands", cfg):
        return None
    plan = instant.match_instant_command(words)
    if plan is None or mode == "guide" and plan.kind != "show" or not instant.resolvable(plan):
        return None
    return reflex_args(" ".join(words.split()))


def ready_step(agent: Any, words: str) -> dict[str, Any] | None:
    """For "Hey Alice" without a live model: the first step of the turn where nobody has to think about it, the time or one plain
    command. Before, each of them waited for a chat model, and with none to be reached nothing opened."""
    import time

    from alice.voice import clock
    from alice.voice.live_command import _call

    try:
        if told := clock.answer(words):
            return {"role": "assistant", "content": told}
        ctx = agent.ctx
        args = plain_args(words, ctx, getattr(ctx, "config", None)) if "reflex" in agent.tools else None
    except Exception:  # noqa: BLE001 - the model decides, as before
        return None
    return {"role": "assistant", "content": "", "tool_calls": [_call("reflex", args)], "_close": True, "_at": time.monotonic()} if args else None


def reroute(name: str, args: dict[str, Any], heard: str) -> dict[str, Any] | None:
    """The `reflex` arguments to run instead, when the user asked in plain words to click something on the screen and
    the model called a tool that would do something else. None: the call is right as it is."""
    if name == "reflex":
        # the right tool on the wrong screen: the browser it drives may not be the one the user sees
        if args.get("target") == "browser" and not args.get("url") and on_screen_request(heard):
            return {**args, "target": "desktop"}
        return None
    if name not in WRONG_TOOLS or str(args.get("action") or "") in RIGHT_ACTIONS or not on_screen_request(heard):
        return None
    return reflex_args(" ".join(heard.split()))


def prepare(ctx: Any) -> Any:
    """Read the screen for the call that is coming. Runs on the tool thread; never acts, never raises."""
    from alice.tools.base import ToolResult
    from alice.tools.meta import prepare_screen

    if ctx is not None and isinstance(getattr(ctx, "state", None), dict):
        prepare_screen(ctx)
    return ToolResult("")


def record(ctx: Any, ended: float | None, called: float, model: str = "") -> str:
    """One line on where the time went between the user's last word and the click (monotonic times), for
    `alice voice latency` and voice.log. "" when nothing was clicked."""
    state = getattr(ctx, "state", None)
    t = state.pop("screen_timing", None) if isinstance(state, dict) else None
    if not isinstance(t, dict) or "t_act" not in t:
        return ""
    now = float(t["t_act"])
    start = ended if ended is not None and ended <= called else called
    row = {"think_s": round(called - start, 2), "read_s": round(float(t.get("read_ms") or 0) / 1000, 2),
           "pick_s": round(float(t.get("pick_ms") or 0) / 1000, 2),
           "click_s": round(float(t.get("act_ms") or 0) / 1000, 2), "how": str(t.get("how") or "")}
    from alice.voice import latency

    try:
        latency.record("screen", max(0.0, now - start), model=model, **row)
    except Exception:  # noqa: BLE001 - a measurement must not break the conversation
        pass
    return (f"screen action {now - start:.1f} s after the user stopped: model {row['think_s']} s, reading the screen "
            f"{row['read_s']} s, choosing {row['pick_s']} s ({row['how']}), click {row['click_s']} s")

