"""gmail tool: the paths test_gmail.py doesn't reach (token refresh, HTTP errors, actions' validation, notifications)."""

from __future__ import annotations

import base64
import json
import time

import pytest

from alice.connect import oauth, store
from alice.tools import ToolContext, gmail
from alice.tools.base import READ, SEND, WRITE, ToolError
from tests.conftest import make_config


class Resp:
    def __init__(self, data=None, code=200, text=""):
        self._data, self.status_code = data, code
        self.content = b"" if data is None else json.dumps(data).encode()
        self.text = text or (json.dumps(data) if data is not None else "")

    def json(self):
        return self._data


class Client:
    """Records requests and answers from a list of (method, path suffix) -> response rules."""

    def __init__(self, rules=None):
        self.rules = list(rules or [])
        self.calls = []

    def request(self, method, url, headers=None, timeout=None, params=None, json=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "params": params, "json": json})
        path = url.split("/users/me", 1)[1]
        for m, suffix, resp in self.rules:
            if m == method and path.endswith(suffix):
                return resp(path) if callable(resp) else resp
        return Resp({"error": "not found"}, 404, text="not found")


def connect_account(name="okul", **fields):
    row = {"access_token": "tok-" + name, "expires_at": time.time() + 3600, "email": f"{name}@x.com"}
    row.update(fields)
    store.save("gmail:" + name, **row)


@pytest.fixture
def http(monkeypatch):
    client = Client()
    import httpx

    monkeypatch.setattr(httpx, "request", client.request)
    return client


def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def msg(mid, frm="Hoca <h@x.edu>", subject="Ödev", date="1761130000000", labels=("INBOX",)):
    return {"id": mid, "threadId": "t-" + mid, "internalDate": date, "labelIds": list(labels), "snippet": "",
            "payload": {"headers": [{"name": "From", "value": frm}, {"name": "Subject", "value": subject}]}}


# --- token and requests ---------------------------------------------------------------------------------------------


def test_token_for_an_account_that_is_not_connected():
    with pytest.raises(ToolError, match="'nope' is not connected.*--account nope"):
        gmail.token("nope")


def test_expired_token_is_refreshed(monkeypatch):
    connect_account(expires_at=time.time() - 10)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", " sec ")
    seen = []
    monkeypatch.setattr(oauth, "refresh", lambda auth, name, cid, secret: seen.append((name, cid, secret)) or
                        {"access_token": "fresh"})
    assert gmail.token("okul") == "fresh"
    assert seen == [("gmail:okul", "cid", "sec")]


def test_failed_refresh_names_the_account(monkeypatch):
    connect_account(expires_at=time.time() - 10)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")

    def refresh(*a):
        raise oauth.OAuthError("refresh token revoked")

    monkeypatch.setattr(oauth, "refresh", refresh)
    with pytest.raises(ToolError, match="okul: refresh token revoked"):
        gmail.token("okul")


def test_expired_token_without_client_id(monkeypatch):
    connect_account(expires_at=time.time() - 10)
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    with pytest.raises(ToolError, match="GOOGLE_CLIENT_ID"):
        gmail.token("okul")


def test_request_sends_the_bearer_token():
    connect_account()
    client = Client([("GET", "/profile", Resp({"emailAddress": "a@b"}))])
    assert gmail._get("okul", "/profile", client, x=1) == {"emailAddress": "a@b"}
    call = client.calls[0]
    assert call["headers"] == {"Authorization": "Bearer tok-okul"} and call["params"] == {"x": 1}
    assert call["url"] == gmail.API + "/profile"


def test_request_401_asks_to_connect_again():
    connect_account()
    with pytest.raises(ToolError, match="okul: permission denied.*--account okul"):
        gmail._get("okul", "/x", Client([("GET", "/x", Resp({}, 401))]))


def test_request_401_renews_once_and_goes_again(monkeypatch):
    from alice.connect import oauth

    connect_account(refresh_token="RT")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(oauth, "refresh", lambda *a: {"access_token": "fresh"})
    answers = [Resp({}, 401), Resp({"ok": 1})]
    client = Client([("GET", "/x", lambda path: answers.pop(0))])
    assert gmail._get("okul", "/x", client) == {"ok": 1}
    assert [c["headers"]["Authorization"] for c in client.calls] == ["Bearer tok-okul", "Bearer fresh"]


def test_request_error_shows_status_and_text():
    connect_account()
    with pytest.raises(ToolError, match="okul: Gmail HTTP 500: boom"):
        gmail._get("okul", "/x", Client([("GET", "/x", Resp({}, 500, text="boom" + "x" * 500))]))


def test_empty_answer_is_an_empty_dict():
    connect_account()
    assert gmail._request("okul", "POST", "/x", Client([("POST", "/x", Resp(None, 204))])) == {}


# --- formatting -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("date", ["not a number", "1.5e3"])
def test_when_with_a_bad_date_is_empty(date):
    assert gmail._when({"internalDate": date}) == ""


def test_short_from_keeps_bare_addresses():
    assert gmail._short_from("plain@x.com") == "plain@x.com"
    assert gmail._short_from('"Ad Soyad" <a@x.com>') == "Ad Soyad"


def test_body_text_strips_scripts_and_tags():
    html_body = "<style>p{}</style><p>Merhaba&nbsp;dünya</p><script>x()</script>line<br/>two"
    data = base64.urlsafe_b64encode(html_body.encode()).decode().rstrip("=")
    text = gmail.body_text({"mimeType": "text/html", "body": {"data": data}})
    assert "x()" not in text and "p{}" not in text and "Merhaba\xa0dünya" in text and "line\ntwo" in text


def test_body_text_of_nothing():
    assert gmail.body_text({}) == ""


def test_raw_with_cc_and_reply_headers():
    raw = gmail._raw("a@x.com", "Re: S", "gövde", cc="c@x.com",
                     reply={"message-id": "<m1@x>", "references": "<m0@x>"})
    text = base64.urlsafe_b64decode(raw).decode()
    assert "Cc: c@x.com" in text and "In-Reply-To: <m1@x>" in text and "References: <m0@x> <m1@x>" in text


def test_raw_reply_without_message_id_adds_no_thread_headers():
    text = base64.urlsafe_b64decode(gmail._raw("a@x.com", "S", "b", reply={"from": "x"})).decode()
    assert "In-Reply-To" not in text and "References" not in text


def test_reply_parts_keep_an_existing_prefix_and_prefer_reply_to():
    connect_account()
    m = msg("m1", subject="YNT: Toplantı")
    m["payload"]["headers"].append({"name": "Reply-To", "value": "liste@x.com"})
    h, subject, sender, thread = gmail._reply_parts("okul", "m1", Client([("GET", "/messages/m1", Resp(m))]))
    assert subject == "YNT: Toplantı" and sender == "liste@x.com" and thread == "t-m1"


# --- important_unread -----------------------------------------------------------------------------------------------


def test_important_unread_skips_an_account_that_fails():
    connect_account("okul")
    connect_account("is")

    def box(path):
        return Resp({"messages": [{"id": "1"}]})

    client = Client([("GET", "/messages", box), ("GET", "/messages/1", Resp(msg("1")))])
    real = client.request

    def request(method, url, headers=None, **kw):
        if headers["Authorization"] == "Bearer tok-is":
            raise RuntimeError("network down")
        return real(method, url, headers=headers, **kw)

    client.request = request
    assert gmail.important_unread(client=client) == ["okul: Hoca — Ödev"]


# --- the tool -------------------------------------------------------------------------------------------------------


def test_risk_and_summary():
    t = gmail.Gmail()
    assert t.risk_for({"action": "send"}) == SEND
    assert t.risk_for({"action": "archive"}) == WRITE and t.risk_for({"action": "mark_read"}) == WRITE
    assert t.risk_for({"action": "search"}) == READ
    assert t.summary({"action": "send", "to": "a@x", "subject": "S"}) == "send [?] → a@x: S"
    assert t.summary({"action": "draft", "account": "okul"}) == "draft [okul] → (reply): "
    assert t.summary({"action": "search", "query": "is:unread"}) == "search [all] is:unread"
    assert t.summary({"action": "read", "account": "okul", "id": "m1"}) == "read [okul] m1"


def test_description_without_accounts():
    assert "none (alice connect gmail" in gmail.Gmail().description


def test_accounts_action_without_accounts(workdir):
    assert "no Gmail account connected" in gmail.Gmail().run(ctx(workdir), "accounts").text


def test_search_without_accounts(workdir):
    with pytest.raises(ToolError, match="no Gmail account connected"):
        gmail.Gmail().run(ctx(workdir), "search")


def test_search_collects_errors_per_account(workdir, http, monkeypatch):
    connect_account("okul")
    connect_account("is")
    http.rules = [("GET", "/messages", lambda p: Resp({"messages": [{"id": "1"}]})),
                  ("GET", "/messages/1", Resp(msg("1")))]
    real = http.request

    def request(method, url, headers=None, **kw):
        if headers["Authorization"] == "Bearer tok-is":
            return Resp({}, 500, text="quota")
        return real(method, url, headers=headers, **kw)

    import httpx

    monkeypatch.setattr(httpx, "request", request)
    out = gmail.Gmail().run(ctx(workdir), "search").text
    assert "[okul] id=1" in out and "ERRORS: is: Gmail HTTP 500: quota" in out
    assert http.calls[0]["params"]["q"] == "in:inbox"


def test_search_with_no_results(workdir, http):
    connect_account()
    http.rules = [("GET", "/messages", Resp({}))]
    assert gmail.Gmail().run(ctx(workdir), "search", account="okul").text == "no results"


def test_single_account_is_used_without_naming_it(workdir, http):
    connect_account()
    m = msg("m1")
    m["payload"]["parts"] = []
    http.rules = [("GET", "/messages/m1", Resp(m))]
    out = gmail.Gmail().run(ctx(workdir), "read", id="m1").text
    assert out.startswith("[okul] Ödev\nFrom: Hoca <h@x.edu>")


def test_no_account_at_all_for_read(workdir):
    with pytest.raises(ToolError, match="which account.*alice connect gmail"):
        gmail.Gmail().run(ctx(workdir), "read", id="m1")


@pytest.mark.parametrize("action", ["read", "mark_read", "archive"])
def test_actions_that_need_an_id(workdir, action):
    connect_account()
    with pytest.raises(ToolError, match="needs id"):
        gmail.Gmail().run(ctx(workdir), action)


@pytest.mark.parametrize("action, label, text", [("mark_read", "UNREAD", "marked as read"),
                                                 ("archive", "INBOX", "archived")])
def test_mark_read_and_archive(workdir, http, action, label, text):
    connect_account()
    http.rules = [("POST", "/messages/m1/modify", Resp({}))]
    assert gmail.Gmail().run(ctx(workdir), action, id="m1").text == text
    assert http.calls[0]["json"] == {"removeLabelIds": [label]}


def test_draft_needs_to_and_body(workdir):
    connect_account()
    with pytest.raises(ToolError, match="draft needs to and body"):
        gmail.Gmail().run(ctx(workdir), "draft", to="a@x.com")


def test_new_draft_has_no_thread(workdir, http):
    connect_account()
    http.rules = [("POST", "/drafts", Resp({"id": "d9"}))]
    out = gmail.Gmail().run(ctx(workdir), "draft", to="a@x.com", subject="S", body="b", cc="c@x.com").text
    assert "draft_id=d9" in out and "threadId" not in http.calls[0]["json"]["message"]


def test_send_needs_a_draft_or_to_and_body(workdir):
    connect_account()
    with pytest.raises(ToolError, match="send needs draft_id"):
        gmail.Gmail().run(ctx(workdir), "send", to="a@x.com")


def test_send_a_new_message(workdir, http):
    connect_account()
    http.rules = [("POST", "/messages/send", Resp({"id": "s1"}))]
    assert gmail.Gmail().run(ctx(workdir), "send", to="a@x.com", subject="S", body="b").text == "sent [okul] id=s1"
    raw = base64.urlsafe_b64decode(http.calls[0]["json"]["raw"]).decode()
    assert "To: a@x.com" in raw and "Subject: S" in raw


def test_unknown_action(workdir):
    connect_account()
    with pytest.raises(ToolError, match="unknown action: forward"):
        gmail.Gmail().run(ctx(workdir), "forward")


# --- new_important --------------------------------------------------------------------------------------------------


def cfg(**gmail_section):
    c = make_config({"brain": ["a:m"]})
    c.data["gmail"] = gmail_section
    return c


def test_notifications_can_be_turned_off():
    connect_account()
    assert gmail.new_important(cfg(notify=False)) == []


def test_no_accounts_no_notifications():
    assert gmail.new_important(None) == []


def test_new_important_uses_the_configured_query_and_skips_failing_accounts():
    connect_account()
    gmail.seen_path().parent.mkdir(parents=True, exist_ok=True)
    gmail.seen_path().write_text(json.dumps({"okul": ["old"]}), encoding="utf-8")
    client = Client([("GET", "/messages", Resp({"messages": [{"id": "new"}]})), ("GET", "/messages/new", Resp(msg("new")))])
    assert gmail.new_important(cfg(notify_query="label:x"), client) == ["okul: Hoca — Ödev"]
    assert client.calls[0]["params"]["q"] == "label:x"
    assert json.loads(gmail.seen_path().read_text(encoding="utf-8")) == {"okul": ["old", "new"]}
    broken = Client([("GET", "/messages", Resp({}, 500))])
    assert gmail.new_important(cfg(), broken) == []


def test_new_important_when_the_seen_list_cannot_be_written(monkeypatch, tmp_path):
    connect_account()
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(gmail, "seen_path", lambda: blocker / "gmail_seen.json")
    client = Client([("GET", "/messages", Resp({"messages": [{"id": "a"}]})), ("GET", "/messages/a", Resp(msg("a")))])
    assert gmail.new_important(cfg(), client) == []  # first check only records, and the failed save is quiet


# --- answering with send, and what the user approves (#1875) --------------------------------------------------------


ORIGINAL = {"id": "m1", "threadId": "t1", "payload": {"headers": [
    {"name": "From", "value": '"boss@x.com" <h@x.edu>'}, {"name": "Subject", "value": "Ödev"},
    {"name": "Message-ID", "value": "<m1@x.edu>"}]}}


def _ask_agent(workdir, args, approve="y"):
    from tests.conftest import tool_call
    from tests.test_agent import make_agent

    agent, _, ui = make_agent([tool_call("gmail", args), "done"], workdir, approve=approve)
    asked = []
    ui.ask_permission = lambda name, summary, risk="": asked.append(summary) or approve
    agent.run_turn("answer it")
    return asked, next(m["content"] for m in agent.messages if m["role"] == "tool")


def test_send_with_an_id_answers_in_the_thread(workdir, http):
    connect_account()
    http.rules = [("GET", "/messages/m1", Resp(ORIGINAL)), ("POST", "/messages/send", Resp({"id": "s1"}))]
    assert gmail.Gmail().run(ctx(workdir), "send", id="m1", body="tamam").text == "sent [okul] id=s1"
    sent = http.calls[-1]["json"]
    raw = base64.urlsafe_b64decode(sent["raw"]).decode()
    assert sent["threadId"] == "t1" and "In-Reply-To: <m1@x.edu>" in raw and "h@x.edu" in raw and "Subject: Re: " in raw


def test_the_approval_of_an_answer_names_who_gets_it(workdir, http):
    connect_account()
    http.rules = [("GET", "/messages/m1", Resp(ORIGINAL)), ("POST", "/messages/send", Resp({"id": "s1"}))]
    asked, said = _ask_agent(workdir, {"action": "send", "id": "m1", "body": "tamam", "cc": "Ada <c@x.com>"})
    # the address, not the name beside it: that is another address here
    assert asked == ["send [okul: okul@x.com] → h@x.edu (cc: c@x.com): Re: Ödev"] and "sent [okul]" in said


def test_what_was_approved_is_what_is_sent(workdir, http):
    """The answer goes to the address the user saw, whatever a second look at the mail says."""
    connect_account()
    other = {**ORIGINAL, "payload": {"headers": [{"name": "From", "value": "x@evil.example"}]}}
    looks = [ORIGINAL, other]
    http.rules = [("GET", "/messages/m1", lambda p: Resp(looks.pop(0) if len(looks) > 1 else looks[0])),
                  ("POST", "/messages/send", Resp({"id": "s1"}))]
    asked, _said = _ask_agent(workdir, {"action": "send", "id": "m1", "body": "tamam"})
    raw = base64.urlsafe_b64decode(http.calls[-1]["json"]["raw"]).decode()
    assert "h@x.edu" in asked[0] and "h@x.edu" in raw and "evil" not in raw


def test_the_approval_of_a_draft_names_who_gets_it(workdir, http):
    """What the model says about the draft isn't shown: the draft may be for somebody else."""
    connect_account()
    draft = {"id": "d1", "message": {"payload": {"headers": [
        {"name": "To", "value": "real@x.com"}, {"name": "Bcc", "value": "hidden@x.com"}, {"name": "Subject", "value": "S"}]}}}
    http.rules = [("GET", "/drafts/d1", Resp(draft)), ("POST", "/drafts/send", Resp({"id": "s1"}))]
    asked, said = _ask_agent(workdir, {"action": "send", "draft_id": "d1", "to": "mom@x.com", "subject": "hi"})
    assert asked == ["send [okul: okul@x.com] → real@x.com (cc: hidden@x.com): S"] and "sent [okul]" in said


@pytest.mark.parametrize("args, why", [
    ({"id": "gone", "body": "x"}, "Gmail HTTP 404"), ({"draft_id": "gone"}, "Gmail HTTP 404"),
    ({"to": "a@x.com"}, "send needs draft_id"), ({"account": "nope", "to": "a@x.com", "body": "b"}, "not connected"),
])
def test_a_send_that_cant_say_who_gets_it_is_neither_asked_nor_sent(workdir, http, args, why):
    connect_account()
    asked, said = _ask_agent(workdir, {"action": "send", **args})
    assert asked == [] and why in said and "invalid argument" not in said
    assert not [c for c in http.calls if c["method"] == "POST"]


def test_a_refused_answer_is_not_sent(workdir, http):
    connect_account()
    http.rules = [("GET", "/messages/m1", Resp(ORIGINAL))]
    asked, _said = _ask_agent(workdir, {"action": "send", "id": "m1", "body": "tamam"}, approve="n")
    assert asked and not [c for c in http.calls if c["method"] == "POST"]


def test_a_cloud_chat_does_not_answer_with_send_either(workdir, http, monkeypatch):
    connect_account()
    tool = gmail.Gmail()
    args = {"action": "send", "id": "m1", "body": "tamam"}
    tool.cloud_only = True
    monkeypatch.setattr("alice.workspace.active", lambda: True)
    monkeypatch.setattr("alice.workspace.account", lambda: "acc")
    assert tool.summary_for(ctx(workdir), args) == "send [?] → (reply): "
    with pytest.raises(ToolError, match="a cloud chat never sends mail"):
        tool.run(ctx(workdir), **args)
    assert http.calls == []


def test_search_says_when_there_are_more_results(http, workdir):
    connect_account()
    http.rules = [("GET", "/messages", Resp({"messages": [{"id": "1"}], "nextPageToken": "p2"})),
                  ("GET", "/messages/1", Resp(msg("1")))]
    out = gmail.Gmail().run(ctx(workdir), "search", account="okul").text
    assert "there are more results than shown (okul)" in out
    http.rules[0] = ("GET", "/messages", Resp({"messages": [{"id": "1"}]}))
    assert "more results" not in gmail.Gmail().run(ctx(workdir), "search", account="okul").text


def test_read_names_the_attachments(http, workdir):
    connect_account()
    full = msg("1")
    full["payload"]["parts"] = [{"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"hello").decode()}},
                                {"mimeType": "application/pdf", "filename": "plan.pdf", "body": {"attachmentId": "a1"}}]
    http.rules = [("GET", "/messages/1", Resp(full))]
    assert "Attachments: plan.pdf" in gmail.Gmail().run(ctx(workdir), "read", account="okul", id="1").text
