"""Google's own MCP servers beneath the gmail, google_calendar and google_workspace tools.

From 2027-02-01 Google wants AI agents to reach Gmail, Calendar, Drive, Docs and Sheets through these servers instead of
the APIs. Their own tool lists are long (Gmail's alone is about 20,000 tokens), so the model keeps ALICE's short tools and
this module carries each action over to the server's tool and its answer back into the API's shape.

The servers refuse a client that isn't set up for them ("Use this client for an AI-powered agent" not ticked, the service
not turned on). Until that date such an action goes to the API as before (Refused). It never does once Google has asked
the user something, or wanted to: going around the question would go around the answer too.

Setup and tools: https://developers.google.com/workspace/guides/configure-mcp-servers"""

from __future__ import annotations

import datetime
import json
import re
import threading
import time
from typing import Any, Callable

from alice.connect.runner import ConnectError
from alice.mcp import MCPError

SERVERS = {name: f"https://{name}mcp.googleapis.com/mcp/v1" for name in ("gmail", "calendar", "drive", "docs", "sheets")}
LABELS = {"gmail": "Gmail", "calendar": "Google Calendar", "drive": "Google Drive", "docs": "Google Docs", "sheets": "Google Sheets"}
API_ENDS = datetime.date(2027, 2, 1)
CONNECTIONS = ("google_calendar", "google_workspace")
REFUSED_FOR = 1800.0  # s: after a server refused what the API then did, how long the API is asked first
SETUP = ("Google refused ALICE's client. In Google Cloud, open the client and tick 'Use this client for an AI-powered agent', "
         "turn on the MCP services (`alice setup google` opens the page), then connect the account again.")
client: Any = None  # the HTTP client (tests put a fake one here)
_modern: dict[str, bool] = {}
_refused: dict[str, float] = {}
_lock = threading.Lock()


class Refused(Exception):
    """The server didn't take the request, and nothing was asked: the API may do it."""


def api_open() -> bool:
    return datetime.date.today() < API_ENDS


def skip(server: str) -> bool:
    """The server refused a moment ago what the API then did: don't knock at every call."""
    with _lock:
        return api_open() and time.monotonic() < _refused.get(server, 0.0)


def api_did_it(server: str) -> None:
    with _lock:
        _refused[server] = time.monotonic() + REFUSED_FOR


def use(server: str, tool: str, args: dict[str, Any], token: Callable[[], str], renew: Callable[[str], str] | None = None,
        ask: Any = None, safe: bool = False) -> Any:
    """The tool's structured answer. safe: it only reads, so a busy server is asked once more. Raises Refused or
    ConnectError."""
    from alice.mcp_http import HTTPError, HttpMCPServer, NeedsSignIn

    asked = False

    def ask_user(question: str, choices: list[str]) -> str:
        nonlocal asked
        asked = True
        return ask(question, choices)

    srv = HttpMCPServer(LABELS[server], SERVERS[server], token, renew, client=client)
    srv.modern = _modern.get(server)
    for last in (False, True):
        try:
            res = srv.call_tool(tool, {k: v for k, v in args.items() if v not in (None, "", [])}, ask_user if ask else None)
            break
        except HTTPError as e:
            if isinstance(e, NeedsSignIn) or e.status == 403:
                if asked:
                    raise ConnectError(f"NOT DONE: {e}") from e
                if api_open():
                    raise Refused(str(e)) from e
                raise ConnectError(f"{e}\n{SETUP}") from e
            if safe and not last and e.status in (429, 502, 503, 504):
                time.sleep(1.0)
                continue
            raise ConnectError(str(e)) from e
        except MCPError as e:
            raise ConnectError(str(e)) from e
    if srv.modern is not None:
        _modern[server] = srv.modern
    said = "\n".join(str(c.get("text") or "") for c in res.get("content") or [] if isinstance(c, dict)).strip()
    if res.get("isError"):
        raise ConnectError(f"{LABELS[server]}: {said[:1000] or 'the action failed'}")
    data = res.get("structuredContent")
    if data is None:
        try:
            data = json.loads(said) if said else {}
        except ValueError:
            return said
    return data


# ------------------------------------------------------------------------- the actions of the two connections
def _calendar(args: dict[str, Any]) -> str:
    cal = str(args.get("calendarId") or "")
    return "" if cal == "primary" else cal


def _upcoming(a: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    end = str(a.get("timeMax") or "")
    if not end:  # left out, the server stops after a week
        try:
            start = datetime.datetime.fromisoformat(str(a["timeMin"]).replace("Z", "+00:00"))
            end = (start + datetime.timedelta(days=365)).isoformat()
        except ValueError:
            pass  # the server says what is wrong with timeMin
    return "calendar", "list_events", {"calendarId": _calendar(a), "startTime": a["timeMin"], "endTime": end,
                                       "fullText": a.get("q"), "pageSize": a.get("maxResults") or 20, "orderBy": "startTime"}


def _add(a: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    day = bool(a.get("startDate"))
    if not (a.get("startDate") and a.get("endDate") if day else a.get("start") and a.get("end")):
        raise ConnectError("add needs start and end, or startDate and endDate for whole days")
    return "calendar", "create_event", {
        "calendarId": _calendar(a), "summary": a["summary"], "startTime": a.get("startDate") if day else a.get("start"),
        "endTime": a.get("endDate") if day else a.get("end"), "allDay": True if day else None, "location": a.get("location"),
        "description": a.get("description"), "notificationLevel": "NONE"}


def _delete(a: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    # The server's own default writes to every guest, which nobody asked for
    return "calendar", "delete_event", {"calendarId": _calendar(a), "eventId": a["eventId"], "notificationLevel": "NONE"}


def _outside_quotes(q: str, change: Callable[[str], str]) -> str:
    return "".join(part if part.startswith("'") else change(part) for part in re.split(r"('(?:\\.|[^'\\])*')", q))


def drive_query(q: str) -> str:
    """The API's Drive query as the server writes it: title for name, parentId for parents."""
    q = re.sub(r"('(?:\\.|[^'\\])*')\s+in\s+parents\b", r"parentId = \1", q)
    return _outside_quotes(q, lambda s: re.sub(r"\bname(?=\s*(?:contains\b|!?=))", "title", s)).strip()


def _drive_search(a: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    return "drive", "search_files", {"query": drive_query(str(a.get("q") or "")), "pageSize": a.get("pageSize") or 20,
                                     "orderBy": "modifiedTime desc", "excludeContentSnippets": True}


def _new_file(kind: str) -> Callable[[dict[str, Any]], tuple[str, str, dict[str, Any]]]:
    return lambda a: ("drive", "create_file", {"title": a["title"], "contentMimeType": f"application/vnd.google-apps.{kind}"})


def _formulas(rows: Any) -> bool:
    return any(isinstance(c, str) and c.startswith("=") for row in rows or [] if isinstance(row, list) for c in row)


def _append_rows(a: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    if _formulas(a["values"]):
        raise ConnectError("rows with a formula can't be appended: append the row without it, then write the formula into its "
                           "cell with sheets_update")
    return "sheets", "append_values", {k: a[k] for k in ("spreadsheetId", "range", "values")}


def _page(d: Any, key: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    more = _get(d, "nextPageToken")
    return {key: rows, **({"nextPageToken": more} if more else {})}


def _files(d: Any) -> dict[str, Any]:
    return _page(d, "files", [{"name": f.get("title"), "id": f.get("id"), "mimeType": f.get("mimeType"), "modifiedTime": f.get("modifiedTime"),
                       "webViewLink": f.get("viewUrl")} for f in _rows(d, "files")])


def _rows(d: Any, key: str) -> list[dict[str, Any]]:
    rows = d.get(key) if isinstance(d, dict) else None
    return [r for r in rows or [] if isinstance(r, dict)]


def _get(d: Any, key: str) -> Any:
    return d.get(key) if isinstance(d, dict) else None


# (connection, action) -> (how it is asked, how its answer reads as the API's)
ACTIONS: dict[tuple[str, str], tuple[Callable[[dict[str, Any]], tuple[str, str, dict[str, Any]]], Callable[[Any], Any]]] = {
    ("google_calendar", "upcoming"): (_upcoming, lambda d: _page(d, "items", _rows(d, "events"))),
    ("google_calendar", "add"): (_add, lambda d: d),
    ("google_calendar", "delete"): (_delete, lambda d: "deleted"),
    ("google_calendar", "calendars"): (lambda a: ("calendar", "list_calendars", {}), lambda d: {"items": _rows(d, "calendars")}),
    ("google_workspace", "drive_search"): (_drive_search, _files),
    ("google_workspace", "drive_read"): (lambda a: ("drive", "read_file_content", {"fileId": a["fileId"]}),
                                         lambda d: _get(d, "fileContent") or "the file has no text"),
    ("google_workspace", "docs_create"): (_new_file("document"), lambda d: {"documentId": _get(d, "id"), "title": _get(d, "title")}),
    ("google_workspace", "docs_append"): (lambda a: ("docs", "update_doc", {"documentId": a["documentId"], "requests": [
        {"insertText": {"endOfSegmentLocation": {}, "text": a["text"]}}]}), lambda d: "added"),
    ("google_workspace", "sheets_create"): (_new_file("spreadsheet"), lambda d: {"spreadsheetId": _get(d, "id"),
                                                                                "spreadsheetUrl": _get(d, "viewUrl")}),
    ("google_workspace", "sheets_read"): (lambda a: ("sheets", "get_values", {k: a[k] for k in ("spreadsheetId", "range")}), lambda d: d),
    ("google_workspace", "sheets_append"): (_append_rows, lambda d: "rows added"),
    ("google_workspace", "sheets_update"): (lambda a: ("sheets", "update_values", {k: a[k] for k in ("spreadsheetId", "range", "values")}),
                                            lambda d: "written"),
}


def carries(name: str, action: str, source: str) -> str:
    """The server that does this action, "" for none. A definition of the user's own (~/.alice/connect) goes where it says."""
    from pathlib import Path

    from alice.connect.manifest import BUILTIN_DIR

    if (name, action) not in ACTIONS or Path(source).parent != BUILTIN_DIR:
        return ""
    return {"google_calendar": "calendar", "docs_append": "docs"}.get(name if name == "google_calendar" else action) \
        or ("sheets" if action in ("sheets_read", "sheets_append", "sheets_update") else "drive")


def act(name: str, action: str, args: dict[str, Any], token: Callable[[], str], renew: Callable[[str], str], ask: Any,
        safe: bool) -> Any:
    how, read = ACTIONS[name, action]
    server, tool, sent = how(args)
    if action == "sheets_update" and _formulas(args["values"]):
        # Values and formulas are two tools there, and each leaves out the cells that are null
        rows = [row if isinstance(row, list) else [row] for row in args["values"]]
        is_formula = [[isinstance(c, str) and c.startswith("=") for c in row] for row in rows]
        plain = [[None if f else c for c, f in zip(row, marks)] for row, marks in zip(rows, is_formula)]
        if any(c is not None for row in plain for c in row):
            use(server, tool, {**sent, "values": plain}, token, renew, ask)
        tool = "update_formulas"
        sent = {"spreadsheetId": args["spreadsheetId"], "range": args["range"],
                "formulas": [[c if f else None for c, f in zip(row, marks)] for row, marks in zip(rows, is_formula)]}
    return read(use(server, tool, sent, token, renew, ask, safe))


# ------------------------------------------------------------------------------------------------ Gmail
def message(m: dict[str, Any]) -> dict[str, Any]:
    """The server's message in the shape the API gives it, which the rest of the gmail tool reads."""
    when = str(m.get("internalDate") or "")
    if not when.isdigit():
        try:
            when = str(int(datetime.datetime.fromisoformat(str(m.get("date") or "").replace("Z", "+00:00")).timestamp() * 1000))
        except ValueError:
            when = "0"
    heads = {"From": m.get("sender"), "Subject": m.get("subject"), "Date": m.get("date"), "To": ", ".join(m.get("toRecipients") or []),
             "Cc": ", ".join(m.get("ccRecipients") or []), "Bcc": ", ".join(m.get("bccRecipients") or [])}
    return {"id": m.get("id"), "threadId": m.get("threadId"), "labelIds": m.get("labelIds") or [], "snippet": m.get("snippet") or "",
            "internalDate": when, "payload": {"headers": [{"name": k, "value": str(v)} for k, v in heads.items() if v]}}


def newest(thread: dict[str, Any]) -> dict[str, Any] | None:
    """The one message that stands for a conversation in a list: its newest unread one, or else its newest."""
    rows = [message(m) for m in _rows(thread, "messages")]
    rows.sort(key=lambda m: int(m["internalDate"]))
    unread = [m for m in rows if "UNREAD" in m["labelIds"]]
    return (unread or rows or [None])[-1]


def addresses(text: str) -> list[str]:
    from email.utils import getaddresses

    return [a for _name, a in getaddresses([text.replace(";", ",").replace("\n", ",")]) if a]
