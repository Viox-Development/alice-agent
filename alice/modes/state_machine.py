"""Task lifecycle state machine and resumable checkpoints for computer-use / Background tasks (#1382).

A background session used to be marked Finished as soon as a turn ended normally, even when that turn only reported
progress or stopped to ask for confirmation (#1349). Here the states a computer-use task goes through are explicit:

    queued -> planning -> awaiting_confirmation -> acting -> verifying
           -> paused_user_takeover | handed_off | completed_verified | completed_unverified | stopped_killswitch | failed

Only the last five are terminal ("finished" for the session is only ever `completed_*`). A pause (waiting for the user's
confirmation, the user taking the mouse, a Background -> Drive handoff) is a non-terminal state that the session shows
as waiting for the user, never as finished.

A `Checkpoint` (goal, mode, completed steps, pending step, target epoch) is kept in the chat's tool state while a task is
paused, so asking again after the user confirms continues at the pending step instead of re-running the steps that were
already done.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class TaskLifecycleState(str, Enum):
    QUEUED = "queued"
    PLANNING = "planning"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    ACTING = "acting"
    VERIFYING = "verifying"
    PAUSED_USER_TAKEOVER = "paused_user_takeover"
    HANDED_OFF = "handed_off"
    COMPLETED_VERIFIED = "completed_verified"
    COMPLETED_UNVERIFIED = "completed_unverified"
    STOPPED_KILLSWITCH = "stopped_killswitch"
    FAILED = "failed"


S = TaskLifecycleState
TERMINAL = frozenset({S.COMPLETED_VERIFIED, S.COMPLETED_UNVERIFIED, S.STOPPED_KILLSWITCH, S.FAILED})
# Paused: the task is not over, the next move is the user's (confirm, give the mouse back, pick Drive/Guide).
PAUSED = frozenset({S.AWAITING_CONFIRMATION, S.PAUSED_USER_TAKEOVER, S.HANDED_OFF})
_ENDS = (S.STOPPED_KILLSWITCH, S.FAILED)  # reachable from any non-terminal state
TRANSITIONS: dict[TaskLifecycleState, frozenset[TaskLifecycleState]] = {
    S.QUEUED: frozenset({S.PLANNING, S.ACTING, *_ENDS}),
    S.PLANNING: frozenset({S.ACTING, S.AWAITING_CONFIRMATION, *_ENDS}),
    S.AWAITING_CONFIRMATION: frozenset({S.ACTING, S.PLANNING, S.HANDED_OFF, *_ENDS}),
    S.ACTING: frozenset({S.VERIFYING, S.ACTING, S.AWAITING_CONFIRMATION, S.PAUSED_USER_TAKEOVER, S.HANDED_OFF,
                         S.COMPLETED_UNVERIFIED, *_ENDS}),
    S.VERIFYING: frozenset({S.ACTING, S.PLANNING, S.AWAITING_CONFIRMATION, S.COMPLETED_VERIFIED,
                            S.COMPLETED_UNVERIFIED, S.PAUSED_USER_TAKEOVER, S.HANDED_OFF, *_ENDS}),
    S.PAUSED_USER_TAKEOVER: frozenset({S.ACTING, S.PLANNING, S.HANDED_OFF, *_ENDS}),
    S.HANDED_OFF: frozenset({S.ACTING, S.PLANNING, *_ENDS}),
    S.COMPLETED_VERIFIED: frozenset(),
    S.COMPLETED_UNVERIFIED: frozenset(),
    S.STOPPED_KILLSWITCH: frozenset(),
    S.FAILED: frozenset(),
}


class IllegalTransition(ValueError):
    """A move the lifecycle does not allow (out of a terminal state, or skipping straight to done)."""


def session_phase(state: TaskLifecycleState) -> str:
    """How the session shows a task in this state: never "finished" for a pause or a progress step."""
    if state in (S.COMPLETED_VERIFIED, S.COMPLETED_UNVERIFIED):
        return "finished"
    if state == S.STOPPED_KILLSWITCH:
        return "stopped"
    if state == S.FAILED:
        return "failed"
    if state == S.AWAITING_CONFIRMATION:
        return "awaiting_input"
    if state in PAUSED:
        return "paused"
    return "in_progress"


class Lifecycle:
    """One task's state, moved only along `TRANSITIONS`. `progress()` is what a progress reply does: nothing to the
    state, so it can never end the task."""

    def __init__(self, state: TaskLifecycleState = S.QUEUED):
        self.state = state
        self.history: list[tuple[float, str]] = [(time.time(), state.value)]

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    @property
    def phase(self) -> str:
        return session_phase(self.state)

    def can(self, new: TaskLifecycleState) -> bool:
        return new in TRANSITIONS[self.state]

    def to(self, new: TaskLifecycleState | str) -> TaskLifecycleState:
        new = S(new)
        if not self.can(new):
            raise IllegalTransition(f"{self.state.value} -> {new.value}")
        self.state = new
        self.history.append((time.time(), new.value))
        return new

    def progress(self) -> TaskLifecycleState:
        return self.state


# Reflex results as lifecycle states: where a reflex run left its task.
REFLEX_STATES: dict[str, TaskLifecycleState] = {
    "done": S.COMPLETED_VERIFIED,
    "steps_done": S.COMPLETED_UNVERIFIED,
    "clicked": S.COMPLETED_UNVERIFIED,
    "likely_done": S.COMPLETED_UNVERIFIED,
    "acted": S.COMPLETED_UNVERIFIED,
    "unverified": S.COMPLETED_UNVERIFIED,
    "needs_confirmation": S.AWAITING_CONFIRMATION,
    "needs_login": S.PAUSED_USER_TAKEOVER,  # signing in is the user's job; the task waits for them
    "aborted": S.STOPPED_KILLSWITCH,
}


def reflex_state(status: str) -> TaskLifecycleState:
    return REFLEX_STATES.get(status, S.FAILED)


@dataclass
class Checkpoint:
    """Where a paused task stands. `parts` is the whole plan; `completed_steps` the parts already done (never run
    again on resume); `pending_step` the index into `parts` to continue at."""

    goal: str
    mode: str = "drive"
    parts: list[str] = field(default_factory=list)
    completed_steps: list[str] = field(default_factory=list)
    pending_step: int = 0
    target_epoch: dict[str, Any] = field(default_factory=dict)
    state: str = S.AWAITING_CONFIRMATION.value
    reason: str = ""
    at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Checkpoint | None:
        if not isinstance(data, dict) or not str(data.get("goal") or "").strip():
            return None
        parts = [str(p) for p in data.get("parts") or [] if str(p).strip()]
        try:
            pending = int(data.get("pending_step") or 0)
            state = S(str(data.get("state") or S.AWAITING_CONFIRMATION.value)).value
        except (TypeError, ValueError):
            return None
        epoch = data.get("target_epoch")
        return cls(goal=str(data["goal"]), mode=str(data.get("mode") or "drive"), parts=parts,
                   completed_steps=[str(s) for s in data.get("completed_steps") or []],
                   pending_step=max(0, min(pending, len(parts))),
                   target_epoch=dict(epoch) if isinstance(epoch, dict) else {}, state=state,
                   reason=str(data.get("reason") or ""), at=float(data.get("at") or 0.0))

    @property
    def remaining(self) -> list[str]:
        return self.parts[self.pending_step:]

    def describe(self) -> str:
        total = len(self.parts)
        nxt = self.parts[self.pending_step] if self.pending_step < total else ""
        return (f"checkpoint kept ({self.state}): {len(self.completed_steps)}/{total} step(s) of the plan are done"
                + (f", next: {nxt}" if nxt else "")
                + ". Calling reflex again with the same goal continues at that step; the done steps are not repeated.")


CHECKPOINT_KEY = "task_checkpoint"


def _norm(goal: str) -> str:
    return " ".join(str(goal or "").split()).casefold()


def save_checkpoint(state: dict[str, Any] | None, cp: Checkpoint) -> None:
    if isinstance(state, dict):
        state[CHECKPOINT_KEY] = cp.to_dict()


def checkpoint(state: dict[str, Any] | None) -> Checkpoint | None:
    """The paused task kept in this chat's state, if any."""
    if not isinstance(state, dict):
        return None
    return Checkpoint.from_dict(state.get(CHECKPOINT_KEY) or {})


def resumable(state: dict[str, Any] | None, goal: str) -> Checkpoint | None:
    """The checkpoint to continue for this goal: same goal, still paused, steps left."""
    cp = checkpoint(state)
    if cp is None or _norm(cp.goal) != _norm(goal) or S(cp.state) not in PAUSED or not cp.remaining:
        return None
    return cp


def clear_checkpoint(state: dict[str, Any] | None) -> None:
    if isinstance(state, dict):
        state.pop(CHECKPOINT_KEY, None)


def waiting_for_user(state: dict[str, Any] | None, since: float = 0.0) -> bool:
    """Is a computer-use task in this chat paused on the user (confirmation, takeover, handoff)? With `since`, only a
    pause made from then on counts: a turn that moved on to something else does not keep showing an old pause."""
    cp = checkpoint(state)
    return cp is not None and S(cp.state) in PAUSED and cp.at >= since


def turn_outcome(*, halt_reason: str, cancelled: bool, detached: bool, todos: list[Any] | None, final: str,
                 state: dict[str, Any] | None = None, since: float = 0.0) -> str:
    """How a chat's turn ended, as the session list shows it. A turn that only reported progress or stopped for a
    confirmation is never "done" (#1349, #1382). `since`: when the turn started; a pause it made counts."""
    if halt_reason and not (halt_reason == "limit" and cancelled):  # "limit" would plan a resume after a Stop
        return halt_reason
    if cancelled:
        return "stopped"
    if waiting_for_user(state, since):
        return "needs_user"
    if detached:
        if any(isinstance(t, dict) and t.get("status") != "done" for t in todos or []):
            return "unfinished"
        if (final or "").strip().endswith("?"):
            return "needs_user"
    return "done"
