"""Paths of the mail date watcher that test_mailwatch.py does not reach: the model answer edge cases, the Gmail reader,
the reminder time and text, and the state file."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice.extras import mailwatch
from alice.tools import gmail

TODAY = datetime(2026, 11, 2, 14)


class Router:
    def __init__(self, content='{"kind": "none"}', error=None):
        self.content = content
        self.error = error
        self.calls: list = []

    def chat(self, model, messages, **kw):
        self.calls.append((model, messages, kw))
        if self.error:
            raise self.error
        return SimpleNamespace(message={"content": self.content})


def answer(**data):
    return Router(json.dumps(data))


class Mem:
    def __init__(self):
        self.added: list = []

    def add_followup(self, text, due, kind):
        self.added.append((text, due, kind))


def test_state_path_is_under_alice_home(tmp_path, monkeypatch):
    monkeypatch.setattr(mailwatch, "alice_home", lambda: tmp_path)
    assert mailwatch.state_path() == tmp_path / "mailwatch.json"


# extract


def test_extract_sends_a_fast_cold_prompt_with_the_mail():
    router = Router()
    mailwatch.extract(router, "Turkcell", "Faturanız", "b" * 4000, TODAY)
    ((model, messages, kw),) = router.calls
    assert model == "fast" and kw == {"temperature": 0.0, "max_tokens": 200}
    prompt = messages[0]["content"]
    assert "Today: 2026-11-02 Monday." in prompt
    assert "Sender: Turkcell\nSubject: Faturanız\n" in prompt
    assert "b" * 3000 in prompt and "b" * 3001 not in prompt


@pytest.mark.parametrize(
    "content",
    [
        "",
        None,
        "not json",
        '{"kind": "none", "title": "x", "due": "2026-11-10"}',
        '{"kind": "bill", "due": "2026-11-10"}',
        '{"kind": "bill", "title": "Fatura"}',
        '{"kind": "bill", "title": "", "due": "2026-11-10"}',
        '{"kind": "bill", "title": "Fatura", "due": "10 Kasım"}',
        '{"kind": "date", "title": "Sınav", "due": "2026-11-01"}',
    ],
)
def test_extract_returns_none_for_unusable_answers(content):
    assert mailwatch.extract(Router(content), "s", "t", "b", TODAY) is None


def test_extract_reads_json_wrapped_in_text_and_trims_fields():
    router = Router(
        'Here: {"kind": "bill", "title": "' + "T" * 100 + '", "due": " 2026-11-10 ", "amount": "' + "9" * 40 + '"} ok'
    )
    item = mailwatch.extract(router, "s", "t", "b", TODAY)
    assert item == {"kind": "bill", "title": "T" * 80, "due": datetime(2026, 11, 10), "amount": "9" * 30}


@pytest.mark.parametrize("amount", [None, "", "null", "None", "NULL"])
def test_extract_empty_amounts_become_blank(amount):
    item = mailwatch.extract(answer(kind="bill", title="Fatura", due="2026-11-10", amount=amount), "s", "t", "b", TODAY)
    assert item["amount"] == ""


def test_extract_number_amount_becomes_text():
    item = mailwatch.extract(answer(kind="bill", title="Fatura", due="2026-11-10", amount=349.9), "s", "t", "b", TODAY)
    assert item["amount"] == "349.9"


def test_extract_due_today_is_kept():
    item = mailwatch.extract(answer(kind="date", title="Sınav", due="2026-11-02T09:00"), "s", "t", "b", TODAY)
    assert item["due"] == datetime(2026, 11, 2, 9)


@pytest.mark.parametrize(
    ("kind", "due", "kept"),
    [
        ("bill", "2027-01-01", True),  # 60 days out
        ("bill", "2027-01-02", False),
        ("date", "2027-05-21", True),  # 200 days out
        ("date", "2027-05-22", False),
    ],
)
def test_extract_horizon_is_shorter_for_bills(kind, due, kept):
    item = mailwatch.extract(answer(kind=kind, title="x", due=due), "s", "t", "b", TODAY)
    assert (item is not None) is kept


# remind_at and reminder_text


def test_remind_at_two_days_before_a_bill_one_day_before_a_date():
    bill = {"kind": "bill", "due": datetime(2026, 11, 10, 18, 30, 15, 99)}
    date = {"kind": "date", "due": datetime(2026, 11, 10, 9)}
    assert datetime.fromtimestamp(mailwatch.remind_at(bill, TODAY)) == datetime(2026, 11, 8, 10)
    assert datetime.fromtimestamp(mailwatch.remind_at(date, TODAY)) == datetime(2026, 11, 9, 10)


def test_remind_at_soon_when_the_reminder_time_has_passed():
    item = {"kind": "bill", "due": datetime(2026, 11, 3)}
    assert datetime.fromtimestamp(mailwatch.remind_at(item, TODAY)) == datetime(2026, 11, 2, 14, 5)


def test_reminder_text_forms():
    assert (
        mailwatch.reminder_text({"kind": "bill", "title": "Elektrik", "due": datetime(2026, 11, 9), "amount": ""})
        == "Elektrik son ödeme 09.11."
    )
    assert (
        mailwatch.reminder_text(
            {"kind": "bill", "title": "Kart", "due": datetime(2026, 11, 9, 17, 5), "amount": "1.200 TL"}
        )
        == "Kart son ödeme 09.11 17:05, 1.200 TL."
    )
    assert (
        mailwatch.reminder_text({"kind": "date", "title": "Mülakat", "due": datetime(2026, 12, 1), "amount": ""})
        == "Mülakat: 01.12."
    )


# messages


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def test_messages_reads_every_account_and_skips_a_failing_one(monkeypatch):
    monkeypatch.setattr(gmail, "accounts", lambda: ["okul", "bozuk", "kisisel"])
    searched = []

    def search(acc, query, limit, client):
        searched.append((acc, query, limit, client))
        if acc == "bozuk":
            raise RuntimeError("token expired")
        return [{"id": f"{acc}-1"}, {"id": f"{acc}-2"}]

    full = {
        "okul-1": {
            "payload": {
                "headers": [
                    {"name": "From", "value": '"Turkcell" <fatura@turkcell.com.tr>'},
                    {"name": "Subject", "value": "Faturanız"},
                ],
                "mimeType": "text/plain",
                "body": {"data": b64("Son ödeme 10 Kasım")},
            }
        },
        "okul-2": {"payload": {"headers": [{"name": "from", "value": "hoca@okul.edu"}]}, "snippet": "ödev yarın"},
        "kisisel-1": {"snippet": "only a snippet"},
        "kisisel-2": {"payload": None, "snippet": ""},
    }
    requested = []

    def request(acc, method, path, client, params=None):
        requested.append((acc, method, path, params))
        return full[path.rsplit("/", 1)[1]]

    monkeypatch.setattr(gmail, "search", search)
    monkeypatch.setattr(gmail, "_request", request)
    client = object()
    out = mailwatch.messages(None, "q", client)
    assert out == [
        ("okul", "okul-1", "Turkcell", "Faturanız", "Son ödeme 10 Kasım"),
        ("okul", "okul-2", "hoca@okul.edu", "", "ödev yarın"),
        ("kisisel", "kisisel-1", "", "", "only a snippet"),
        ("kisisel", "kisisel-2", "", "", ""),
    ]
    assert searched == [("okul", "q", 15, client), ("bozuk", "q", 15, client), ("kisisel", "q", 15, client)]
    assert requested[0] == ("okul", "GET", "/messages/okul-1", {"format": "full"})


def test_messages_uses_the_default_query(monkeypatch):
    monkeypatch.setattr(gmail, "accounts", lambda: ["a"])
    seen = []
    monkeypatch.setattr(gmail, "search", lambda acc, query, limit, client: seen.append(query) or [])
    assert mailwatch.messages(None) == [] and seen == [mailwatch.QUERY]


def test_messages_with_no_accounts(monkeypatch):
    monkeypatch.setattr(gmail, "accounts", lambda: [])
    assert mailwatch.messages(None) == []


# scan


def bill_router():
    return answer(kind="bill", title="Fatura", due="2026-11-10", amount=None)


@pytest.mark.parametrize(("router", "mem"), [(None, Mem()), (bill_router(), None)])
def test_scan_needs_a_router_and_memory(router, mem, tmp_path):
    fetch = pytest.fail  # never called
    result = mailwatch.scan(
        None, router, mem, lambda t, b: True, now=TODAY.timestamp(), path=tmp_path / "m.json", fetch=fetch
    )
    assert result == []
    assert not (tmp_path / "m.json").exists()


def test_scan_first_run_looks_back_a_month_then_three_days(tmp_path, monkeypatch):
    queries = []
    monkeypatch.setattr(mailwatch, "messages", lambda cfg, query: queries.append(query) or [])
    path = tmp_path / "m.json"
    now = TODAY.timestamp()
    mailwatch.scan("cfg", bill_router(), Mem(), lambda t, b: True, now=now, path=path)
    mailwatch.scan("cfg", bill_router(), Mem(), lambda t, b: True, now=now + mailwatch.EVERY, path=path)
    assert queries == [mailwatch.QUERY.replace("newer_than:3d", "newer_than:30d"), mailwatch.QUERY]
    assert "newer_than:30d" in queries[0]


def test_scan_force_ignores_the_two_hour_wait(tmp_path):
    path = tmp_path / "m.json"
    now = TODAY.timestamp()
    path.write_text(json.dumps({"last": now - 60}), encoding="utf-8")
    calls = []
    fetch = lambda: calls.append(1) or []  # noqa: E731
    result = mailwatch.scan(None, bill_router(), Mem(), lambda t, b: True, now=now, path=path, fetch=fetch)
    assert result == []
    assert calls == []
    mailwatch.scan(None, bill_router(), Mem(), lambda t, b: True, now=now, path=path, fetch=fetch, force=True)
    assert calls == [1]


def test_scan_skips_a_mail_the_model_fails_on_and_does_not_retry_it(tmp_path):
    path = tmp_path / "m.json"
    mem = Mem()
    router = Router(error=RuntimeError("model down"))
    fetch = lambda: [("a", "m1", "s", "t", "b")]  # noqa: E731
    sent = []
    result = mailwatch.scan(
        None, router, mem, lambda t, b: sent.append(b), now=TODAY.timestamp(), path=path, fetch=fetch
    )
    assert result == []
    assert mem.added == [] and sent == []
    assert json.loads(path.read_text(encoding="utf-8"))["seen"] == ["m1"]
    router.error = None
    router.content = bill_router().content
    mailwatch.scan(None, router, mem, lambda t, b: True, now=TODAY.timestamp(), path=path, fetch=fetch, force=True)
    assert len(router.calls) == 1 and mem.added == []


def test_scan_adds_the_reminder_and_notifies_once(tmp_path):
    mem = Mem()
    sent = []
    fetch = lambda: [("a", "m1", "s", "t", "b"), ("a", "m1", "s", "t", "b")]  # noqa: E731
    added = mailwatch.scan(
        None,
        bill_router(),
        mem,
        lambda t, b: sent.append((t, b)),
        now=TODAY.timestamp(),
        path=tmp_path / "m.json",
        fetch=fetch,
    )
    assert added == ["Fatura son ödeme 10.11."]
    assert mem.added == [("Fatura son ödeme 10.11.", datetime(2026, 11, 8, 10).timestamp(), "remind")]
    ((title, body),) = sent
    assert title == mailwatch._("Reminder set from an email")
    assert body == "Fatura son ödeme 10.11.\n" + mailwatch._("Tell me if you want it on the calendar too.")


def test_scan_keeps_the_last_500_seen_ids_and_other_state(tmp_path):
    path = tmp_path / "m.json"
    old = [f"{i:04d}" for i in range(600)]
    path.write_text(json.dumps({"last": 1.0, "seen": old, "other": "x"}), encoding="utf-8")
    now = TODAY.timestamp()
    mailwatch.scan(
        None, Router(), Mem(), lambda t, b: True, now=now, path=path, fetch=lambda: [("a", "9999", "", "", "")]
    )
    st = json.loads(path.read_text(encoding="utf-8"))
    assert st["last"] == now and st["other"] == "x"
    assert len(st["seen"]) == 500 and st["seen"][-1] == "9999" and st["seen"][0] == "0101"


def test_scan_reads_an_unreadable_state_file_as_empty(tmp_path):
    path = tmp_path / "m.json"
    path.write_text("{broken", encoding="utf-8")
    calls = []
    mailwatch.scan(
        None, Router(), Mem(), lambda t, b: True, now=TODAY.timestamp(), path=path, fetch=lambda: calls.append(1) or []
    )
    assert calls == [1] and json.loads(path.read_text(encoding="utf-8"))["seen"] == []


def test_scan_creates_the_folder_and_survives_a_write_error(tmp_path, monkeypatch):
    path = tmp_path / "deep" / "m.json"
    mailwatch.scan(None, Router(), Mem(), lambda t, b: True, now=TODAY.timestamp(), path=path, fetch=lambda: [])
    assert path.is_file()

    def no_write(self, *a, **k):
        raise OSError("read-only")

    monkeypatch.setattr(type(path), "write_text", no_write)
    added = mailwatch.scan(
        None,
        bill_router(),
        Mem(),
        lambda t, b: True,
        now=TODAY.timestamp(),
        path=tmp_path / "ro" / "m.json",
        fetch=lambda: [("a", "m1", "s", "t", "b")],
    )
    assert added == ["Fatura son ödeme 10.11."]


def test_scan_uses_the_default_state_path(tmp_path, monkeypatch):
    monkeypatch.setattr(mailwatch, "alice_home", lambda: tmp_path)
    mailwatch.scan(None, Router(), Mem(), lambda t, b: True, now=TODAY.timestamp(), fetch=lambda: [])
    assert (tmp_path / "mailwatch.json").is_file()
