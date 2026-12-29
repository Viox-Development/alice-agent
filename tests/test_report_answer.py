"""Reporting an answer: what a report holds, where it goes, and that nothing is called sent that wasn't."""

from __future__ import annotations

import json

import pytest

from alice.account import client as cl
from alice.account import reports
from alice.account import store as st
from alice.app import report_answer
from tests.test_account_api import Client, fast_argon, server, signup  # noqa: F401 - fixtures

BODY = {"reason": "offensive", "note": " made up ", "answer": "An invented answer."}


def test_only_the_listed_fields_and_reasons():
    assert reports.clean({**BODY, "sid": "x"}) == ("offensive", "made up", "An invented answer.")
    assert len(reports.clean({**BODY, "answer": "a" * 40000})[2]) == reports.MAX_ANSWER
    assert reports.clean({"reason": "wrong", "note": "\ud800"}) == ("wrong", "?", "")
    with pytest.raises(ValueError):
        reports.clean({"reason": "boring"})


def test_the_account_server_keeps_a_report_of_a_signed_in_device_only(server):  # noqa: F811
    phone = Client(server)
    assert phone.call("POST", "/v1/report", BODY)[0] == 401
    account, _secret = signup(server, phone)
    assert phone.ok("POST", "/v1/report", BODY) == {"ok": True, "sent": True}
    assert phone.ok("POST", "/v1/app/api/v1/report", {"reason": "other"})["sent"] is True
    assert phone.call("POST", "/v1/report", {"reason": "none"})[0] == 400
    rows = server.store.reports()
    assert [(r[0], r[2], r[3], r[4]) for r in rows] == [
        (account, "offensive", "made up", "An invented answer."), (account, "other", "", "")]
    server.api.drop_account(account)
    assert server.store.reports() == []


def test_reports_are_limited_and_age_out(server):  # noqa: F811
    phone = Client(server)
    signup(server, phone)
    for _ in range(10):
        phone.ok("POST", "/v1/report", BODY)
    assert phone.call("POST", "/v1/report", BODY)[0] == 429
    server.clock.now += reports.KEPT_FOR + 1
    server.store.tidy()
    assert server.store.reports() == []
    with pytest.raises(st.LimitError):
        for i in range(11):
            server.store.add_report(server.store.account_id("hayat"), "wrong", "", str(i))


class Account:
    def __init__(self, error=None):
        self.error, self.sent = error, []

    def report(self, *fields):
        if self.error:
            raise self.error
        self.sent.append(fields)


def test_the_computer_says_sent_only_when_the_server_took_it(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    kept = tmp_path / "reports.jsonl"
    account = Account()
    assert report_answer.take(account, BODY) == {"ok": True, "sent": True}
    assert account.sent and not kept.exists()
    down = report_answer.take(Account(cl.AccountClientError("Can't reach the account server: it answered 500.", 500)), BODY)
    assert down["ok"] is False and not kept.exists()
    for without in (Account(cl.AccountClientError("Not found.", 404)), None):
        answer = report_answer.take(without, BODY)
        assert answer == {"ok": True, "sent": False, "saved": str(kept)}
    assert [json.loads(line)["reason"] for line in kept.read_text(encoding="utf-8").splitlines()] == ["offensive"] * 2
