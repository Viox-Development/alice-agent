"""Post-action state verification contract (issue #1362).

Every mutating desktop / browser / pixel action must say what it knows, not what it hoped:

- ``verified``:   observable state proves the action took effect (UIA ValuePattern read-back, DOM ``.value``,
                  UIA state/selection toggle, window/URL change or a visual dirty-region delta).
- ``unverified``: the input was delivered, but nothing observable confirms it landed (the target app silently
                  dropped the type/click, the value stayed empty/unchanged, or the state could not be read).
- ``failed``:     the action itself raised, or the observed state contradicts what was asked.

An ``unverified`` (or ``failed``) final mutating step must never be reported as ``done``: ``ScreenAgent`` and
``ReflexLoop`` gate their ``done`` verdict on the outcome of the last mutating action.

This module has no heavy imports and never touches the screen itself; it only judges the evidence passed in, so it
is safe to use from tests and from every tool.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Status = Literal["verified", "unverified", "failed"]

# Actions that change something in the target app (they need post-action verification). ``wait`` and scrolling are
# navigation/timing, not state changes the ``done`` gate depends on.
MUTATING_ACTIONS = frozenset({
    "click", "double_click", "right_click", "middle_click", "toggle", "expand", "collapse", "select",
    "set_text", "type", "type_text", "type_keys", "press", "press_key", "press_keys", "key", "hold_key",
    "drag", "drag_at", "drag_unlisted", "draw_across", "click_at", "click_unlisted", "fill", "submit",
    "press_enter", "back",
})
# Mutating actions whose outcome the reflex ``done`` verdict depends on. Scrolling and going back only move the
# view: reaching the bottom of a page changes nothing and still means the scroll goal is done.
GATE_ACTIONS = frozenset(MUTATING_ACTIONS - {"scroll", "scroll_down", "scroll_up", "back", "press_enter"})


def is_mutating(action: str) -> bool:
    """Does this action change the target app's state (so it must be verified)?"""
    a = (action or "").strip().lower()
    return a in MUTATING_ACTIONS or a.startswith(("click_", "type_"))


def needs_gate(action: str) -> bool:
    """Does the reflex ``done`` verdict depend on this action being verified? Always False with
    ``[computer_use] verify_outcomes = false`` (#1383): no post-action check, ``done`` as before #1362."""
    from alice.feature_flags import enabled

    if not enabled("verify_outcomes"):
        return False
    a = (action or "").strip().lower()
    return a in GATE_ACTIONS or a.startswith(("click_", "type_"))


@dataclass(frozen=True)
class ActionOutcome:
    """The result of verifying one mutating action: ``verified``, ``unverified`` or ``failed`` + the evidence."""

    status: Status
    evidence: str
    action: str = ""

    @property
    def verified(self) -> bool:
        return self.status == "verified"

    @property
    def unverified(self) -> bool:
        return self.status == "unverified"

    @property
    def failed(self) -> bool:
        return self.status == "failed"

    def to_dict(self) -> dict[str, str]:
        return {"status": self.status, "evidence": self.evidence, "action": self.action}

    def note(self) -> str:
        """One-line note for tool output / logs: empty when verified (nothing to warn the model about)."""
        if self.verified:
            return ""
        return f"{self.status}: {self.evidence}"


def verified(action: str, evidence: str) -> ActionOutcome:
    return ActionOutcome("verified", evidence or f"{action} took effect", action)


def unverified(action: str, evidence: str) -> ActionOutcome:
    return ActionOutcome("unverified", evidence or f"{action} could not be confirmed", action)


def failed(action: str, evidence: str) -> ActionOutcome:
    return ActionOutcome("failed", evidence or f"{action} failed", action)


def _short(value: Any, n: int = 60) -> str:
    s = "None" if value is None else str(value)
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 3] + "..."


def verify_text(
    action: str,
    *,
    expected: str | None,
    read_back: str | None,
    before: str | None = None,
    mode: str = "replace",
    field: str = "",
    error: Any = None,
) -> ActionOutcome:
    """Judge a text action (``set_text`` / ``type`` / DOM fill) from the value read back.

    ``mode="replace"``: the field should hold ``expected`` (UIA ValuePattern / DOM ``.value`` read-back).
    ``mode="insert"``: the text should have been added to the field (value changed and contains ``expected``).
    A value that could not be read back (``None``), is empty or is unchanged is ``unverified``, never ``verified``.
    """
    where = f" of {field}" if field else ""
    if error is not None:
        return failed(action, f"{action} raised: {_short(error, 120)}")
    if read_back is None:
        return unverified(action, f"could not read back the value{where} after {action}; nothing confirms the text landed")
    got = read_back.strip()
    exp = (expected or "").strip()
    if mode == "insert":
        base = None if before is None else before.strip()
        if exp:
            if exp in got and (base is None or got != base):
                return verified(action, f"value{where} read back after {action}: '{_short(got)}' contains '{_short(exp, 40)}'")
            if base is not None and got == base:
                return unverified(action, f"the value{where} did not change after {action} (still '{_short(got)}')")
            if not got:
                return unverified(action, f"the field{where} is empty after {action}; '{_short(exp, 40)}' did not land")
            return unverified(action, f"typed text '{_short(exp, 40)}' not found in the field{where} after {action} "
                                       f"(reads '{_short(got)}')")
        if base is not None and got == base:
            return unverified(action, f"the value{where} did not change after {action}")
        return verified(action, f"value{where} changed after {action}: '{_short(got)}'")
    # replace mode (set_text / fill): the field must now hold exactly the requested text
    if got == exp:
        return verified(action, f"value{where} read back after {action}: '{_short(got)}'")
    if not got and exp:
        return unverified(action, f"the field{where} is empty after {action}; '{_short(exp, 40)}' did not land")
    return unverified(action, f"the field{where} shows '{_short(got)}' after {action}, expected '{_short(exp, 60)}'")


def verify_change(action: str, *, before: Any, after: Any, what: str = "state", error: Any = None) -> ActionOutcome:
    """Judge an action from a before/after snapshot of observable state (UIA state, selection, window, URL...)."""
    if error is not None:
        return failed(action, f"{action} raised: {_short(error, 120)}")
    if before is None or after is None:
        return unverified(action, f"could not read the {what} before and after {action}")
    if before == after:
        return unverified(action, f"{what} did not change after {action} (still {_short(before)})")
    return verified(action, f"{what} changed after {action}: {_short(before)} -> {_short(after)}")


def verify_visual(action: str, before: Any = None, after: Any = None, *, changed: bool | None = None,
                  error: Any = None) -> ActionOutcome:
    """Judge an action from the visual dirty-region delta (screenshot before / after).

    ``changed`` can be passed directly when the caller already compared the images (or a mock says so)."""
    if error is not None:
        return failed(action, f"{action} raised: {_short(error, 120)}")
    if changed is None:
        if before is None or after is None:
            return unverified(action, f"no screen capture before and after {action}; nothing confirms it took effect")
        try:
            from alice.reflex.perceive import image_changed

            changed = bool(image_changed(before, after))
        except Exception as e:  # noqa: BLE001 - unreadable images: not verified
            return unverified(action, f"could not compare the screen before and after {action}: {_short(e)}")
    from alice.modes import own

    own.verdict(changed)  # an app that shows nothing gets ALICE's next input another way
    if changed:
        return verified(action, f"the screen changed after {action}")
    return unverified(action, f"the screen did not change after {action}")


def verify_action_outcome(
    action: str,
    *,
    expected: str | None = None,
    read_back: str | None = None,
    before: Any = None,
    after: Any = None,
    visual: Any = None,
    visual_changed: bool | None = None,
    mode: str = "replace",
    what: str = "state",
    field: str = "",
    error: Any = None,
) -> ActionOutcome:
    """Single entry point: build the ``ActionOutcome`` of a mutating action from whatever evidence the caller has.

    Priority: an error -> ``failed``; a text read-back (``read_back`` or ``expected``) -> ``verify_text``; a state
    before/after (``before``/``after``) -> ``verify_change``; a visual delta (``visual`` = (before_img, after_img) or a
    bool, or ``visual_changed``) -> ``verify_visual``; otherwise ``unverified`` (no evidence is never ``verified``).
    """
    if error is not None:
        return failed(action, f"{action} raised: {_short(error, 120)}")
    if read_back is not None or expected is not None:
        return verify_text(action, expected=expected, read_back=read_back, before=before if isinstance(before, str) else None,
                           mode=mode, field=field)
    if before is not None or after is not None:
        return verify_change(action, before=before, after=after, what=what)
    if isinstance(visual, tuple) and len(visual) == 2:
        return verify_visual(action, visual[0], visual[1], changed=visual_changed)
    if isinstance(visual, bool):
        return verify_visual(action, changed=visual)
    if visual_changed is not None:
        return verify_visual(action, changed=visual_changed)
    return unverified(action, f"no observable state was checked after {action}")


def outcome_line(outcome: ActionOutcome | None) -> str:
    """Line to append to a tool result so the model sees an unverified action (empty when verified/None)."""
    if outcome is None or outcome.verified:
        return ""
    return f"({outcome.status}) {outcome.evidence}"
