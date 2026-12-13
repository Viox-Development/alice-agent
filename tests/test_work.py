"""Duet's Tasks and Create for ALICE (alice/work.py): suggestions, the files ALICE made, task chats."""

import json

import pytest

from alice import work
from alice.config import alice_home


def test_suggestion_is_listed_once_and_taken():
    a = work.add_suggestion("Update the F16 document", "Update F16.docx with the latest numbers.", "it is a week old")
    b = work.add_suggestion("update the f16 document", "New prompt.")  # same title: refreshed, not listed twice
    assert a["id"] == b["id"]
    rows = work.list_suggestions()
    assert len(rows) == 1 and rows[0]["prompt"] == "New prompt."
    assert work.take_suggestion(a["id"])["title"] == "Update the F16 document"
    assert work.list_suggestions() == []
    assert work.take_suggestion(a["id"]) is None


def test_suggestion_needs_title_and_prompt():
    with pytest.raises(ValueError):
        work.add_suggestion("  ", "do it")
    with pytest.raises(ValueError):
        work.add_suggestion("A title", "")


def test_created_backfills_earlier_sent_files_then_records_new_ones(tmp_path):
    old = tmp_path / "old.docx"
    old.write_bytes(b"x" * 10)
    sessions = alice_home() / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "20260101-000000.json").write_text(json.dumps({"messages": [
        {"role": "tool", "tool_call_id": "1", "content": "ok", "_files": [{"path": str(old), "name": "old.docx", "size": 10}]},
    ]}), encoding="utf-8")
    new = tmp_path / "new.md"
    new.write_text("hi", encoding="utf-8")
    work.record_created([{"path": str(new), "name": "new.md", "size": 2}], "sid1")
    rows = work.list_created()
    assert [r["name"] for r in rows] == ["new.md", "old.docx"]  # the earlier file was gathered, the new one is on top
    assert rows[1]["sid"] == "20260101-000000"
    assert work.archive_created(str(old))
    assert [r["name"] for r in work.list_created()] == ["new.md"]
    new.unlink()
    assert work.list_created() == []  # a file deleted since has nothing to open


def test_list_tasks_reads_state_steps_and_answer(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "t1.json").write_text(json.dumps({"messages": [
        {"role": "user", "content": "make a note"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "a"}, {"id": "b"}]},
        {"role": "assistant", "content": "Done: the note is on the desktop."},
    ]}), encoding="utf-8")
    meta = {"t1": {"title": "Note", "task": work.task_meta("main")}, "t2": {"title": "Archived", "task": {"archived": 1}},
            "c": {"title": "a plain chat"}}
    rows = work.list_tasks(meta, set(), sessions)
    assert [(r["id"], r["state"], r["steps"]) for r in rows] == [("t1", "ready", 2)]
    assert rows[0]["summary"] == "Done: the note is on the desktop." and rows[0]["parent"] == "main"
    assert work.list_tasks(meta, {"t1"}, sessions)[0]["state"] == "running"
    assert {r["id"] for r in work.list_tasks(meta, set(), sessions, include_archived=True)} == {"t1", "t2"}
