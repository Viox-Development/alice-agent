"""Edge paths of the tasks page (alice/app/tasks_panel.py) that the main task tests do not reach."""

from __future__ import annotations

import pytest

from alice.app import tasks_panel as tp
from alice.core.tasks import TaskBook


@pytest.fixture
def book(tmp_path):
    b = TaskBook(tmp_path / "t.db")
    yield b
    b.close()


def _task(panel: tp.TasksPanel) -> str:
    r = panel.action("create", {"name": "Disk", "responsibility": "watch the disk", "trigger": {"type": "manual"}})
    assert r["ok"], r
    return r["task"]["id"]


class _Router:
    def __init__(self, text):
        self.text, self.calls = text, []

    def chat(self, role, msgs, **kw):
        self.calls.append((role, msgs, kw))

        class Res:
            text = self.text

        return Res()


def test_book_is_opened_lazily_and_kept(monkeypatch, tmp_path):
    made = []

    def fake_book():
        made.append(TaskBook(tmp_path / "lazy.db"))
        return made[-1]

    monkeypatch.setattr(tp, "TaskBook", fake_book)
    p = tp.TasksPanel()
    assert made == []
    assert p.book is p.book and len(made) == 1
    made[0].close()


def test_log_of_a_missing_task(book):
    assert tp.TasksPanel(book=book).log("nope") == {"ok": False, "error": "no such task"}


def test_approvals_lists_the_pending_inbox(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    a = book.ask(tid, "Delete the old logs?")
    assert [x["id"] for x in p.approvals()["approvals"]] == [a.id]
    p.action("answer", {"id": a.id, "decision": "reject"})
    assert p.approvals() == {"approvals": []}


@pytest.mark.parametrize("name", ["nope", "_fields", "__init__", "fields", "", "_create"])
def test_unknown_or_private_actions_are_refused(book, name):
    r = tp.TasksPanel(book=book).action(name, {"name": "x"})
    assert r == {"ok": False, "error": f"unknown action: {name}"}
    assert book.list() == []


def test_every_action_has_a_handler():
    for name in tp.ACTIONS:
        assert callable(getattr(tp.TasksPanel, f"_{name}"))


def test_missing_keys_and_empty_errors_become_readable(book, monkeypatch):
    p = tp.TasksPanel(book=book)
    assert p.action("update", {}) == {"ok": False, "error": "id"}

    def boom(task_id):
        raise ValueError("")

    monkeypatch.setattr(book, "remove", boom)
    assert p.action("remove", {"id": "x"}) == {"ok": False, "error": "ValueError"}


def test_create_from_an_unknown_template(book):
    r = tp.TasksPanel(book=book).action("create", {"template": "no-such-template"})
    assert r == {"ok": False, "error": "no such template"}
    assert book.list() == []


def test_update_enable_and_run_on_a_missing_task(book):
    p = tp.TasksPanel(book=book)
    assert p.action("update", {"id": "nope", "name": "x"}) == {"ok": False, "error": "no such task"}
    assert p.action("enable", {"id": "nope"}) == {"ok": False, "error": "no such task"}
    assert p.action("run", {"id": "nope"}) == {"ok": False, "error": "no such task"}


def test_update_with_the_same_trigger_keeps_the_state(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    book.set_state(tid, seen=["a"])
    r = p.action("update", {"id": tid, "name": "Disk 2", "trigger": {"type": "manual"}})
    assert r["ok"] and r["task"]["name"] == "Disk 2"
    assert book.state(tid)["seen"] == ["a"]


def test_enable_logs_pause_and_resume(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    assert p.action("enable", {"id": tid, "enabled": False})["task"]["enabled"] is False
    assert p.action("enable", {"id": tid})["task"]["enabled"] is True
    texts = [e["text"] for e in book.entries(tid, 10)]
    assert "paused" in texts and "devam ettirildi" in texts


def test_forget_clears_memory_and_logs(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    book.remember(tid, "the disk was 91% full")
    assert book.state(tid)["memory"]
    assert p.action("forget", {"id": tid}) == {"ok": True}
    assert book.state(tid)["memory"] == []
    assert "memory cleared" in [e["text"] for e in book.entries(tid, 10)]


def test_remove_reports_whether_it_existed(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    assert p.action("remove", {"id": tid}) == {"ok": True}
    assert p.action("remove", {"id": tid}) == {"ok": False}


@pytest.mark.parametrize("text", ["", "   ", None])
def test_parse_needs_text(book, text):
    r = tp.TasksPanel(router=_Router("{}"), book=book).action("parse", {"text": text})
    assert r == {"ok": False, "error": "write what you want it to do"}


def test_parse_needs_a_model(book):
    assert tp.TasksPanel(book=book).action("parse", {"text": "watch the disk"}) == {"ok": False, "error": "model yok"}


@pytest.mark.parametrize("reply", ["no json here", "[1, 2]", '"just a string"'])
def test_parse_refuses_a_reply_that_is_not_a_task(book, reply):
    r = tp.TasksPanel(router=_Router(reply), book=book).action("parse", {"text": "watch the disk"})
    assert r == {"ok": False, "error": "the model did not return a task"}


def test_parse_fills_gaps_with_safe_defaults(book):
    router = _Router('{"trigger": "every day", "tools": null, "role": "admin"}')
    r = tp.TasksPanel(router=router, book=book).action("parse", {"text": "  keep an eye on the downloads folder  "})
    assert r["ok"], r
    d = r["draft"]
    assert d["name"] == "keep an eye on the downloads folder"[:40]
    assert d["responsibility"] == "keep an eye on the downloads folder"
    assert d["trigger"] == {"type": "manual"} and d["tools"] == [] and d["role"] == "brain"
    assert d["permission"] == "read" and r["when"]
    role, msgs, kw = router.calls[0]
    assert role == "fast" and kw == {"temperature": 0, "max_tokens": 700}
    assert "keep an eye on the downloads folder" in msgs[0]["content"]
    assert book.list() == []  # parse only fills the form; nothing is saved


def test_view_shows_tasks_inbox_answered_and_core_state(book, monkeypatch):
    from alice.core import service

    monkeypatch.setattr(service, "read_state", lambda: {"running": True})
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    pending = book.ask(tid, "Clean the downloads folder?")
    done = book.ask(tid, "Empty the bin?")
    p.action("answer", {"id": done.id, "decision": "approve"})
    v = p.view()
    assert [t["id"] for t in v["tasks"]] == [tid]
    assert [a["id"] for a in v["approvals"]] == [pending.id]
    assert [a["id"] for a in v["answered"]] == [done.id] and v["answered"][0]["task"] == "Disk"
    assert v["core"] is True and v["templates"] and "manual" in v["triggers"]
    assert v["groups"] == sorted(v["groups"]) and v["roles"] and v["permissions"]

    monkeypatch.setattr(service, "read_state", lambda: {})
    assert tp.TasksPanel(book=book).view()["core"] is False


def test_log_of_a_task_with_its_approvals(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    a = book.ask(tid, "Clean the downloads folder?")
    r = p.log(tid)
    assert r["ok"] and r["task"]["id"] == tid
    assert any("task created" in e["text"] for e in r["log"])
    assert [x["id"] for x in r["approvals"]] == [a.id] and r["approvals"][0]["task"] == "Disk"


def test_a_new_trigger_starts_the_task_clean(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    book.set_state(tid, seen=["a"], armed=1, polled=5)
    r = p.action("update", {"id": tid, "trigger": {"type": "github", "repo": "me/app", "what": "issues"}})
    assert r["ok"], r
    st = book.state(tid)
    assert st["seen"] is None and st["armed"] is None and st["polled"] == 0
    assert "task edited" in [e["text"] for e in book.entries(tid, 10)]


def test_run_now_marks_the_task(book):
    p = tp.TasksPanel(book=book)
    tid = _task(p)
    book.set_state(tid, last_fire=123)
    assert p.action("run", {"id": tid}) == {"ok": True}
    assert book.state(tid)["run_now"] is True and book.state(tid)["last_fire"] == 0
    assert "run now requested" in [e["text"] for e in book.entries(tid, 10)]
