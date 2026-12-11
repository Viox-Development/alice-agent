"""A damaged state file does not stop the mail date watcher, a due date with a UTC offset is not lost, and a time
like 00:30 is shown in the reminder."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from alice.extras import mailwatch

TODAY = datetime(2026, 11, 2, 14)


class Router:
    def __init__(self, content='{"kind": "none"}'):
        self.content = content
        self.calls = 0

    def chat(self, *a, **k):
        self.calls += 1
        return SimpleNamespace(message={"content": self.content})


class Mem:
    def __init__(self):
        self.added: list = []

    def add_followup(self, text, due, kind):
        self.added.append((text, due, kind))


@pytest.mark.parametrize(
    "content",
    [
        "[]",
        "null",
        '"x"',
        "7",
        '{"last": "yesterday"}',
        '{"last": [1]}',
        '{"last": {}}',
        '{"seen": 5}',
        '{"seen": "abc"}',
        '{"last": Infinity}',
    ],
)
def test_a_damaged_state_file_does_not_stop_the_scan(content, tmp_path):
    path = tmp_path / "m.json"
    path.write_text(content, encoding="utf-8")
    router = Router('{"kind": "bill", "title": "Fatura", "due": "2026-11-10", "amount": null}')
    added = mailwatch.scan(
        None,
        router,
        Mem(),
        lambda t, b: True,
        now=TODAY.timestamp(),
        path=path,
        fetch=lambda: [("a", "m1", "s", "t", "b")],
    )
    assert added == ["Fatura son ödeme 10.11."]
    st = json.loads(path.read_text(encoding="utf-8"))
    assert st["last"] == TODAY.timestamp() and st["seen"] == ["m1"]


def test_load_state_keeps_good_values_and_drops_bad_seen_entries(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"last": "123.5", "seen": ["a", 3, None, "b"], "other": 1}), encoding="utf-8")
    assert mailwatch.load_state(path) == {"last": 123.5, "seen": ["a", "b"], "other": 1}
    assert mailwatch.load_state(tmp_path / "missing.json") == {"last": 0.0, "seen": []}


def test_a_due_date_with_an_offset_is_kept_in_local_time():
    due = datetime(2026, 11, 5, 23, 59, tzinfo=timezone(timedelta(hours=3)))
    router = Router(json.dumps({"kind": "date", "title": "Ödev", "due": due.isoformat()}))
    item = mailwatch.extract(router, "s", "t", "b", TODAY)
    assert item is not None and item["due"] == due.astimezone().replace(tzinfo=None)
    assert item["due"].tzinfo is None


def test_a_mail_with_an_offset_due_date_becomes_a_reminder(tmp_path):
    router = Router('{"kind": "date", "title": "Ödev", "due": "2026-11-05T12:00:00+00:00"}')
    mem = Mem()
    added = mailwatch.scan(
        None,
        router,
        mem,
        lambda t, b: True,
        now=TODAY.timestamp(),
        path=tmp_path / "m.json",
        fetch=lambda: [("a", "m1", "s", "t", "b")],
    )
    assert len(added) == 1 and added[0].startswith("Ödev: 05.11") and len(mem.added) == 1


def test_a_time_just_after_midnight_is_shown():
    item = {"kind": "date", "title": "Ödev", "due": datetime(2026, 11, 5, 0, 30), "amount": ""}
    assert mailwatch.reminder_text(item) == "Ödev: 05.11 00:30."
    bill = {"kind": "bill", "title": "Kart", "due": datetime(2026, 11, 5, 0, 15), "amount": "5 TL"}
    assert mailwatch.reminder_text(bill) == "Kart son ödeme 05.11 00:15, 5 TL."


def test_a_date_without_a_time_still_shows_only_the_day():
    item = {"kind": "date", "title": "Sınav", "due": datetime(2026, 11, 5), "amount": ""}
    assert mailwatch.reminder_text(item) == "Sınav: 05.11."
