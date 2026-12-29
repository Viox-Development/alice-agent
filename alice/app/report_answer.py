"""POST /api/report: an answer the person reported (alice/account/reports.py).

It goes to the account server this computer is signed in to, whose owner reads it. Without one, or when that server
is too old to know the route, it stays in ~/.alice/reports.jsonl here, and the page says that nobody got it.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from alice.account import client as cl
from alice.account import reports
from alice.config import alice_home
from alice.i18n import _

LOCAL_MOST = 1_000_000  # bytes; then the file starts again and one older copy stays


def _keep(reason: str, note: str, answer: str) -> dict[str, Any]:
    path = alice_home() / "reports.jsonl"
    row = {"at": datetime.now().isoformat(timespec="seconds"), "reason": reason, "note": note, "answer": answer}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOCAL_MOST:
            path.replace(path.with_suffix(".jsonl.1"))
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        return {"ok": False, "error": _("The report wasn't sent, and it couldn't be saved here either: {error}", error=e)}
    return {"ok": True, "sent": False, "saved": str(path)}


def take(account: cl.AccountClient | None, data: dict[str, Any]) -> dict[str, Any]:
    """account: the signed-in client (AccountPanel.client()), or None."""
    try:
        reason, note, answer = reports.clean(data)
    except ValueError:
        return {"ok": False, "error": _("Choose a reason.")}
    if account is not None:
        try:
            account.report(reason, note, answer)
            return {"ok": True, "sent": True}
        except cl.AccountClientError as e:
            if e.status not in (403, 404):  # no such route, or this computer isn't let in yet: kept below
                return {"ok": False, "error": _("The report wasn't sent: {error}", error=_(str(e)))}
    return _keep(reason, note, answer)
