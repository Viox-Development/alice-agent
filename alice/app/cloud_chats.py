"""Cloud chats on the desktop (#1050 step 11): the PC's window lists, opens and writes to the account's cloud chats
next to its own, and they work with this PC's ALICE doing none of the work.

The page asks its own server (/api/cloud/<op>, the desktop only, never the phone server); this module sends the
request on to the account server's signed cloud chat API (/v1/app/api/v1/<op>, alice/account/cloud_app.py) with this
PC's device keys and sign-in (alice/account/client.py AccountClient.app). The keys never reach the page. Only the
cloud API's own vocabulary goes through, with only its own fields: this is no general proxy to the account server.

A PC that isn't signed in to an account has no cloud chats: the list is empty and an open answers code no_account.
GET /api/cloud/status says which, without asking the server ({signed_in}).
"""
from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable, Iterator
from typing import Any

from alice.account import client as cl
from alice.account.cloud_app import SID_RX
from alice.i18n import _

# What the desktop may ask, and the fields each may carry (a subset of alice/account/cloud_app.py's vocabulary).
GET_OPS: dict[str, set[str]] = {"sessions": set(), "state": {"sid"}, "history": {"sid", "brief"}, "events": {"sid"},
                               "models": {"sid"}}
POST_OPS: dict[str, set[str]] = {"new": {"detached"}, "resume": {"id", "detached"}, "stop": {"sid"},
                                 "send": {"sid", "text", "client_message_id", "images", "files"},
                                 "upload": {"id", "name", "size", "offset", "data", "cancel"}, "session/delete": {"id"},
                                "model": {"sid", "ref"}, "here": {"time_zone"}}
STREAM_TIMEOUT = 90.0  # seconds without a byte before the stream counts as gone; the cloud sends ": ping" far sooner
MAX_LINE = 4 * 1024 * 1024  # one event of the stream (a whole answer in a stream_end)


class CloudError(Exception):
    """An answer for the page: status and body."""

    def __init__(self, status: int, error: str, code: str):
        super().__init__(error)
        self.status, self.body = status, {"ok": False, "error": error, "code": code}


def account_of(state: Any) -> Any:
    """The PC's signed-in AccountClient (shared with the gateway bridge), or None."""
    try:
        return state.account.client()
    except Exception:  # noqa: BLE001 - no device key or a broken account file: no cloud chats, nothing else breaks
        return None


def no_account() -> CloudError:
    return CloudError(409, _("Sign this PC in to your ALICE account to use cloud chats."), "no_account")


def _sid_ok(value: Any) -> bool:
    return isinstance(value, str) and SID_RX.fullmatch(value) is not None


def request_path(op: str, query: dict[str, str]) -> str:
    """The cloud API path of a GET, with only the fields that op takes; CloudError for anything else."""
    allowed = GET_OPS.get(op)
    if allowed is None:
        raise CloudError(404, _("Not found."), "not_found")
    fields: dict[str, str] = {}
    for key, value in query.items():
        if key not in allowed or not value:
            continue
        if key == "sid" and not _sid_ok(value):
            raise CloudError(400, _("That isn't a chat."), "bad_request")
        if key == "brief" and value not in ("0", "1"):
            continue
        fields[key] = value
    return op + ("?" + urllib.parse.urlencode(sorted(fields.items())) if fields else "")


def request_body(op: str, data: dict[str, Any]) -> dict[str, Any]:
    """The body of a POST, with only the fields that op takes; the cloud checks the values themselves."""
    allowed = POST_OPS.get(op)
    if allowed is None:
        raise CloudError(404, _("Not found."), "not_found")
    for key in () if op == "upload" else ("sid", "id"):  # an upload's id is a file's; the cloud checks it
        if key in data and data[key] not in ("", None) and not _sid_ok(data[key]):
            raise CloudError(400, _("That isn't a chat."), "bad_request")
    return {k: v for k, v in data.items() if k in allowed}


def _unreachable(e: Exception) -> CloudError:
    if isinstance(e, cl.AccountClientError) and e.status == 401:
        return CloudError(401, _("This PC's account sign-in ended; sign in again in Settings."), "signed_out")
    return CloudError(502, _("Can't reach your cloud ALICE right now."), "unreachable")


def call(account: Any, method: str, op: str, query: dict[str, str] | None = None,
         data: dict[str, Any] | None = None) -> tuple[int, Any]:
    """One request of the page: (status, answer). account: the PC's signed-in AccountClient, or None."""
    if method == "GET" and op == "status":  # is there an account to ask: no network call
        return 200, {"ok": True, "signed_in": account is not None, "state": str(getattr(account, "state", "") or "")}
    try:
        if method == "GET":
            if op == "events":
                raise CloudError(400, _("Use the event stream."), "bad_request")
            rest, body = request_path(op, query or {}), None
        else:
            rest, body = op, request_body(op, data or {})
        if account is None:
            if op == "sessions":
                return 200, []  # no account, no cloud chats: the list is just the PC's own
            raise no_account()
        try:
            status, answer = account.app(method, rest, body)
        except cl.AccountClientError as e:
            raise _unreachable(e) from None
    except CloudError as e:
        return e.status, e.body
    if op == "sessions" and status == 200:
        # Each row says it is a cloud chat, whatever the server wrote: the page opens it through here.
        rows = answer if isinstance(answer, list) else []
        return 200, [{**r, "host": "cloud"} for r in rows if isinstance(r, dict) and _sid_ok(r.get("id"))]
    if answer is None:
        return (status if status != 200 else 502), {"ok": False, "error": _("Can't reach your cloud ALICE right now."),
                                                     "code": "unreachable"}
    return status, answer


def events(account: Any, query: dict[str, str]) -> tuple[int, Any, Callable[[], Iterator[bytes]] | None]:
    """The chat's event stream: (200, None, lines) where lines() yields its lines as they come and closes the
    connection when it ends or is closed; or (status, error body, None)."""
    try:
        rest = request_path("events", query)
        if account is None:
            raise no_account()
        try:
            response = account.app_open("GET", rest, timeout=STREAM_TIMEOUT)
        except cl.AccountClientError as e:
            raise _unreachable(e) from None
    except CloudError as e:
        return e.status, e.body, None
    if response.status != 200:
        try:
            raw = response.read(64 * 1024)
        except OSError:
            raw = b""
        finally:
            response.close()
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {"ok": False, "error": _("Can't reach your cloud ALICE right now."), "code": "unreachable"}
        return response.status, body, None

    def lines() -> Iterator[bytes]:
        try:
            while True:
                line = response.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    return  # the stream ended, or an event too large to pass on whole: the page reconnects
                yield line
        except OSError:
            return
        finally:
            response.close()

    return 200, None, lines
