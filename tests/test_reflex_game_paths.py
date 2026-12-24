"""Game session corner cases: broken JSON from the model, a full lesson file, malformed lessons and turn rows, and a
model that fails during discovery or planning. The model is a fake; the files live in a temp folder."""

from __future__ import annotations

import pytest

from alice.reflex import game as game_mod
from alice.reflex.game import GameSession, _json_block, discover, plan_move


def broken(messages):
    raise RuntimeError("the model is down")


@pytest.mark.parametrize("text", ['{"move": "x",}', '{"a": 1} then {"b": 2}', "", None])
def test_answers_without_one_valid_json_object_give_nothing(text):
    assert _json_block(text) == {}


def test_json_object_inside_a_code_block_is_read():
    assert _json_block('```json\n{"move": "Click Draw"}\n```') == {"move": "Click Draw"}


def test_the_lesson_file_keeps_the_best_scored_newest_lessons(tmp_path, monkeypatch):
    monkeypatch.setattr(game_mod, "LESSONS_MAX", 2)
    sess = GameSession.open(tmp_path, "Klondike")
    sess.apply({"add": [{"do": "Old rule."}, {"do": "Newer rule."}]}, source="prior")
    sess.apply({"confirm": ["l1"]})
    sess.apply({"add": [{"do": "Newest rule."}]}, source="prior")
    # l1 was confirmed (score 1); of the two unconfirmed ones (score 0) the newer is kept.
    assert [r["do"] for r in sess.lessons()] == ["Old rule.", "Newest rule."]


def test_lessons_added_in_the_same_clock_tick_keep_the_later_one(tmp_path, monkeypatch):
    # Windows' clock can return the same time for lessons added back to back; the later one still counts as newer.
    monkeypatch.setattr(game_mod, "LESSONS_MAX", 2)
    monkeypatch.setattr(game_mod.time, "time", lambda: 1000.0)
    sess = GameSession.open(tmp_path, "Klondike")
    sess.apply({"add": [{"do": "Old rule."}, {"do": "Newer rule."}]}, source="prior")
    sess.apply({"confirm": ["l1"]})
    sess.apply({"add": [{"do": "Newest rule."}]}, source="prior")
    assert [r["do"] for r in sess.lessons()] == ["Old rule.", "Newest rule."]


def test_malformed_new_lessons_are_skipped(tmp_path):
    sess = GameSession.open(tmp_path, "Klondike")
    done = sess.apply({"add": ["Click Draw", {"trigger": "Draw"}, {"do": "   "}, {"do": "Click Draw."}]},
                      source="prior")
    assert done["add"] == 1 and [r["do"] for r in sess.lessons()] == ["Click Draw."]


def test_broken_rows_in_the_files_are_skipped(tmp_path):
    sess = GameSession.open(tmp_path, "Klondike")
    sess.record("draw a card", "done", 1, "drew the 4 of clubs")
    with sess.turns_path.open("a", encoding="utf-8") as f:
        f.write("{not json\n[1, 2]\n")
    sess.record("move the 4", "done", 1, "moved it")
    assert [t["turn"] for t in sess.turns()] == [1, 2]
    got = GameSession.open(tmp_path, "Klondike")
    assert got.turn == 2


def test_discovery_without_a_working_model_gives_nothing():
    assert discover(broken, "Klondike", ["Draw"], "Column 1: ace of spades") == {}


def test_planning_without_a_working_model_gives_no_move():
    assert plan_move(broken, "Klondike", "best move", "Column 1: ace of spades", [], []) == {}
