"""Ask before each step (#1560): an opt-in safe mode for ALICE Live where every action that sends input (a click, a
key, typing, a browser command, a UI Automation action, a screen agent run) waits for the user's Allow first.

It is not a fifth execution mode: it rides on Drive and Background (Guide and Preview never act). The bar turns it on
for Live's own chat (``ctx.state["confirm_each"]``, kept with the chat's meta). The question goes to the user's
interface as the safety gate's pill does, marked as a step (``{"step": True}``): Allow goes on, Skip (or no answer
within STEP_SECONDS) leaves the step undone and tells the model so; Stop in the bar stops the whole job. With no one
to ask, the step is skipped, as the gate fails closed.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Any, Iterator

from alice.tools.base import ToolError

STATE_KEY = "confirm_each"
STEP_SECONDS = 30.0  # a step the user has to read; longer than the gate's 10 s, and its end is Skip, never Allow


# The step being sent has the user's Allow: the layers below it (an observer, ui_act) are the same step, not a new one.
_allowed: contextvars.ContextVar[bool] = contextvars.ContextVar("alice_step_allowed", default=False)


class StepSkipped(ToolError):
    """The user did not allow the step; the text says why. The reflex loop stops there, as after a mode's refusal."""

    kind = "mode_refusal"


@contextmanager
def allowed(asked: bool = True) -> Iterator[None]:
    """Round the sending of a step the user has been asked about (`asked` False: nobody has, the layers below ask)."""
    token = _allowed.set(asked or _allowed.get())
    try:
        yield
    finally:
        _allowed.reset(token)


def active(ctx: Any) -> bool:
    from alice.modes.policy import PARENT_KEY, current_mode

    state = getattr(ctx, "state", None)
    if isinstance(state, dict) and isinstance(state.get(PARENT_KEY), dict):
        state = state[PARENT_KEY]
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

    if _allowed.get() or not active(ctx) or not acting(verb):
        return None
    from alice.safety.gate import context_asker

    what = describe(tool, verb, str(details.get("target") or ""), str(details.get("text") or ""),
                    str(details.get("keys") or ""))
    ask = context_asker(ctx)
    answer = "unavailable"
    if ask is not None:
        from alice.modes import drive

        with drive.question() as q:
            try:
                answer = str(ask(what, STEP_SECONDS, {"step": True}) or "").strip().lower()
            except Exception:  # noqa: BLE001 - an interface that fails to ask means no one said Allow
                answer = "cancel"
            q.allowed = answer == "now"
    if answer == "now":
        return None
    if answer == "aloud":  # "Hey Alice": there is no card, so the question is put into words
        return (f"approval needed (ask before each step is on): {what}. Ask the user aloud, in one short sentence, whether to do "
                "it; if they say yes, repeat the same call.")
    why = {"cancel": "the user pressed Skip", "timeout": "the user did not answer in time",
           "stopped": "the job was ended while the question was open; the user did not answer it",
           "unavailable": "no one can allow it in this interface"}.get(answer, "it was not allowed")
    return (f"SKIPPED (ask before each step is on): {what} was not done, because {why}. Don't repeat the same step; "
            "go on another way if there is one, or tell the user what is left.")
