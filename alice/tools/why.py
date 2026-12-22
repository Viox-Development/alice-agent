"""What kind of failure a step on the screen was, in one word for the log.

"It did not work" has many causes, and logs/tools.log only had the sentence the model got. `why` stands beside it: the wrong
thing was at the point, another window was there, it came too early, nothing confirmed it, the user took the mouse. A tool
says it itself where it knows (`Failed`); the rest is read from the kind of the exception and from the fixed marks in the
results. No name of a window, no text of a field and no word of the user is ever part of it.
"""

from __future__ import annotations

import re
from typing import Any

from alice.tools.base import ToolError

WRONG_TARGET = "wrong_target"  # something else is at the point
WRONG_WINDOW = "wrong_window"  # another window is there, or has the keyboard
CHANGED = "screen_changed"  # the place looks different from the picture the step was chosen on
TOO_EARLY = "too_early"  # what had to be there first did not come
WRONG_FIELD = "wrong_field"  # no field, or another one, has the keyboard
NOT_TYPED = "not_typed"  # the text did not get into the field
NOT_CONFIRMED = "not_confirmed"  # sent, and nothing showed that it did something
UNCLEAR = "unclear"  # sent, and it can't be told: something there moves by itself
USER = "user_stepped_in"
SPOKE = "user_said_else"
STOPPED = "stopped"
SAFETY = "needs_a_yes"  # sending, paying, deleting: the user did not say yes
NOT_ALLOWED = "not_allowed"  # the mode, a setting, an app that is kept from her, a window of the administrator's
OWN_WINDOW = "own_window"
CORNER = "emergency_corner"
BAD_CALL = "bad_call"  # the model's call makes no sense; nothing was sent
ERROR = "error"


class Failed(ToolError):
    """A step that was not sent, or did not do what it was for, by a cause that is known."""

    def __init__(self, text: str, why: str):
        super().__init__(text)
        self.why = why


_BY_KIND = {"stale_target": CHANGED, "off_target_window": WRONG_WINDOW, "user_takeover": USER, "user_resumed": USER,
            "drive_not_allowed": NOT_ALLOWED, "guide_mode_refusal": NOT_ALLOWED, "background_mode_refusal": NOT_ALLOWED}
_BY_CLASS = {"UserSpoke": SPOKE, "JobStopped": STOPPED}
# In the results and refusals, in the order in which they count
_BY_WORDS = tuple((re.compile(rx), why) for rx, why in (
    (r"emergency stop", CORNER), (r"the user stopped ALICE|after the user took over and then stopped", STOPPED),
    (r"the user said something else|asked for something else", SPOKE), (r"^user_(takeover|resumed)", USER),
    (r"safety gate|approval needed", SAFETY), (r"ALICE's own (window|bar)", OWN_WINDOW),
    (r"keeps from ALICE|runs as administrator|mode_refusal|^drive_not_allowed|SKIPPED", NOT_ALLOWED),
    (r"NOT TYPED", NOT_TYPED), (r"of the window, not what you named|nothing with the name you gave|several things have that name", WRONG_TARGET),
    (r"^step \d+: |is outside the picture|^at is one point|^steps is a list|^at most \d+ steps", BAD_CALL),
    (r"NOT CONFIRMED|\(unverified\)|no new window appeared", NOT_CONFIRMED), (r"RESULT: UNCLEAR", UNCLEAR),
    (r"What is at that point is called", WRONG_TARGET)))


def of_error(e: BaseException) -> str:
    known = getattr(e, "why", "") or _BY_CLASS.get(type(e).__name__) or _BY_KIND.get(str(getattr(e, "kind", "") or ""))
    return str(known or of_text(str(e)) or ERROR)


def of_text(text: str) -> str:
    """"" when nothing in it says that something went wrong."""
    return next((why for rx, why in _BY_WORDS if rx.search(text or "")), "")


def of(result: Any) -> str:
    """The word for a tool's result; "" when it did what it was for, as far as that is known."""
    return getattr(result, "why", "") or of_text(result.text or "") or (ERROR if result.is_error else "")


# ------------------------------------------------------------------ what a log may hold
SECRET = "secret_typed"  # ctx.state: this call typed, or was to type, into a password field
KEPT_OUT = "(not logged: a password field)"


def loggable(args: dict[str, Any], state: Any) -> dict[str, Any]:
    """A call's arguments for a log. Of one that types into a password field nothing the model wrote is kept: the password
    stands in the text, and as easily in the goal."""
    if not (isinstance(state, dict) and state.get(SECRET)):
        return args
    return {k: v if isinstance(v, (int, float, bool)) else KEPT_OUT for k, v in args.items()}
