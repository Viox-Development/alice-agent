"""When a stopped ALICE on the web has something to do again.

A person's ALICE is stopped while nobody is there (webapps.py), so her tasks, schedules and feeds would never run. Before
that she says one number, the time of the next thing (alice/core/due.py), and the account server starts her again then.
She runs what her person and their models tell her to, so the number is only a wish: note() bounds it, and how often and
into which places she is started is webapps' own affair.
"""

from __future__ import annotations

from typing import Any

from alice.account import store

FAR = 366 * 24 * 3600.0  # nothing is planned further ahead
APART = 900.0  # from one start for a plan to the next, at least
RETRY = 900.0  # when a start came to nothing


def bounded(due: Any, now: float) -> float | None:
    """A time to come, or None: "now" for one that has passed."""
    if type(due) not in (int, float) or not due < now + FAR:  # NaN isn't below anything
        return None
    return float(due) if due > now else now  # a whole number may be too long for a float


class Plans:
    def __init__(self, accounts: store.AccountStore):
        self.store = accounts

    def note(self, account: str, due: float | None) -> None:
        """What she said last counts."""
        old = self.store._row("SELECT due FROM web_plans WHERE account = ?", (account,))
        if (old[0] if old else None) == due:
            return
        with self.store._tx() as db:
            db.execute("INSERT INTO web_plans (account, due) SELECT id, ? FROM accounts WHERE id = ?"
                       " ON CONFLICT (account) DO UPDATE SET due = excluded.due", (due, account))

    def ready(self) -> list[str]:
        """The accounts whose time has come, the longest waiting first."""
        now = self.store._clock()
        return [r[0] for r in self.store._rows("SELECT account FROM web_plans WHERE due <= ? AND woken <= ? ORDER BY due LIMIT 50",
                                               (now, now - APART))]

    def woken(self, account: str) -> None:
        """She is being started for it now; if that comes to nothing, once more later."""
        now = self.store._clock()
        with self.store._tx() as db:
            db.execute("UPDATE web_plans SET woken = ?, due = ? WHERE account = ?", (now, now + RETRY, account))
