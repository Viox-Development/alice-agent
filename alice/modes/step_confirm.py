"""Ask before each step (#1560): an opt-in safe mode for ALICE Live where every action that sends input (a click, a
key, typing, a browser command, a UI Automation action, a screen agent run) waits for the user's Allow first.

It is not a fifth execution mode: it rides on Drive and Background (Guide and Preview never act). The bar turns it on
for Live's own chat (``ctx.state["confirm_each"]``, kept with the chat's meta). The question goes to the user's
interface as the safety gate's pill does, marked as a step (``{"step": True}``): Allow goes on, Skip (or no answer
within STEP_SECONDS) leaves the step undone and tells the model so; Stop in the bar stops the whole job. With no one
to ask, the step is skipped, as the gate fails closed.
"""

from __future__ import annotations

from typing import Any

STATE_KEY = "confirm_each"
STEP_SECONDS = 30.0  # a step the user has to read; longer than the gate's 10 s, and its end is Skip, never Allow


def active(ctx: Any) -> bool:
    from alice.modes.policy import current_mode

    state = getattr(ctx, "state", None)
    return bool(isinstance(state, dict) and state.get(STATE_KEY)) and current_mode(ctx) in ("drive", "background")


def describe(tool: str, verb: str, target: str = "", text: str = "", keys: str = "") -> str:
    """The step in a few words, for the question: "click element 12 (ui_act)", "type "hello" (computer)"."""
    parts = [(verb or "act").replace("_", " ")]
    if target:
        parts.append(str(target)[:80])
    if keys:
        parts.append(f"keys {str(keys)[:40]}")
    if text:
        t = " ".join(str(text).split())
        parts.append("“" + (t[:60] + "…" if len(t) > 60 else t) + "”")
    return " ".join(parts) + f" ({tool})"


def gate(ctx: Any, tool: str, verb: str, **details: Any) -> str | None:
    """None: the step may run (the mode is off, the verb sends nothing, or the user pressed Allow). Otherwise the
    text the tool returns in place of acting."""
    from alice.modes.dry_run import acting

    if not active(ctx) or not acting(verb):
        return None
    from alice.safety.gate import context_asker

    what = describe(tool, verb, str(details.get("target") or ""), str(details.get("text") or ""),
                    str(details.get("keys") or ""))
    ask = context_asker(ctx)
    answer = "unavailable"
    if ask is not None:
        try:
            answer = str(ask(what, STEP_SECONDS, {"step": True}) or "").strip().lower()
        except Exception:  # noqa: BLE001 - an interface that fails to ask means no one said Allow
            answer = "cancel"
    if answer == "now":
        return None
    why = {"cancel": "the user pressed Skip", "timeout": "the user did not answer in time",
           "unavailable": "no one can allow it in this interface"}.get(answer, "it was not allowed")
    return (f"SKIPPED (ask before each step is on): {what} was not done, because {why}. Don't repeat the same step; "
            "go on another way if there is one, or tell the user what is left.")
