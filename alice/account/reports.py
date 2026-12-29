"""An answer of ALICE's that a person reported as offensive or wrong: what a report may hold.

Google Play asks for this of an app that shows what a model wrote. The person sees every field before it is sent
(static/parts.js); the account server keeps it for whoever runs it (`alice server reports`), and a computer whose
server can't take it keeps it in its own ~/.alice instead.
"""

from __future__ import annotations

from typing import Any

REASONS = ("offensive", "sexual", "dangerous", "wrong", "other")
MAX_NOTE = 1000
MAX_ANSWER = 16000  # static/parts.js cuts to the same, so what the person saw is what arrives
KEPT_EACH = 50  # reports of one account the server holds; the oldest goes
KEPT_FOR = 180 * 24 * 3600.0


def _text(value: Any, most: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.encode("utf-8", "replace").decode("utf-8")[:most]  # half a surrogate pair can't be stored


def clean(data: dict[str, Any]) -> tuple[str, str, str]:
    """(reason, note, answer) of a request's body; ValueError without a reason from the list. Nothing else is taken."""
    reason = data.get("reason")
    if reason not in REASONS:
        raise ValueError("Choose a reason.")
    return reason, _text(data.get("note"), MAX_NOTE).strip(), _text(data.get("answer"), MAX_ANSWER)
