"""anticipate: one broken chat file or state entry must not stop the morning preparation for good."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from alice import anticipate as a


def chats(folder, bad: object) -> None:
    folder.mkdir(exist_ok=True)
    for d in (1, 2, 3):
        (folder / f"202610{d:02d}-070000.json").write_text(
            json.dumps({"messages": [{"role": "user", "content": "what's on my calendar"}]}), encoding="utf-8")
    (folder / "20261003-090000.json").write_text(json.dumps(bad), encoding="utf-8")


@pytest.mark.parametrize("bad", [
    {"messages": ["just text"]},
    {"messages": [None, {"role": "user", "content": "hi"}]},
    {"messages": "a string"},
    {"messages": {"role": "user"}},
    {"messages": 5},
])
def test_session_lines_skip_a_broken_chat_file(tmp_path, bad):
    chats(tmp_path, bad)
    lines = a.session_lines(tmp_path)
    assert len([ln for ln in lines if "calendar" in ln]) == 3


def test_a_broken_chat_file_does_not_stop_the_morning_plan(tmp_path):
    (tmp_path / "voice.log").write_text("", encoding="utf-8")
    chats(tmp_path / "sessions", {"messages": ["just text"]})
    m = a.Morning(cfg=None, log=tmp_path / "voice.log", path=tmp_path / "s.json", fetch={"program": lambda: "lesson"})
    assert m.check(datetime(2026, 10, 4, 6, 50)) == {"program": "lesson"}


@pytest.mark.parametrize("bad", ["yesterday", ["x"], 3])
def test_a_broken_morning_entry_is_replaced(tmp_path, bad):
    (tmp_path / "voice.log").write_text("", encoding="utf-8")
    chats(tmp_path / "sessions", {"messages": []})
    a.save_state({"morning": bad}, tmp_path / "s.json")
    m = a.Morning(cfg=None, log=tmp_path / "voice.log", path=tmp_path / "s.json", fetch={"program": lambda: "lesson"})
    assert m.check(datetime(2026, 10, 4, 6, 50)) == {"program": "lesson"}
    assert a.load_state(tmp_path / "s.json")["morning"]["day"] == "2026-10-04"


@pytest.mark.parametrize("bad", ["yesterday", ["x"], {"day": "2026-10-04", "answers": "sunny"}])
def test_ready_line_of_a_broken_entry_is_empty(tmp_path, bad):
    a.save_state({"morning": bad}, tmp_path / "s.json")
    assert a.ready_line(datetime(2026, 10, 4, 8), tmp_path / "s.json") == ""
