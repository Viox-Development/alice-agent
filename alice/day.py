"""What matters today, gathered once: the morning card, the spoken welcome, the scheduled brief and KAIROS all read this.

There were three summaries, each with its own idea of the day: the scheduled one knew the calendar and not Focus, the
welcome knew the mail and not Focus, the card knew Focus and neither of the others. The order is decided here, not by a
model: first what waits for the user, then what is due, then what is ready for a look, then what stopped."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

MOST = 3
RECENT = 14 * 86400  # a task nobody touched for longer is not what today is about, unless it has a date

# What the model reads (English, never translated); the user's own words for it are in work.task_status.
PHASE = {
    "needs_approval": "waits for the user's approval", "needs_answer": "waits for the user's answer",
    "quiet": "running, but silent for a while", "working": "working", "done": "marked done by the user",
    "limit_wait": "waits for its usage limit, goes on by itself", "waiting": "waits for someone else",
    "finished": "finished, the user hasn't closed it", "stopped": "stopped before the end", "unknown": "ended, how is not known",
}
YOURS = {"needs_approval": "approve or refuse", "needs_answer": "answer its question", "finished": "look at it and mark it done",
         "stopped": "continue it or drop it", "unknown": "look at it"}


def due_day(text: Any) -> str:
    """The YYYY-MM-DD a due date starts with, "" when it is something else."""
    head = str(text or "").strip()[:10]
    try:
        datetime.strptime(head, "%Y-%m-%d")
    except ValueError:
        return ""
    return head


def phase_text(t: dict[str, Any]) -> str:
    """Where a task stands, for the model."""
    phase = str(t.get("phase") or "")
    text = PHASE.get(phase, phase or str(t.get("state") or ""))
    if phase == "waiting" and t.get("waiting_on"):
        text = f"waits for {t['waiting_on']}"
    if phase == "finished" and t.get("done_note"):
        text += f" (proof: {t['done_note']})"
    if phase == "stopped" and t.get("outcome"):
        text += f" ({t['outcome']})"
    return text + (f", due {t['due']}" if t.get("due") else "")


def tasks(now: float | None = None) -> list[dict[str, Any]]:
    """The open tasks as the files tell them, for a process that isn't the app (the core): one written to in the last
    minutes may still be running, which only the app knows."""
    from alice import session, work

    now = now or time.time()
    out = []
    for t in work.list_tasks(session.load_meta(), set(), session.sessions_dir()):
        if now - float(t.get("updated") or 0) < 300 and not t.get("outcome"):
            t["state"] = "running"
        out.append(work.task_status(t, now=now))
    return out


def priorities(rows: list[dict[str, Any]], now: float | None = None, most: int = MOST) -> list[dict[str, Any]]:
    """At most three tasks for today, the most pressing first. Work that goes on by itself is no one's priority."""
    now = now or time.time()
    today = time.strftime("%Y-%m-%d", time.localtime(now))

    def rank(t: dict[str, Any]) -> int | None:
        phase, due = t.get("phase"), due_day(t.get("due"))
        if phase == "done":
            return None
        if phase in ("needs_approval", "needs_answer"):
            return 0
        if due and due <= today:
            return 1
        if now - float(t.get("updated") or now) > RECENT:
            return None
        return {"finished": 2, "stopped": 3, "quiet": 3}.get(str(phase))

    ranked = [(r, t) for t in rows if (r := rank(t)) is not None]
    ranked.sort(key=lambda x: (x[0], due_day(x[1].get("due")) or "9", -float(x[1].get("updated") or 0)))
    return [t for _r, t in ranked[:most]]


def for_model(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Each priority as the state, the user's step and what ALICE did."""
    out = []
    for t in rows:
        row = {"title": str(t.get("title") or ""), "state": phase_text(t), "users_step": YOURS.get(str(t.get("phase")), ""),
               "alice_did": str(t.get("done_note") or t.get("summary") or "")[:240]}
        out.append({k: v for k, v in row.items() if v})
    return out


def for_user(rows: list[dict[str, Any]]) -> list[str]:
    """One line each, in the interface language."""
    from alice.i18n import _

    return [str(t.get("title") or _("(untitled)")) + (f": {t['reason']}" if t.get("reason") else "") for t in rows]


def safe_priorities(now: float | None = None) -> list[dict[str, Any]]:
    """priorities() of the saved tasks; [] when they can't be read (a summary goes on without them)."""
    try:
        return priorities(tasks(now), now)
    except Exception:  # noqa: BLE001 - one source of several
        return []
