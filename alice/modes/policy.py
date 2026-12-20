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

The mode lives in the tool context's state (``ctx.state["execution_mode"]``); `set_mode` changes it. Unknown values
fall back to Drive.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from alice.tools.base import ToolError

MODES = ("drive", "guide", "dry_run", "background")
DEFAULT_MODE = "drive"
STATE_KEY = "execution_mode"

# Verbs that only look at the screen / page or draw ALICE's own guidance on the HUD.
GUIDE_ALLOWED_VERBS = frozenset({
    "ui_elements", "snapshot", "screenshot", "grab_screen", "text", "tabs", "cursor_position", "downloads", "wait",
    "say", "point", "highlight", "circle", "arrow", "label", "clear", "observe", "read", "query", "active_window",
})
# Tools whose effects stay inside ALICE (its notes, its session list): they change nothing on the user's computer.
GUIDE_ALLOWED_TOOLS = frozenset({"notes", "session"})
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


def current_mode(ctx: Any) -> str:
    state = getattr(ctx, "state", None)
    mode = state.get(STATE_KEY) if isinstance(state, dict) else None
    mode = str(mode or DEFAULT_MODE).strip().lower().replace("-", "_")
    return mode if mode in MODES else DEFAULT_MODE


def set_mode(ctx: Any, mode: str) -> str:
    mode = str(mode or DEFAULT_MODE).strip().lower().replace("-", "_")
    if mode not in MODES:
        raise ValueError(f"unknown execution mode: {mode} (one of {', '.join(MODES)})")
    ctx.state[STATE_KEY] = mode
    return mode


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
        return tool_name in GUIDE_ALLOWED_TOOLS or str(risk or "").lower() not in MUTATING_RISKS

    def check_verb(self, tool: str, verb: str) -> None:
        if not self.allows_verb(verb):
            raise ModeRefusalError(tool, verb, self.mode)

    def check_tool(self, tool_name: str, risk: str, verb: str = "") -> None:
        if not self.allows_tool(tool_name, risk):
            raise ModeRefusalError(tool_name, verb, self.mode)

    @classmethod
    def of(cls, ctx: Any) -> "ModePolicy":
        return cls(current_mode(ctx))


def guard(ctx: Any, tool: str, verb: str) -> None:
    """Raise ModeRefusalError when the active mode forbids `verb` of `tool` (call it before any OS / DOM input)."""
    ModePolicy.of(ctx).check_verb(tool, verb)
