"""Focus and Prism (alice/work.py): suggestions, the files ALICE made, task chats."""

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


def test_archived_tasks_come_back_as_done_with_when_they_were_archived(tmp_path):
    # the phone's Archived page (#986) lists exactly these: state "done", newest "archived" first
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    meta = {"t1": {"title": "Old", "task": {"archived": 100.0}}, "t2": {"title": "Newer", "task": {"archived": 200.0}},
            "t3": {"title": "Open", "task": work.task_meta("main")}}
    rows = {r["id"]: r for r in work.list_tasks(meta, set(), sessions, include_archived=True)}
    assert (rows["t1"]["state"], rows["t1"]["archived"]) == ("done", 100.0)
    assert (rows["t2"]["state"], rows["t2"]["archived"]) == ("done", 200.0)
    assert rows["t3"]["state"] == "ready" and not rows["t3"]["archived"]
    # an archived task that is still running stays "running", so it is not listed as done
    assert {r["id"]: r["state"] for r in work.list_tasks(meta, {"t1"}, sessions, include_archived=True)}["t1"] == "running"


def test_day_cards_are_due_once_a_day(monkeypatch):
    import time as _t

    morning = _t.mktime((2026, 12, 13, 8, 30, 0, 0, 0, -1))
    afternoon = _t.mktime((2026, 12, 13, 14, 0, 0, 0, 0, -1))
    night = _t.mktime((2026, 12, 13, 3, 0, 0, 0, 0, -1))
    assert work.due_cards(night) == []
    assert work.due_cards(morning) == ["brief"]
    assert work.due_cards(afternoon) == ["brief", "tool"]
    monkeypatch.setattr(work, "_day", lambda ts=None: "2026-12-13")
    work.add_card("s1", 3, "brief", {"title": "Hey"})
    assert work.due_cards(afternoon) == ["tool"]
    work.add_card("s1", 5, "tool", {"key": "task"})
    assert work.due_cards(afternoon) == []


def test_tool_of_the_day_goes_round_and_answers_stick():
    i, t = work.next_tool()
    assert i == 0 and t["key"] == work.TOOLS_OF_DAY[0]["key"]
    card = work.add_card("s1", 2, "tool", {"key": t["key"]})
    assert work.next_tool()[0] == 1
    assert work.answer_card(card["id"], "  Not   now ")["answer"] == "Not now"
    assert work.feed_for("s1")[0]["answer"] == "Not now"
    assert work.feed_for("other") == []
    assert work.answer_card("nope", "x") is None


def test_greeting_follows_the_hour():
    import time as _t

    assert work.greeting("Hayat", _t.mktime((2026, 12, 13, 8, 0, 0, 0, 0, -1))).endswith(" Hayat")
    assert work.greeting("", _t.mktime((2026, 12, 13, 20, 0, 0, 0, 0, -1))) != work.greeting(
        "", _t.mktime((2026, 12, 13, 8, 0, 0, 0, 0, -1)))


def test_cards_sit_after_the_messages_they_followed():
    from alice.app.server import display_history

    msgs = [{"role": "system", "content": ""}, {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"}, {"role": "user", "content": "more"},
            {"role": "assistant", "content": "ok"}]
    cards = [{"id": "b", "kind": "brief", "after": 3, "ts": 1}, {"id": "t", "kind": "tool", "after": 99, "ts": 2}]
    items = display_history(msgs, cards=cards)
    kinds = [(it["type"], it.get("card", {}).get("id")) for it in items]
    assert kinds == [("user", None), ("assistant", None), ("card", "b"), ("user", None), ("assistant", None),
                     ("card", "t")]


def test_old_day_cards_keep_their_place_after_history_is_archived():
    from alice.app.server import display_history

    archive = [{"role": "user", "content": "old"}, {"role": "assistant", "content": "old reply"}]
    messages = [{"role": "system", "content": ""}, {"role": "user", "content": "new"},
                {"role": "assistant", "content": "new reply"}]
    cards = [{"id": "brief", "kind": "brief", "after": 2, "ts": 1},
             {"id": "tool", "kind": "tool", "after": 99, "ts": 2}]

    items = display_history(messages, archive=archive, cards=cards)
    kinds = [(it["type"], it.get("text"), it.get("card", {}).get("id")) for it in items]
    assert kinds == [("user", "old", None), ("assistant", "old reply", None), ("card", None, "brief"),
                     ("user", "new", None), ("assistant", "new reply", None), ("card", None, "tool")]


def test_everything_is_one_main_chat():
    assert work.main_sid() == ""
    meta = {"c1": {"channel": {"purpose": "x"}}, "t1": {"task": {"parent": "m"}}}
    assert work.pick_main(["c1", "t1", "s9", "s1"], meta) == "s9"  # newest plain chat
    assert work.pick_main(["c1"], meta) == ""
    work.set_main("s9")
    assert work.main_sid() == "s9"


def test_marking_a_task_done_is_not_undone_by_a_field_written_at_the_same_time(monkeypatch):
    import threading

    from alice import session, work

    sid = "20261219-210000-race"
    session.set_meta(sid, task={"parent": "p", "started": 1.0})
    real, other = session._read_meta, []

    def read_then_let_the_user_in():
        data = real()
        if not other:
            other.append(threading.Thread(target=session.set_meta, args=(sid,),
                                          kwargs={"task": {"parent": "p", "started": 1.0, "archived": 2.0}}))
            other[0].start()
            other[0].join(0.3)
        return data

    monkeypatch.setattr(session, "_read_meta", read_then_let_the_user_in)
    work.update_task(sid, goal="ship it")
    other[0].join(5)
    assert session.load_meta()[sid]["task"].get("archived") == 2.0


def test_chat_search_finds_letters_written_as_two_characters():
    import unicodedata

    from alice.tools.base import ToolContext
    from alice.tools.worktools import Chats
    from alice import session

    said = unicodedata.normalize("NFD", "İstanbul uçuşu cuma günü")
    session.save("20261219-210000-nfd1", [{}, {"role": "user", "content": said}], alice_home())
    out = Chats().run(ToolContext(cwd=alice_home(), config=None), "search", query="istanbul uçuşu")
    assert "20261219-210000-nfd1" in out.text
