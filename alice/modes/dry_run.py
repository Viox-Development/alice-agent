"""Dry-run / Preview mode (issue #1374): plan the real steps, show them, send nothing.

Guide mode (#1366) refuses every acting verb. Dry run goes one step further for the user who wants to see what ALICE
would do before letting it: the acting steps are planned as usual, but at the execution boundary they are recorded
instead of sent. The same boundary carries the same guarantee as Guide mode: the computer-use tools (`computer`,
`ui_act`, `browser`, the reflex observers) call `intercept()` right before any mouse, keyboard, UI Automation or
Playwright input, and in dry run nothing past it runs.

Each recorded step goes into the context's `PreviewPlan` (``ctx.state["preview_plan"]``) and onto the HUD: the
cursor preview where a click would land (`views.click_target`, without the click) or the frame of the element.
The reflex tool turns the plan into a card with **Run live** / **Cancel**: Run live is the user's go-ahead to run the
same goal for real.

Scripts: `alice reflex --dry-run` previews; with ``ALICE_DRY_RUN=1`` in the environment, scripts preview by default
and need an explicit ``--live`` to act.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any

from alice.modes.policy import GUIDE_ALLOWED_VERBS, current_mode
from alice.tools.base import ToolError

PLAN_KEY = "preview_plan"
# Tools that record their own steps at the input boundary (finer than one step per call); the agent records any
# other acting tool call as one step.
SELF_PREVIEWING = frozenset({"computer", "computer_task", "reflex", "ui_act", "browser", "hands", "play", "sketch"})
ENV_DEFAULT = "ALICE_DRY_RUN"
DRY_RUN = "dry_run"


class PreviewOnly(ToolError):
    """Something tried to send input in a dry run."""

    kind = "mode_refusal"


def active(ctx: Any) -> bool:
    return current_mode(ctx) == DRY_RUN


def acting(verb: str) -> bool:
    """Would the verb send input? (everything Guide mode does not allow; waiting changes nothing either)"""
    return (verb or "").strip().lower() not in GUIDE_ALLOWED_VERBS


def scripts_default_to_dry_run(env: dict[str, str] | None = None) -> bool:
    """ALICE_DRY_RUN=1 (true/yes/on): CLI and automation runs preview unless they pass --live."""
    value = (env if env is not None else os.environ).get(ENV_DEFAULT, "")
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class PreviewStep:
    n: int
    tool: str
    verb: str
    target: str = ""  # what it acts on (button label, field, element id)
    text: str = ""  # text it would type
    keys: str = ""  # keys it would press
    point: tuple[int, int] | None = None  # screen pixel where a click/type would land (HUD preview)
    box: tuple[int, int, int, int] | None = None  # x, y, w, h of the element on screen
    confirm: str = ""  # the safety gate would ask the user first (#1379): why
    note: str = ""  # e.g. why a part of the goal could not be planned from this screen

    def describe(self) -> str:
        what = self.verb.replace("_", " ")
        if self.keys:
            what += f" {self.keys}"
        if self.target:
            what += f" '{self.target[:60]}'"
        if self.text:
            shown = self.text if len(self.text) <= 40 else self.text[:39] + "…"
            what += f" typing '{shown}'"
        if self.point is not None:
            what += f" at ({self.point[0]}, {self.point[1]})"
        if self.confirm:
            what += f" [would ask you first: {self.confirm}]"
        if self.note:
            what += f" ({self.note})"
        return what


@dataclass
class PreviewPlan:
    goal: str = ""
    steps: list[PreviewStep] = field(default_factory=list)

    def add(self, tool: str, verb: str, **details: Any) -> PreviewStep:
        step = PreviewStep(len(self.steps) + 1, tool, verb, **details)
        self.steps.append(step)
        return step

    def describe(self) -> str:
        if not self.steps:
            return "dry run: no acting step was planned"
        return "\n".join(f"{s.n}. {s.describe()}" for s in self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {"goal": self.goal, "steps": [asdict(s) for s in self.steps]}

    def card(self) -> dict[str, Any]:
        """The next_step card the app shows: the planned steps and Run live / Cancel. A button sends its label as the
        user's message, so Run live is the user's own go-ahead."""
        from alice.i18n import _

        lines = [f"{s.n}. {s.describe()}" for s in self.steps] or [_("No acting step was planned.")]
        return {"kind": "next_step", "recap": _("Preview, nothing was done:") + "\n" + "\n".join(lines),
                "question": _("Run these steps for real?"), "options": [_("Run live"), _("Cancel")]}


def plan_of(ctx: Any) -> PreviewPlan:
    """The context's preview plan (created on first use)."""
    state = getattr(ctx, "state", None)
    if not isinstance(state, dict):
        return PreviewPlan()
    plan = state.get(PLAN_KEY)
    if not isinstance(plan, PreviewPlan):
        plan = state[PLAN_KEY] = PreviewPlan()
    return plan


def go_ahead(ctx: Any, said: str) -> bool:
    """The user pressed Run live (or wrote it) under this chat's plan: its next turn acts, and the one after previews again."""
    from alice.i18n import _
    from alice.modes.policy import TURN_KEY

    state = getattr(ctx, "state", None)
    if not active(ctx) or not isinstance(state, dict) or not isinstance(state.get(PLAN_KEY), PreviewPlan):
        return False
    if said.strip().casefold() not in ("run live", _("Run live").casefold()):
        return False
    state.pop(PLAN_KEY)
    state[TURN_KEY] = "drive"
    return True


def start_plan(ctx: Any, goal: str) -> PreviewPlan:
    plan = PreviewPlan(goal)
    state = getattr(ctx, "state", None)
    if isinstance(state, dict):
        state[PLAN_KEY] = plan
    return plan


class DryRunExecutor:
    """The no-op executor at the tool boundary: records the step, previews it on the HUD, sends nothing."""

    def __init__(self, plan: PreviewPlan, hud: bool = True):
        self.plan = plan
        self.hud = hud

    def record(self, tool: str, verb: str, **details: Any) -> PreviewStep:
        details = {k: v for k, v in details.items() if v not in (None, "")}
        step = self.plan.add(tool, verb, **details)
        if self.hud:
            preview_on_hud(step)
        return step


def preview_on_hud(step: PreviewStep) -> bool:
    """The cursor preview where the step would land, or the element's frame; no click, no wait. The HUD is off by
    default: it is started for the preview, as for Guide (#1557); where it can't run, the plan still lists the step."""
    from alice.hud import ondemand, views

    if ondemand.ensure():
        return False

    label = f"{step.n}. {step.verb.replace('_', ' ')}"
    if step.box is not None:
        x, y, w, h = step.box
        return views.page_target(x, y, w, h, label, ttl=views.SHOW_TTL)
    if step.point is not None:
        action = "type" if step.verb in ("type", "type_text", "set_text") else step.verb
        return views.click_target(step.point[0], step.point[1], action)
    return False


def intercept(ctx: Any, tool: str, verb: str, **details: Any) -> str | None:
    """In dry run, record an acting verb instead of doing it and return the tool's answer; else None (go on).
    Call it right before the first OS / browser input, after Guide mode's guard. Outside a dry run, "ask before each
    step" (#1560) asks here too: a skipped step's text is returned the same way."""
    if not active(ctx) or not acting(verb):
        from alice.modes import step_confirm

        return step_confirm.gate(ctx, tool, verb, **details)
    step = DryRunExecutor(plan_of(ctx)).record(tool, verb, **details)
    return f"DRY RUN (preview mode): nothing was sent. Step {step.n} would be: {step.describe()}"


class RecordingObserver:
    """Wraps a reflex observer for a dry run: the screen is read as usual, an action is recorded, not done.

    The safety gate still runs on every step; when it would ask the user, the step is marked instead of asking
    (nothing happens, so there is nothing to confirm)."""

    def __init__(self, inner: Any, plan: PreviewPlan, hud: bool = True):
        self._inner = inner
        self._executor = DryRunExecutor(plan, hud)
        self.pending_confirm = ""

    def __getattr__(self, name: str) -> Any:
        if name in self._ACTS:
            raise RuntimeError(f"preview mode: '{name}' would act and is not run")
        return getattr(self._inner, name)

    # What an observer can do to the screen besides act(), click_at() and drag_at(). Passed on to the real one, a
    # preview would really do it: drag_at was, and a "draw a rectangle" in Preview moved the user's mouse.
    _ACTS = frozenset({"act_escalated", "click", "type", "scroll", "back", "press_enter"})

    def screen(self, *a: Any, **kw: Any) -> Any:
        return self._inner.screen(*a, **kw)

    def ask_confirm(self, summary: str, seconds: float, target: dict[str, Any] | None = None) -> str:
        self.pending_confirm = summary
        return "now"

    def act(self, action: str, item: Any = None, text: str = "", keys: str = "", drop: Any = None) -> None:
        point = None
        point_of = getattr(self._inner, "_point", None)
        if item is not None and callable(point_of):
            try:
                point = tuple(point_of(item))
            except (ValueError, TypeError, AttributeError):
                point = None
        target = getattr(item, "label", "") if item is not None else ""
        if drop is not None:
            target = f"{target} -> {getattr(drop, 'label', '')}"
        self._executor.record("reflex", action, target=target, text=text, keys=keys, point=point,
                              confirm=self.pending_confirm)
        self.pending_confirm = ""

    def click_at(self, fx: float, fy: float, *a: Any, **kw: Any) -> None:
        self._executor.record("reflex", "click_at", target=f"{fx:.2f}, {fy:.2f} of the window")

    def drag_at(self, fx: float, fy: float, tx: float, ty: float, *a: Any, **kw: Any) -> None:
        self._executor.record("reflex", "drag", target=f"{fx:.2f}, {fy:.2f} -> {tx:.2f}, {ty:.2f} of the window")


def preview_reflex(agent: Any, observer: RecordingObserver, plan: PreviewPlan, goal: str, parts: list[str],
                   inputs: dict[str, str] | None = None, notes: Any = "", **extra: Any) -> PreviewPlan:
    """Plan each part of the goal with one decision on the current screen, recording instead of acting. The screen
    does not change in a dry run, so a later part whose target only appears after an earlier step is planned from
    the same screen: the preview says what ALICE would do first, not a promise for every screen after it."""
    agent.obs = observer
    agent.confirm = observer.ask_confirm  # the gate marks the step; nothing is asked, nothing is done
    agent.plan = None  # the parts are already split
    agent.settle = 0.0  # nothing was done, so there is nothing to wait for
    for part in parts or [goal]:
        before = len(plan.steps)
        res = agent.run(part, max_steps=1, inputs=inputs, notes=notes, **extra)
        if len(plan.steps) == before:
            why = str(getattr(res, "reason", "") or getattr(res, "status", ""))[:160]
            plan.add("reflex", "next", target=part, note=f"not planned from this screen: {why}")
        extra = {}  # text / keys / press_first belong to the first part only
    return plan
