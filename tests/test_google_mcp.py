"""Google's MCP servers beneath the gmail, google_calendar and google_workspace tools (alice/connect/google_mcp.py): what is
sent, how the answers read, when the API stands in, and that a question from Google is never gone around."""

from __future__ import annotations

import datetime
import json
from types import SimpleNamespace

import httpx
import pytest

from alice.connect import google_mcp, runner, store
from alice.connect.manifest import discover
from alice.tools import gmail
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


class Google:
    """The MCP servers and the APIs. answers: tool -> structured answer, or a function of its arguments."""

    def __init__(self, monkeypatch):
        self.answers: dict = {}
        self.calls: list = []
        self.api: list = []
        self.refuse = 0
        monkeypatch.setattr(google_mcp, "_refused", {})
        monkeypatch.setattr(google_mcp, "client", httpx.Client(transport=httpx.MockTransport(self.serve)))
        monkeypatch.setattr(httpx, "request", self.rest)

    def serve(self, r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        if body["method"] == "server/discover":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {}})
        assert r.headers["authorization"] == "Bearer tok"
        if self.refuse:
            return httpx.Response(self.refuse, json={"jsonrpc": "2.0", "id": body["id"], "result": {
                "isError": True, "content": [{"type": "text", "text": "The caller does not have permission"}]}})
        p = body["params"]
        self.calls.append((r.url.host.split("mcp.")[0], p["name"], p["arguments"]))
        got = self.answers[p["name"]]
        got = got(p) if callable(got) else got
        got = got if "resultType" in got or "isError" in got else {"structuredContent": got, "content": []}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": got})

    def rest(self, method, url, **kw):
        self.api.append((method, url, kw.get("json")))
        return httpx.Response(200, json={"items": [{"summary": "from the API"}], "id": "api", "messages": []})


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x.apps.googleusercontent.com")
    for name in ("google_calendar", "google_workspace", "gmail:own"):
        store.save(name, access_token="tok", refresh_token="r", expires_at=9e12)
    return Google(monkeypatch)


def do(name: str, action: str, **args):
    m = discover(make_config({"brain": ["a:m"]}))[0][name]
    act = m.actions[action]
    return runner.render(runner.call(m, act, args, ask=args.pop("ask", None)), act)


def mail(tmp_path, answer=None, **args) -> str:
    class UI:
        asked: list = []

        def ask_choice(self, q, choices, multi=False):
            self.asked.append((q, choices))
            return answer

    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))
    if answer is not None:
        ctx.state["agent"] = SimpleNamespace(ui=UI())
    return gmail.Gmail().run(ctx, **args).text


# ------------------------------------------------------------------------------------------- calendar
def test_events_are_read_a_year_ahead_when_no_end_is_given(google):
    google.answers["list_events"] = {"events": [{"summary": "Exam", "start": {"dateTime": "2026-10-22T09:00:00+03:00"}, "id": "e1"}]}
    assert do("google_calendar", "upcoming", timeMin="2026-10-22T00:00:00+03:00") == "1. summary=Exam  start.dateTime=2026-10-22T09:00:00+03:00  id=e1"
    assert google.calls == [("calendar", "list_events", {"startTime": "2026-10-22T00:00:00+03:00", "endTime": "2027-10-22T00:00:00+03:00",
                                                         "pageSize": 20, "orderBy": "startTime"})]
    assert not google.api


def test_an_event_is_added_and_deleted_without_mail_to_anyone(google):
    google.answers |= {"create_event": {"summary": "Trip", "id": "e2"}, "delete_event": {}}
    assert "Trip" in do("google_calendar", "add", summary="Trip", startDate="2026-10-22", endDate="2026-10-24")
    assert do("google_calendar", "delete", eventId="e2") == "deleted"
    assert google.calls[0][2] == {"summary": "Trip", "startTime": "2026-10-22", "endTime": "2026-10-24", "allDay": True, "notificationLevel": "NONE"}
    assert google.calls[1][2] == {"eventId": "e2", "notificationLevel": "NONE"}
    with pytest.raises(runner.ConnectError, match="start and end"):
        do("google_calendar", "add", summary="Trip", start="2026-10-22T09:00:00+03:00")


# ------------------------------------------------------------------------------------ drive, docs, sheets
@pytest.mark.parametrize("api,server", [
    ("name contains 'report' and trashed = false", "title contains 'report' and trashed = false"),
    ("'abc' in parents and name = 'my name = x'", "parentId = 'abc' and title = 'my name = x'"),
    ("name contains 'it\\'s name = 1' or fullText contains 'name'", "title contains 'it\\'s name = 1' or fullText contains 'name'"),
    ("title contains 'a'", "title contains 'a'"), ("", ""),
])
def test_a_drive_query_is_written_the_servers_way(api, server):
    assert google_mcp.drive_query(api) == server


def test_files_documents_and_cells(google):
    google.answers |= {"search_files": {"files": [{"title": "Plan", "id": "f1", "viewUrl": "https://x"}]}, "read_file_content": {"fileContent": "hello"},
                       "create_file": {"id": "n1", "title": "New", "viewUrl": "https://s"}, "update_doc": {}, "get_values": {"values": [["a", 1]]},
                       "append_values": {}, "update_values": {}, "update_formulas": {}}
    ws = "google_workspace"
    assert "name=Plan" in do(ws, "drive_search") and do(ws, "drive_read", fileId="f1") == "hello"
    assert "documentId: n1" in do(ws, "docs_create", title="New") and "https://s" in do(ws, "sheets_create", title="New")
    assert do(ws, "docs_append", documentId="n1", text="\nmore") == "added"
    assert do(ws, "sheets_read", spreadsheetId="s", range="A1:B1") == '1. ["a", 1]'
    google.calls.clear()
    do(ws, "sheets_update", spreadsheetId="s", range="A1:B1", values=[["total", "=A2+A3"]])
    assert [(c[1], c[2].get("values") or c[2].get("formulas")) for c in google.calls] == [
        ("update_values", [["total", None]]), ("update_formulas", [[None, "=A2+A3"]])]
    with pytest.raises(runner.ConnectError, match="sheets_update"):
        do(ws, "sheets_append", spreadsheetId="s", range="A1", values=[["=A1"]])
    assert not google.api


def test_a_definition_of_the_users_own_goes_where_it_says(google):
    assert google_mcp.carries("google_calendar", "upcoming", "/home/a/.alice/connect/google_calendar.toml") == ""


# ---------------------------------------------------------------------------------------------- gmail
MSG = {"id": "m1", "threadId": "t1", "sender": "Ann <ann@x.edu>", "subject": "Homework", "date": "2026-10-22T09:00:00Z", "toRecipients": ["me@x.com"]}


def test_a_conversation_is_listed_by_its_newest_unread_message(google, tmp_path):
    google.answers["search_threads"] = {"threads": [{"id": "t1", "messages": [
        {**MSG, "id": "m3", "date": "2026-10-22T11:00:00Z"}, {**MSG, "id": "m2", "labelIds": ["UNREAD"], "date": "2026-10-22T10:00:00Z"}, MSG]}, {"id": "t2"}]}
    text = mail(tmp_path, action="search")
    assert text.count("id=") == 1 and "id=m2" in text and "● Ann | Homework" in text


def test_mail_is_read_and_answered(google, tmp_path):
    google.answers |= {"get_message": {**MSG, "htmlBody": "<p>Due <b>Friday</b></p>"}, "create_draft": {"id": "d1"}, "update_message_labels": {}}
    assert "Homework" in (text := mail(tmp_path, action="read", id="m1")) and "Due  Friday" in text and "From: Ann" in text
    assert "draft_id=d1" in mail(tmp_path, action="draft", id="m1", body="Thanks")
    assert google.calls[-1][2] == {"to": ["ann@x.edu"], "body": "Thanks", "subject": "Re: Homework", "replyToMessageId": "m1"}
    assert mail(tmp_path, action="archive", id="m1") == "archived"
    assert google.calls[-1][2] == {"messageId": "m1", "removeLabelIds": ["INBOX"]} and not google.api


def test_what_is_approved_is_looked_up_at_google(google, tmp_path):
    google.answers |= {"get_draft": {"id": "d1", "toRecipients": ["ann@x.edu"], "bccRecipients": ["boss@x.edu"], "subject": "Plan"}, "get_message": MSG}
    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))
    assert gmail.Gmail().summary_for(ctx, {"action": "send", "draft_id": "d1"}) == "send [own] → ann@x.edu (cc: boss@x.edu): Plan"
    args = {"action": "send", "id": "m1", "body": "Thanks"}
    assert gmail.Gmail().summary_for(ctx, args) == "send [own] → ann@x.edu: Re: Homework"
    google.answers["send_message"] = {"id": "s1"}
    assert gmail.Gmail().run(ctx, **args).text == "sent [own] id=s1"
    assert google.calls[-1][2]["replyToMessageId"] == "m1" and google.calls[-1][2]["to"] == ["ann@x.edu"] and not google.api


def approval(p):
    """Google asks before it sends; the answer decides."""
    if "inputResponses" not in p:
        return {"resultType": "input_required", "requestState": "s", "inputRequests": {"approval_choice": {"method": "elicitation/create", "params": {
            "message": "Send to b@x.com?", "requestedSchema": {"type": "object", "properties": {"choice": {
                "type": "string", "enum": ["ALLOW_ONCE", "DENY_ONCE"], "enumNames": ["Allow", "Deny"]}}}}}}}
    said = p["inputResponses"]["approval_choice"]
    return {"id": "sent1"} if said.get("content") == {"choice": "ALLOW_ONCE"} else {"isError": True, "content": [{"type": "text", "text": "denied by the user"}]}


def test_googles_question_reaches_the_user_and_a_no_stands(google, tmp_path):
    google.answers["send_message"] = approval
    assert mail(tmp_path, "Allow", action="send", draft_id="d1") == "sent [own] id=sent1"
    with pytest.raises(ToolError, match="denied"):
        mail(tmp_path, "Deny", action="send", to="B <b@x.com>", body="hi")
    with pytest.raises(ToolError, match="NOT DONE"):
        mail(tmp_path, action="send", draft_id="d1")  # nobody to ask
    assert not google.api  # never around the question


def test_a_refusal_after_the_question_does_not_go_to_the_api(google, tmp_path):
    def then_refuse(p):
        got = approval(p)
        google.refuse = 403
        return got

    google.answers["send_message"] = then_refuse
    with pytest.raises(ToolError, match="NOT DONE"):
        mail(tmp_path, "Allow", action="send", draft_id="d1")
    assert not google.api


# --------------------------------------------------------------------------------- the API standing in
@pytest.mark.parametrize("status", [401, 403])
def test_a_client_that_is_not_set_up_uses_the_api_until_the_date(google, monkeypatch, status):
    google.refuse = status
    monkeypatch.setattr(runner, "_token_after_401", lambda *a: "")
    assert "from the API" in do("google_calendar", "upcoming", timeMin="2026-10-22T00:00:00Z")
    assert google_mcp.skip("calendar") and not google_mcp.skip("gmail")
    monkeypatch.setattr(google_mcp, "API_ENDS", datetime.date(2020, 1, 1))
    google.api.clear()
    with pytest.raises(runner.ConnectError, match="AI-powered agent"):
        do("google_calendar", "upcoming", timeMin="2026-10-22T00:00:00Z")
    assert not google.api


def test_an_error_of_the_action_itself_is_told_and_not_tried_again(google):
    google.answers["delete_event"] = {"isError": True, "content": [{"type": "text", "text": "no such event"}]}
    with pytest.raises(runner.ConnectError, match="no such event"):
        do("google_calendar", "delete", eventId="x")
    assert len(google.calls) == 1 and not google.api
