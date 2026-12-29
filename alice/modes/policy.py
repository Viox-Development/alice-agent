"""Strict execution-mode policy gate at the tool layer (issue #1366).

"Please don't click" in a prompt is a request, not a guarantee: a model can still emit `click`, `type`, a shell
command or a file write. Guide mode ("show me how, never touch my computer") is therefore enforced in code, at the
execution boundary, before any OS, browser (Playwright) or file system API is called:

- the agent's tool dispatcher refuses every tool call whose risk for its arguments is not read-only (write, exec,
  computer, danger, send), except ALICE's own bookkeeping (`GUIDE_ALLOWED_TOOLS`);
- the computer-use tools check the verb again themselves (`guard(ctx, tool, verb)`): `ui_act`, `computer`,
  `computer_task`, `browser`, `reflex` and the reflex observers. Only observation (`ui_elements`, `snapshot`,
  `screenshot`, `text`, ...) and Guide output (`say`, `point`, `highlight`, `circle`, `arrow`, `label`, `clear`)
  pass.

A refusal raises `ModeRefusalError` (``guide_mode_refusal: ...``), a `ToolError`: the tool returns a deterministic
error result and the reflex recovery ladder (#1364) stops at once instead of retrying.

Background mode (#1510) refuses the tools that drive the real mouse and keyboard (`FOREGROUND_TOOLS`) with
`BackgroundRefusalError` (``background_mode_refusal: ...``); `ui_act` acts through the OS's Background executor.

The mode lives in the tool context's state (``ctx.state["execution_mode"]``); `set_mode` changes it. Unknown values
fall back to Drive.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from alice.tools.base import ToolError

MODES = ("drive", "guide", "dry_run", "background")
DEFAULT_MODE = "drive"
STATE_KEY = "execution_mode"
TURN_KEY = "execution_mode_now"  # for one turn only: "Run live" under a Preview's plan
PARENT_KEY = "mode_of"  # a helper: the state of the chat that started it

# Verbs that only look at the screen / page or draw ALICE's own guidance on the HUD.
GUIDE_ALLOWED_VERBS = frozenset({
    "ui_elements", "snapshot", "screenshot", "grab_screen", "text", "tabs", "cursor_position", "downloads", "wait",
    "say", "point", "highlight", "circle", "arrow", "label", "clear", "observe", "read", "query", "active_window",
})
# Tools whose effects stay inside ALICE (its notes, its session list): they change nothing on the user's computer.
GUIDE_ALLOWED_TOOLS = frozenset({"notes", "session"})
WRITES_FILES = frozenset({"generate_image"})  # rated for the network they use, and they leave a file on the computer
# Risks that change the user's computer, files, accounts or the outside world.
MUTATING_RISKS = frozenset({"write", "exec", "computer", "danger", "send"})


class ModeRefusalError(ToolError):
    """An action the active execution mode forbids. Never retried (#1364)."""

    kind = "guide_mode_refusal"

    def __init__(self, tool: str, verb: str, mode: str = "guide"):
        self.tool, self.verb, self.mode = tool, verb, mode
        what = f"{tool} {verb}".strip()
        super().__init__(f"guide_mode_refusal: '{what}' was blocked: {mode} mode only shows, it never clicks, types, "
                         "runs or writes anything. Show the user the step instead (point / highlight / say), or ask "
                         "them to switch to Drive mode.")


class BackgroundRefusalError(ModeRefusalError):
    """An action Background mode can't do without the user's pointer, keyboard or focus (#1510). Never retried."""

    kind = "background_mode_refusal"

    def __init__(self, tool: str, verb: str, why: str = ""):
        self.tool, self.verb, self.mode = tool, verb, "background"
        what = f"{tool} {verb}".strip()
        ToolError.__init__(self, f"background_mode_refusal: '{what}' was not done: "
                           + (why or "Background mode never moves the user's mouse, types into the window they are "
                              "using or brings a window to the front. Use ui_act on the target app's elements, or ask "
                              "the user to switch this task to Drive mode."))


# Tools that drive the real mouse and keyboard: in Background mode only their observation verbs pass. ui_act goes
# through the OS's Background executor instead (alice/modes/background/runtime.py).
FOREGROUND_TOOLS = frozenset({"computer", "computer_task", "reflex", "hands", "play", "sketch"})


def off_here() -> str:
    """Why Background mode can't work in this session at all: Wayland. "" anywhere else."""
    if not sys.platform.startswith("linux"):
        return ""
    from alice.modes.background.linux import unsupported_reason

    why = unsupported_reason()
    return f"{why}. Tell the user so" if why else ""


def current_mode(ctx: Any) -> str:
    state = getattr(ctx, "state", None)
    if isinstance(state, dict) and isinstance(state.get(PARENT_KEY), dict):
        state = state[PARENT_KEY]  # a helper works as its chat does now, also when the user changes the mode while it works
    mode = (state.get(TURN_KEY) or state.get(STATE_KEY)) if isinstance(state, dict) else None
    mode = str(mode or DEFAULT_MODE).strip().lower().replace("-", "_")
    return mode if mode in MODES else DEFAULT_MODE


def set_mode(ctx: Any, mode: str) -> str:
    mode = str(mode or DEFAULT_MODE).strip().lower().replace("-", "_")
    if mode not in MODES:
        raise ValueError(f"unknown execution mode: {mode} (one of {', '.join(MODES)})")
    ctx.state[STATE_KEY] = mode
    ctx.state.pop(TURN_KEY, None)
    return mode


def hand_on(ctx: Any, child: Any) -> None:
    """A chat or council started from here works as this one does: a chat that only shows started one that
    clicked, and one that asks before each step started one that didn't."""
    from alice.modes import step_confirm

    mode = current_mode(ctx)
    if mode != DEFAULT_MODE:
        child.state[STATE_KEY] = mode
    if (getattr(ctx, "state", None) or {}).get(step_confirm.STATE_KEY):
        child.state[step_confirm.STATE_KEY] = True


def stricter(ctx: Any, other: Any) -> bool:
    """Does this chat only show (Guide, Preview) while the other one acts? Then it gives the other no work."""
    return current_mode(ctx) in ("guide", "dry_run") and current_mode(other) not in ("guide", "dry_run")


@dataclass(frozen=True)
class ModePolicy:
    mode: str = DEFAULT_MODE

    @property
    def guide(self) -> bool:
        return self.mode == "guide"

    def allows_verb(self, verb: str) -> bool:
        return not self.guide or (verb or "").strip().lower() in GUIDE_ALLOWED_VERBS

    def allows_tool(self, tool_name: str, risk: str) -> bool:
        if not self.guide:
            return True
        return tool_name in GUIDE_ALLOWED_TOOLS or (str(risk or "").lower() not in MUTATING_RISKS and tool_name not in WRITES_FILES)

    def check_verb(self, tool: str, verb: str) -> None:
        if self.mode == "background":
            if tool in FOREGROUND_TOOLS and (verb or "").strip().lower() not in GUIDE_ALLOWED_VERBS:
                raise BackgroundRefusalError(tool, verb, off_here())
            return
        if not self.allows_verb(verb):
            raise ModeRefusalError(tool, verb, self.mode)

    def check_tool(self, tool_name: str, risk: str, verb: str = "") -> None:
        if not self.allows_tool(tool_name, risk):
            raise ModeRefusalError(tool_name, verb, self.mode)

    @classmethod
    def of(cls, ctx: Any) -> "ModePolicy":
        return cls(current_mode(ctx))


# What sends every input through drive.driving, and so by ALICE's own mouse and keyboard where she has them.
OWN_HAND_TOOLS = frozenset({"hands", "computer", "sketch"})


def guard(ctx: Any, tool: str, verb: str) -> None:
    """Raise ModeRefusalError when the active mode forbids `verb` of `tool` (call it before any OS / DOM input)."""
    if tool in OWN_HAND_TOOLS and current_mode(ctx) == "background":
        from alice import feature_flags
        from alice.modes import own

        if feature_flags.enabled("background_mode") and own.hand_for(ctx) is not None:
            return  # never the user's: what her own hand can't do is refused where it is tried (#1747)
    ModePolicy.of(ctx).check_verb(tool, verb)
