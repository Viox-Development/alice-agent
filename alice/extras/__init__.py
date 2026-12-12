"""Small but nice additions: voice notes, morning brief, weekly computer report, media and shutdown timer."""

from __future__ import annotations


def parse_hhmm(at: str) -> tuple[int, int]:
    """'20:30' -> (20, 30). ValueError with a user-facing message for anything else ('25:00', '8:x', '20')."""
    from alice.i18n import _

    s = str(at).strip()
    try:
        h, m = (int(x) for x in s.split(":"))
    except ValueError as e:
        raise ValueError(_("the time must be HH:MM (given: {value})", value=s)) from e
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(_("invalid time: {value}", value=s))
    return h, m
