"""Bounded retry, stuck detection and the fallback recovery ladder (issue #1364).

When an action fails silently, a planner left to itself proposes the same action again and again until the step
limit (`12 x 12 x 12 ...`). The screen agent already refuses the same action on the same screen more than
`LOOP_MAX` times; this module decides what to do *instead* of repeating, deterministically, with at most two
escalations per step:

1. ``reread``   re-read the screen / element (a stale target, a selection or value left over from before);
2. ``escalate`` deliver the same intent another way: UIA ``Invoke`` -> a real click; ``set_text`` -> click the field,
                select all, type on the keyboard (only where the execution mode lets the keyboard be used);
3. ``consult``  hand the exact failure evidence (the unverified reason, what changed on screen) to System Two;
4. ``stop``     stop cleanly with ``stuck`` / ``needs_help`` and say what failed and where.

An action the execution mode refused (Guide mode, Background mode's no-focus-stealing rule) is never retried, not
even once: the ladder goes straight to ``stop`` with a ``refused`` status so the caller can ask to switch modes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class FailureKind(str, Enum):
    UNVERIFIED = "unverified"  # the input was delivered, nothing confirms it landed
    FAILED = "failed"  # the action raised, or the read-back contradicts what was asked
    NO_EFFECT = "no_effect"  # the screen did not change at all
    DIRTY_STATE = "dirty_state"  # the field holds old text next to the new one ('9912*34=')
    STALE_TARGET = "stale_target"  # the observed process / window / page is gone (#1363)
    OFF_TARGET = "off_target_window"  # another window had the focus (#1363)
    MODE_REFUSED = "mode_refused"  # the execution mode forbids this action: never retry


MODE_REFUSAL_KINDS = frozenset({"guide_mode_refusal", "mode_refusal", "background_mode_refusal"})
MAX_ESCALATIONS = 2


def classify(error: Any = None, outcome: Any = None, *, changed: bool | None = None, expected: str = "",
             read_back: str | None = None) -> FailureKind | None:
    """The failure kind of an action from its exception and/or its verification outcome; None when it worked."""
    if error is not None:
        kind = str(getattr(error, "kind", "") or "")
        text = str(error)
        if kind in MODE_REFUSAL_KINDS or any(text.startswith(k) for k in MODE_REFUSAL_KINDS):
            return FailureKind.MODE_REFUSED
        # after a takeover the user let go (#1538): the screen may not be what the step was chosen on, look again
        if kind in ("stale_target", "user_resumed") or text.startswith(("stale_target", "user_resumed")):
            return FailureKind.STALE_TARGET
        if kind == "off_target_window" or text.startswith("off_target_window"):
            return FailureKind.OFF_TARGET
        return FailureKind.FAILED
    status = str(getattr(outcome, "status", "") or "")
    if status == "verified":
        return None
    if expected and read_back and read_back.strip() != expected.strip() and read_back.strip().endswith(expected.strip()):
        return FailureKind.DIRTY_STATE  # the new text landed after text that was already there
    if status == "failed":
        return FailureKind.FAILED
    if status == "unverified":
        return FailureKind.UNVERIFIED
    if changed is False:
        return FailureKind.NO_EFFECT
    return None


@dataclass(frozen=True)
class RecoveryStep:
    rung: str  # reread | escalate | consult | stop
    reason: str
    status: str = ""  # for stop: the result status to report (needs_help / refused)

    @property
    def stop(self) -> bool:
        return self.rung == "stop"


@dataclass
class RecoveryLadder:
    """Per-step recovery decisions. `key` names the failed move (screen signature + action + target)."""

    max_escalations: int = MAX_ESCALATIONS
    can_escalate: bool = True  # the mode lets ALICE use the keyboard / real mouse as a fallback
    can_consult: bool = True
    _rungs: dict[Any, int] = field(default_factory=dict)
    history: list[tuple[Any, str, str]] = field(default_factory=list)

    def next(self, key: Any, kind: FailureKind, evidence: str = "") -> RecoveryStep:
        """The next rung for a failed move; every call for the same move climbs one rung."""
        if kind is FailureKind.MODE_REFUSED:
            step = RecoveryStep("stop", f"the execution mode refused this action ({evidence}); it is not retried - "
                                        "ask the user to switch modes", "refused")
            self.history.append((key, kind.value, step.rung))
            return step
        rung = self._rungs.get(key, 0) + 1
        self._rungs[key] = rung
        ladder = self._ladder(kind)
        name = ladder[min(rung, len(ladder)) - 1]
        if rung > self.max_escalations + 1:
            name = "stop"
        reason = {"reread": "read the screen and the element again before acting",
                  "escalate": "deliver the same input another way",
                  "consult": "ask System Two with the exact failure evidence",
                  "stop": "the recovery ladder is exhausted"}[name]
        step = RecoveryStep(name, f"{reason}: {kind.value}" + (f" ({evidence})" if evidence else ""),
                            "needs_help" if name == "stop" else "")
        self.history.append((key, kind.value, step.rung))
        return step

    def _ladder(self, kind: FailureKind) -> list[str]:
        if kind in (FailureKind.STALE_TARGET, FailureKind.OFF_TARGET):
            return ["reread", "stop"]  # the world moved: read it again once; twice means it keeps moving
        rungs = []
        if kind is FailureKind.DIRTY_STATE:
            rungs.append("escalate" if self.can_escalate else "reread")
        else:
            rungs.append("reread")
            if self.can_escalate:
                rungs.append("escalate")
        if self.can_consult:
            rungs.append("consult")
        rungs.append("stop")
        return rungs

    def rung_of(self, key: Any) -> int:
        return self._rungs.get(key, 0)

    def reset(self, key: Any) -> None:
        """The move worked after all (verified): its ladder starts over."""
        self._rungs.pop(key, None)


def stuck_report(goal: str, window: str, action: str, target: str, kind: FailureKind, evidence: str) -> str:
    """What failed and where, for the user and for System Two."""
    where = f" in '{window[:60]}'" if window else ""
    on = f" on {target}" if target else ""
    return f"stuck{where}: {action}{on} did not work ({kind.value}: {evidence}) while working on '{goal[:80]}'"
