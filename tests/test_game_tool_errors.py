"""The game tool's argument checks and how it handles a screen it cannot read (no move from an error message)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.config import alice_home
from alice.reflex.game import BOARD_ERROR, GameSession
from alice.tools import game as game_mod
from alice.tools.base import ToolContext, ToolError
from alice.tools.game import SCREEN_ERROR, STATE_KEY, Game


class BrokenObserver:
    def __init__(self, *a, **k):
        self.calls = 0

    def screen(self, goal):
        self.calls += 1
        raise OSError("window is minimised")


class Shot:
    def __init__(self, *a, **k):
        pass

    def screen(self, goal):
        return SimpleNamespace(items=[], image="IMG")


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=None)


@pytest.fixture
def sess(ctx):
    s = GameSession.open(alice_home(), "Solitaire")
    s.add_note("known game")  # skip discovery on start
    ctx.state[STATE_KEY] = s
    return s


# ------------------------------------------------------------------------------- arguments
def test_start_needs_a_game_name(ctx):
    with pytest.raises(ToolError, match="needs game"):
        Game().run(ctx, "start", game="  ")


def test_actions_need_an_open_session(ctx):
    for action in ("look", "play", "turn", "note", "status"):
        with pytest.raises(ToolError, match="no open game session"):
            Game().run(ctx, action)


def test_note_added_once(ctx, sess):
    t = Game()
    assert t.run(ctx, "note", note="Kings go on empty columns.").text == "note added"
    assert t.run(ctx, "note", note="Kings go on empty columns.").text == "the note is empty or already there"
    assert t.run(ctx, "note", note="  ").text == "the note is empty or already there"


def test_unknown_action_and_turn_without_goal(ctx, sess):
    with pytest.raises(ToolError, match="unknown action: jump"):
        Game().run(ctx, "jump")
    with pytest.raises(ToolError, match="turn needs goal"):
        Game().run(ctx, "turn", goal="   ")


def test_play_and_turn_need_the_decision_engine(ctx, sess):
    with pytest.raises(ToolError, match="decision engine"):
        Game().run(ctx, "play")
    with pytest.raises(ToolError, match="decision engine"):
        Game()._turn(ctx, sess, "end the turn", 5)


def test_chat_needs_a_router(ctx):
    assert Game._chat(ctx) is None
    seen = []
    ctx.router = SimpleNamespace(chat=lambda role, m, **k: seen.append((role, k)) or SimpleNamespace(text="ok"))
    assert Game._chat(ctx, "vision", 99, 0.5)([{"role": "user", "content": "x"}]) == "ok"
    assert seen == [("vision", {"temperature": 0.5, "max_tokens": 99})]


# ------------------------------------------------------------------------------- unreadable screen
def test_start_goes_on_when_the_first_screen_cannot_be_read(ctx, monkeypatch):
    monkeypatch.setattr("alice.reflex.observers.DesktopObserver", BrokenObserver)
    out = Game().run(ctx, "start", game="New Game", title="New").text
    assert "could not read the first screen (window is minimised)" in out
    assert ctx.state[STATE_KEY].title == "New"


def test_look_reports_a_screen_error_as_an_error(ctx, sess):
    sess.observer = BrokenObserver()
    r = Game().run(ctx, "look")
    # Before: the error text came back as the board with is_error False.
    assert r.is_error and r.text == f"{SCREEN_ERROR}window is minimised)"


def test_look_without_a_vision_model(ctx, sess):
    sess.observer = Shot()
    r = Game().run(ctx, "look")
    assert r.is_error and r.text == "could not read the board (no vision model)"


def test_look_returns_the_board(ctx, sess, monkeypatch):
    sess.observer = Shot()
    monkeypatch.setattr("alice.reflex.game.look_board", lambda ask, game, image, lessons: f"{game}: {image}")
    r = Game().run(ctx, "look")
    assert not r.is_error and r.text == "Solitaire: IMG"


def test_play_makes_no_move_when_the_screen_cannot_be_read(ctx, sess, monkeypatch):
    sess.apply({"add": [{"trigger": "", "do": "Aces go up.", "kind": "rule"}]}, source="prior")
    sess.observer = BrokenObserver()
    ctx.decider, ctx.router = object(), SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text="{}"))
    planned, turned = [], []
    monkeypatch.setattr("alice.reflex.game.plan_move", lambda *a, **k: planned.append(a) or {"move": "click"})
    monkeypatch.setattr(Game, "_turn", lambda self, *a, **k: turned.append(a))
    r = Game().run(ctx, "play")
    # Before: the error text went to the planner as the board, and a move could be made from it.
    assert r.is_error and r.text == f"no move could be chosen: {SCREEN_ERROR}window is minimised)"
    assert planned == [] and turned == [] and sess.observer.calls == 1


def test_play_with_no_plan_shows_the_board(ctx, sess, monkeypatch):
    sess.apply({"add": [{"trigger": "", "do": "Aces go up.", "kind": "rule"}]}, source="prior")
    sess.observer = Shot()
    ctx.decider, ctx.router = object(), object()
    monkeypatch.setattr("alice.reflex.game.look_board", lambda *a, **k: "Column 1: ace of spades")
    monkeypatch.setattr("alice.reflex.game.plan_move", lambda *a, **k: {})
    r = Game().run(ctx, "play")
    assert r.is_error and r.text.startswith("no move could be chosen (no board or plan)")
    assert "Column 1: ace of spades" in r.text


def test_board_after_the_move_is_not_an_error_message(ctx, sess, monkeypatch):
    from alice.reflex import agent as agent_mod
    from alice.reflex import game as reflex_game
    from alice.reflex.loop import ReflexResult

    class Agent:
        def __init__(self, *a, **k):
            self.evidence, self.last = [], None

        def run(self, goal, max_steps, notes):
            return ReflexResult("done", 1, "clicked", [], goal, "desktop")

    seen = {}

    def reflect(chat, game, goal, status, reason, evidence, lessons, visible, intent=None, board_after=""):
        seen["board_after"] = board_after
        return "moved the ace", {"expected_happened": True}

    sess.observer = BrokenObserver()
    ctx.decider, ctx.router = object(), object()
    emitted = []
    ctx.emit = emitted.append
    monkeypatch.setattr(agent_mod, "ScreenAgent", Agent)
    monkeypatch.setattr(agent_mod, "make_translator", lambda router: None)
    monkeypatch.setattr("alice.reflex.loop.make_text_writer", lambda router: None)
    monkeypatch.setattr(reflex_game, "reflect", reflect)
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: None)
    r = Game()._turn(ctx, sess, "Move the ace", 5, intent={"move": "Move the ace", "why": "free", "expect": "up"})
    assert seen["board_after"] == "" and "board now" not in r.text
    assert emitted == [f"{SCREEN_ERROR}window is minimised)"]
    assert "move: Move the ace" in r.text and not r.is_error


# ------------------------------------------------------------------------------- the vision model fails
class Frame(Shot):
    def screen(self, goal):
        from PIL import Image

        return SimpleNamespace(items=[SimpleNamespace(label="Draw")], image=Image.new("RGB", (64, 48)))


def quota(*a, **k):
    raise RuntimeError("quota exceeded")


def test_look_reports_a_failed_board_reading_as_an_error(ctx, sess):
    sess.observer = Frame()
    ctx.router = SimpleNamespace(chat=quota)
    r = Game().run(ctx, "look")
    # Before: "(tahta okunamadı: ...)" came back as the board, in Turkish, with is_error False.
    assert r.is_error and r.text == f"{BOARD_ERROR}quota exceeded)"


def test_play_makes_no_move_when_the_board_cannot_be_read(ctx, sess, monkeypatch):
    sess.apply({"add": [{"trigger": "", "do": "Aces go up.", "kind": "rule"}]}, source="prior")
    sess.observer = Frame()
    ctx.decider, ctx.router = object(), SimpleNamespace(chat=quota)
    planned = []
    monkeypatch.setattr("alice.reflex.game.plan_move", lambda *a, **k: planned.append(a) or {"move": "click"})
    r = Game().run(ctx, "play")
    # Before: the error text went to the planner as the board, and a move could be made from it.
    assert r.is_error and r.text == f"no move could be chosen: {BOARD_ERROR}quota exceeded)" and planned == []


def test_a_failed_second_reading_is_left_out_of_the_plan(ctx, sess, monkeypatch):
    sess.apply({"add": [{"trigger": "", "do": "Aces go up.", "kind": "rule"}]}, source="prior")
    sess.observer = Shot()
    ctx.decider, ctx.router = object(), object()
    readings = iter(["Column 1: ace of spades", f"{BOARD_ERROR}timeout)"])
    monkeypatch.setattr("alice.reflex.game.look_board", lambda *a, **k: next(readings))
    planned = []
    monkeypatch.setattr("alice.reflex.game.plan_move", lambda *a, **k: planned.append(a) or {})
    Game().run(ctx, "play")
    [(chat, game, goal, board, lessons, recent, board2)] = planned
    assert board == "Column 1: ace of spades" and board2 == ""  # not "a second reading" that disagrees


def test_discovery_goes_by_the_texts_when_the_board_cannot_be_read(ctx, sess, monkeypatch):
    sess.observer = Frame()
    ctx.router = SimpleNamespace(chat=quota)
    got = []
    monkeypatch.setattr(game_mod.Game, "_read_board", lambda self, *a, **k: f"{BOARD_ERROR}quota exceeded)")
    monkeypatch.setattr("alice.reflex.game.discover", lambda chat, game, visible, board: got.append((visible, board))
                        or {})
    Game()._discover(ctx, sess)
    assert got == [(["Draw"], "")]


def test_a_failed_board_reading_after_the_move_is_not_the_board(ctx, sess, monkeypatch):
    from alice.reflex import agent as agent_mod
    from alice.reflex import game as reflex_game
    from alice.reflex.loop import ReflexResult

    class Agent:
        def __init__(self, *a, **k):
            self.evidence, self.last = [], None

        def run(self, goal, max_steps, notes):
            return ReflexResult("done", 1, "clicked", [], goal, "desktop")

    seen = {}

    def reflect(chat, game, goal, status, reason, evidence, lessons, visible, intent=None, board_after=""):
        seen["board_after"] = board_after
        return "moved the ace", {}

    sess.observer = Shot()
    ctx.decider, ctx.router = object(), object()
    emitted = []
    ctx.emit = emitted.append
    monkeypatch.setattr(agent_mod, "ScreenAgent", Agent)
    monkeypatch.setattr(agent_mod, "make_translator", lambda router: None)
    monkeypatch.setattr("alice.reflex.loop.make_text_writer", lambda router: None)
    monkeypatch.setattr(reflex_game, "reflect", reflect)
    monkeypatch.setattr(reflex_game, "look_board", lambda *a, **k: f"{BOARD_ERROR}quota exceeded)")
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: None)
    r = Game()._turn(ctx, sess, "Move the ace", 5, intent={"move": "Move the ace", "why": "free", "expect": "up"})
    assert seen["board_after"] == "" and "board now" not in r.text
    assert emitted == [f"{BOARD_ERROR}quota exceeded)"]
    assert r.text.startswith("turn 1 (Solitaire)\nmove: Move the ace\nwhy: free\nexpected: up\n")
