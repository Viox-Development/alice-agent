"""Edge paths of the standing tasks (alice/core/tasks.py): bad triggers, broken rows, trigger corners, the GitHub
fetch, the agent tools and the runner's guards. No network and no real model."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice.core import tasks
from alice.core.store import Store
from alice.core.tasks import Task, TaskAsk, TaskBook, TaskRunner, Triggers, check_trigger, describe_trigger


@pytest.fixture
def book(tmp_path):
    b = TaskBook(tmp_path / "t.db")
    yield b
    b.close()


def sync_runner(book, agent, **kw):
    sent = []
    r = TaskRunner(book, agent, notify=lambda *a: sent.append(a), **kw)
    r.sync = True
    return r, sent


# ------------------------------------------------------------------ validation and descriptions
@pytest.mark.parametrize(
    "trigger",
    [
        {"type": "metric", "metric": "pc.cpu"},  # no op
        {"type": "metric", "op": ">"},  # no metric
        {"type": "event"},  # nothing to match
        {"type": "folder", "path": "  "},
    ],
)
def test_bad_triggers_are_refused(trigger):
    with pytest.raises(ValueError):
        check_trigger(trigger)


def test_trigger_must_be_an_object():
    with pytest.raises(ValueError):
        Task("a", "b", trigger=["schedule"])


def test_describe_trigger_corners():
    assert describe_trigger({"type": "schedule", "cron": "not a cron"}) == "not a cron"
    assert "/tmp/dl" in describe_trigger({"type": "folder", "path": "/tmp/dl"})
    assert describe_trigger({"type": "metric", "metric": "m", "op": ">", "threshold": 3, "duration": 120}).endswith(
        "2 dk boyunca"
    )
    assert describe_trigger({"type": "github", "repo": "a/b", "what": "pulls"}) == "a/b deposunda yeni PR"
    assert describe_trigger({"type": "manual"}) == "elle"


# ------------------------------------------------------------------ book
def test_book_without_wal_still_works(tmp_path, monkeypatch):
    real = sqlite3.connect

    class NoWal:
        def __init__(self, *a, **k):
            self._db = real(*a, **k)

        def execute(self, sql, *args):
            if "journal_mode" in sql:
                raise sqlite3.DatabaseError("not on this drive")
            return self._db.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._db, name)

    monkeypatch.setattr(tasks.sqlite3, "connect", NoWal)
    with TaskBook(tmp_path / "t.db") as b:
        t = b.save(Task("a", "b"))
        assert b.get(t.id).name == "a"


def test_broken_rows_do_not_hide_the_others(book):
    good = book.save(Task("iyi", "çalış"))
    rows = [
        ("bad1", json.dumps({"name": "", "responsibility": "x", "created": 1})),  # invalid task
        ("bad2", json.dumps({"name": "x", "responsibility": "y", "unknown": 1, "created": 2, "tools": 5})),
    ]
    for tid, data in rows:
        book._x("INSERT INTO tasks(id, data) VALUES (?, ?)", (tid, data))
    assert [t.id for t in book.list()] == [good.id]
    assert book.get("bad1") is None
    assert book.get("missing") is None


def test_rows_that_are_not_objects_do_not_break_the_list(book):
    good = book.save(Task("iyi", "çalış"))
    book._x("INSERT INTO tasks(id, data) VALUES (?, ?)", ("null", "null"))
    book._x("INSERT INTO tasks(id, data) VALUES (?, ?)", ("list", "[1, 2]"))
    assert [t.id for t in book.list()] == [good.id]
    assert book.get("null") is None
    assert book.get("list") is None


def test_broken_state_reads_as_empty(book):
    t = book.save(Task("a", "b"))
    book._x("UPDATE tasks SET state = 'not json' WHERE id = ?", (t.id,))
    assert book.state(t.id) == {}
    assert book.state("missing") == {}


def test_empty_note_is_not_remembered(book):
    t = book.save(Task("a", "b"))
    book.remember(t.id, "   \n ")
    assert "memory" not in book.state(t.id)
    book.remember(t.id, "kalsın")
    book.forget(t.id)
    assert book.state(t.id)["memory"] == []


# ------------------------------------------------------------------ triggers
def test_missed_schedule_without_catch_up_waits_for_next_time(book):
    t = book.save(
        Task(
            "Sabah",
            "özetle",
            trigger={"type": "schedule", "cron": "0 9 * * *", "catch_up": False},
            created=datetime(2026, 1, 1, 8, 0).timestamp(),
        )
    )
    later = datetime(2026, 1, 1, 15, 0).timestamp()
    assert Triggers(book).check(t, later) is None
    assert book.state(t.id)["last_fire"] == later


def test_metric_and_event_need_a_store(book):
    m = book.save(Task("m", "x", trigger={"type": "metric", "metric": "pc.cpu", "op": ">", "threshold": 1}))
    e = book.save(Task("e", "x", trigger={"type": "event", "kind": "flight"}))
    tr = Triggers(book)
    assert tr.check(m, time.time()) is None
    assert tr.check(e, time.time()) is None


def test_metric_with_a_plain_key(book):
    st = Store(":memory:")
    now = time.time()
    t = book.save(Task("CPU", "bak", trigger={"type": "metric", "metric": "pc.cpu", "op": ">", "threshold": 90}))
    tr = Triggers(book, st)
    st.add("pc.cpu", 40, ts=now - 5)
    assert tr.check(t, now) is None
    st.add("pc.cpu", 97, ts=now - 1)
    fire = tr.check(t, now)
    assert fire and fire.reason.startswith("pc.cpu = 97")


def test_event_kind_and_topic_filters(book):
    st = Store(":memory:")
    t = book.save(Task("Koç", "not yaz", trigger={"type": "event", "kind": "flight", "topic": "dcs"}))
    tr = Triggers(book, st)
    assert tr.check(t, time.time()) is None
    st.add_event("mail", "Uçuş değerlendirmesi", topic="dcs")  # other kind
    st.add_event("flight", "Uçuş değerlendirmesi", topic="wt")  # other topic
    assert tr.check(t, time.time()) is None
    st.add_event("flight", "Uçuş değerlendirmesi", "F-16", topic="dcs")
    fire = tr.check(t, time.time())
    assert fire and fire.items == ["Uçuş değerlendirmesi: F-16"]


def test_folder_trigger_on_a_missing_folder(book, tmp_path):
    t = book.save(Task("İndirilen", "düzenle", trigger={"type": "folder", "path": str(tmp_path / "yok")}))
    tr = Triggers(book)
    now = time.time()
    assert tr.check(t, now) is None
    assert tr.check(t, now + 10) is None  # polled less than a minute ago


def test_github_trigger_with_nothing_new(book):
    t = book.save(Task("Issue", "cevapla", trigger={"type": "github", "repo": "a/b", "every_minutes": 1}))
    tr = Triggers(book, github_fetch=lambda repo, what: [{"id": 3, "number": 3, "title": "x"}])
    now = time.time()
    assert tr.check(t, now) is None
    assert tr.check(t, now + 120) is None


def test_github_fetch_skips_pull_requests_and_sends_the_token(monkeypatch):
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return [
                {"number": 4, "title": "PR", "pull_request": {"url": "p4"}},
                {"number": 3, "title": None, "html_url": "u3", "body": "b" * 2000, "user": {"login": "ayse"}},
                {"number": 2},
            ]

    def get(url, params, headers, timeout):
        seen.update(url=url, params=params, headers=headers)
        return Resp()

    import httpx

    from alice.tools import github

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(github, "_token_candidates", lambda cfg: iter(["tok"]))
    out = tasks._github_fetch("a/b", "issues")
    assert seen["url"].endswith("/repos/a/b/issues") and seen["headers"]["Authorization"] == "Bearer tok"
    assert [i["id"] for i in out] == [3, 2]
    assert out[0]["title"] == "" and len(out[0]["body"]) == 1500 and out[0]["author"] == "ayse"
    assert out[1]["author"] == "" and out[1]["url"] == ""

    monkeypatch.setattr(github, "_token_candidates", lambda cfg: iter([]))
    tasks._github_fetch("a/b", "pulls")
    assert seen["url"].endswith("/repos/a/b/pulls") and "Authorization" not in seen["headers"]


def test_default_github_fetch_is_used(book, monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "_github_fetch", lambda repo, what, cfg=None: calls.append((repo, what, cfg)) or [])
    cfg = object()
    tr = Triggers(book, cfg=cfg)
    t = book.save(Task("Issue", "cevapla", trigger={"type": "github", "repo": "a/b", "what": "pulls"}))
    assert tr.check(t, time.time()) is None
    assert calls == [("a/b", "pulls", cfg)]


# ------------------------------------------------------------------ agent tools
def test_task_ask_stops_after_five():
    ctx = SimpleNamespace(state={})
    tool = TaskAsk()
    for i in range(5):
        assert not tool.run(ctx, title=f"t{i}", action="a").is_error
    res = tool.run(ctx, title="t5", action="a")
    assert res.is_error and len(ctx.state["task_asks"]) == 5


# ------------------------------------------------------------------ runner
def test_run_now_fires_on_next_tick(book):
    calls = []
    r, _sent = sync_runner(book, lambda *a: calls.append(a) or "tamam")
    t = book.save(Task("Elle", "çalış"))
    assert r.tick() == []
    r.run_now(t.id)
    assert r.tick() == [t.id] and len(calls) == 1


def test_a_running_key_is_not_started_twice(book):
    r, _sent = sync_runner(book, lambda *a: "")
    r.running.add("k")
    assert r._start("k", lambda: None) is False


def test_runs_go_to_a_background_thread(book):
    done = threading.Event()
    r = TaskRunner(book, lambda *a: "")
    assert r._start("k", done.set) is True
    assert done.wait(5)
    for _ in range(100):
        if "k" not in r.running:
            break
        time.sleep(0.01)
    assert "k" not in r.running


def test_followup_already_claimed_does_nothing(book):
    calls = []
    r, _sent = sync_runner(book, lambda *a: calls.append(a) or "")
    t = book.save(Task("a", "b"))
    a = book.answer(book.ask(t.id, "Gönderilsin mi?", action="gönder").id, "approve")
    assert book.claim(a.id, "approved")  # another core took it first
    r._followup(a)
    assert calls == [] and book.approval(a.id).status == "running"


def test_followup_for_a_deleted_task_fails_the_approval(book):
    r, _sent = sync_runner(book, lambda *a: "")
    t = book.save(Task("a", "b"))
    ap = book.ask(t.id, "Silinsin mi?", action="sil")
    a = book.answer(ap.id, "approve")
    book._x("DELETE FROM tasks WHERE id = ?", (t.id,))  # gone without the cleanup remove() does
    r._followup(a)
    done = book.approval(a.id)
    assert done.status == "failed" and done.result == "the task was deleted"
