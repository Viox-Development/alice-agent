"""A whole stretch of work in one call of `hands` (alice/tools/stretch.py, going_on.py, by_name.py): things found by their name
when their step comes, what a step was expected to bring, the same again and again, and steps that go on while the next are written."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice.modes import drive
from alice.tools import by_name, going_on, hands, stretch, until
from alice.tools.base import ToolError
from tests.test_hands import desk  # noqa: F401 - the fixture

SCREEN = hands.Region(-1000, 0, 1000, 500)


@pytest.fixture
def things(desk, monkeypatch):  # noqa: F811
    """What Windows would tell of: name -> places. A click on one can bring others."""
    there: dict[str, list[tuple[int, int]]] = {}
    brings: dict[tuple[int, int], dict[str, list[tuple[int, int]]]] = {}
    monkeypatch.setattr(by_name, "named", lambda want, screen, hand=None, field=False: [by_name.Spot(want, *p) for p in there.get(want, [])])
    monkeypatch.setattr(by_name, "written", lambda want, screen: [])
    monkeypatch.setattr(by_name, "LIMIT", 0.6)
    monkeypatch.setattr(hands, "SEES", 0.4)
    monkeypatch.setattr(until, "wait", lambda kind, want, *a, **k: want in there)

    def on(name):
        if name == "click":
            there.update(brings.get(desk.pg.calls[-1][1:3], {}))

    desk.pg.on_call = on
    return SimpleNamespace(there=there, brings=brings, clicks=lambda: [c[1:3] for c in desk.pg.calls if c[0] == "click"], desk=desk)


def test_a_way_through_menus_is_one_call(things):
    things.there["Dosya"] = [(-900, 10)]
    things.brings[(-900, 10)] = {"Dışa aktar": [(-880, 60)]}
    things.brings[(-880, 60)] = {"PDF": [(-700, 90)]}
    text = things.desk.do(*({"do": "click", "on": n} for n in ("Dosya", "Dışa aktar", "PDF")))
    assert things.clicks() == [(-900, 10), (-880, 60), (-700, 90)] and 'click "PDF"' in text


def test_a_field_is_clicked_before_its_text(things):
    things.there.update({"Ad": [(-800, 100)], "E-posta": [(-800, 140)]})
    things.desk.do({"do": "type", "on": "Ad", "text": "Defne"}, {"do": "type", "on": "E-posta", "text": "d@ornek.test"})
    assert things.clicks() == [(-800, 100), (-800, 140)] and things.desk.typed == ["Defne", "d@ornek.test"]


def test_what_is_dragged_and_where_to_by_name(things):
    things.there.update({"Fatura": [(-900, 100)], "Bitti": [(-200, 200)]})
    things.desk.do({"do": "drag", "on": "Fatura", "to": "Bitti"})
    calls = things.desk.pg.calls
    assert calls[[c[0] for c in calls].index("down") - 1][1:] == (-900, 100) and things.desk.pg.at == (-200, 200)


def test_what_does_not_come_ends_it_there(things):
    things.there["Dosya"] = [(-900, 10)]
    with pytest.raises(ToolError, match='nothing called "PDF" came.*\n.1 of 3 steps') as e:
        things.desk.do({"do": "click", "on": "Dosya"}, {"do": "click", "on": "PDF"}, {"do": "key", "keys": "enter"})
    assert "newest picture" in str(e.value) and not things.desk.keys


def test_two_of_the_same_name_are_not_guessed(things):
    things.there["Sil"] = [(-900, 100), (-900, 300)]
    with pytest.raises(ToolError, match=r'2 things are called "Sil", at \[200, 100\], \[600, 100\]'):
        things.desk.do({"do": "click", "on": "Sil"})
    things.desk.do({"do": "click", "on": "Sil", "points": [[590, 110]]})
    assert things.clicks() == [(-900, 300)]


def test_a_step_that_did_something_else_ends_it(things):
    things.there["Kaydet"] = [(-900, 10)]
    with pytest.raises(ToolError, match='you expected "Kaydedildi"'):
        things.desk.do({"do": "click", "on": "Kaydet", "see": "Kaydedildi"}, {"do": "key", "keys": "enter"})
    assert not things.desk.keys
    things.brings[(-900, 10)] = {"Kaydedildi": [(-500, 50)]}
    things.desk.do({"do": "click", "on": "Kaydet", "see": "Kaydedildi"}, {"do": "key", "keys": "enter"})
    assert len(things.desk.keys) == 1


# ------------------------------------------------------------------ again and again, and on and on
def again(desk, *steps, **more):  # noqa: F811
    return hands.Hands().run(desk.ctx, steps=list(steps), **more).text


def test_the_same_again_and_again_in_one_call(desk):  # noqa: F811
    text = again(desk, {"do": "key", "keys": "down"}, {"do": "key", "keys": "enter"}, repeat={"times": 5})
    assert [k for k, _s, _t in desk.keys] == ["down", "enter"] * 5 and "5 rounds are done" in text


def test_until_something_is_there(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stretch, "CHECKS", 0.0)
    monkeypatch.setattr(until, "Finder", lambda want, screen: lambda: len(desk.keys) >= 4)
    text = again(desk, {"do": "key", "keys": "down"}, repeat={"until": "there", "text": "Son"})
    assert len(desk.keys) == 4 and '"Son" is there' in text
    with pytest.raises(ToolError, match="repeat until"):
        again(desk, {"do": "key", "keys": "down"}, repeat={"until": "there"})


def test_dur_ends_a_repeat_at_once(desk, monkeypatch):  # noqa: F811
    import threading

    threading.Timer(0.3, desk.agent.cancel.set).start()
    began = time.monotonic()
    with pytest.raises(ToolError, match="the user stopped ALICE.*rounds are done"):
        again(desk, {"do": "key", "keys": "down"}, repeat={"times": 10000})
    n = len(desk.keys)
    assert time.monotonic() - began < 1 and n > 1
    time.sleep(0.1)
    assert len(desk.keys) == n


def test_it_goes_on_while_the_next_steps_are_written(desk, monkeypatch):  # noqa: F811
    first = again(desk, {"do": "key", "keys": "a b c", "every": 0.1}, {"do": "wait", "seconds": 0.5}, more=True)
    assert "GOING ON" in first and going_on.now(desk.ctx) is not None
    text = again(desk, {"do": "key", "keys": "d"})
    assert [k for k, _s, _t in desk.keys] == ["a", "b", "c", "d"] and text.startswith("done") and going_on.now(desk.ctx) is None


def test_the_model_sees_how_far_it_is_and_can_change_it(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stretch, "LOOK", 0.3)
    loop = {"do": "key", "keys": "a", "seconds": 0}, {"do": "wait", "seconds": 0.05}
    assert "still being done" in again(desk, *loop, repeat={"times": 1000})
    before = len(desk.keys)
    assert "call hands without" in again(desk) and len(desk.keys) > before
    text = again(desk, {"do": "key", "keys": "z"}, instead=True)
    keys = [k for k, _s, _t in desk.keys]
    assert keys[-1] == "z" and set(keys[:-1]) == {"a"} and text.startswith("done: key z")


def test_any_other_input_waits_for_the_end_and_the_turn_ends_it(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stretch, "LOOK", 0.1)
    again(desk, {"do": "key", "keys": "a"}, {"do": "wait", "seconds": 0.1}, repeat={"times": 5})
    drive.before_input(desk.ctx)
    assert len(desk.keys) == 5
    again(desk, {"do": "key", "keys": "a"}, {"do": "wait", "seconds": 0.1}, repeat={"times": 500})
    drive.turn_over(desk.ctx)
    n = len(desk.keys)
    time.sleep(0.3)
    assert going_on.now(desk.ctx) is None and len(desk.keys) == n < 20


def test_the_best_of_what_has_the_name():
    from alice.tools.named import Thing

    text, button, tab = Thing("Kaydet", (10, 10, 60, 30), kind=50020), Thing("Kaydet", (0, 0, 100, 40), kind=50000), Thing("Kaydet ve çık", (200, 0, 300, 40), kind=50000)
    assert [(s.x, s.y) for s in by_name.best("Kaydet", [text, tab, button])] == [(50, 20)]
    label, box = Thing("Ad", (0, 0, 30, 20), kind=50020), Thing("Ad", (50, 0, 250, 20), kind=50004)
    assert by_name.best("Ad", [label, box], field=True)[0].kind == 50004
    assert len(by_name.best("Sil", [Thing("Sil", (0, y, 50, y + 20), kind=50000) for y in (0, 40, 80)])) == 3


def test_a_thing_that_goes_by_another_name_is_taken_at_its_point(things):
    """The model writes what it sees; for Windows it may have another name. The point it gave with it is as good."""
    things.desk.do({"do": "click", "on": "›", "points": [[200, 100]]})
    assert things.clicks() == [(-900, 100)]


def test_a_long_call_is_shown_on_the_way_too(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stretch, "LOOK", 0.2)
    monkeypatch.setattr(stretch, "LONG", 0.3)
    said = again(desk, {"do": "key", "keys": "a b c", "every": 0.2}, {"do": "wait", "seconds": 0.2})
    assert "still being done" in said
    time.sleep(1.0)  # it ends while the model thinks
    assert going_on.now(desk.ctx) is None and again(desk).startswith("done: key a b c")
    assert [k for k, _s, _t in desk.keys] == ["a", "b", "c"]


def test_steps_written_before_it_went_wrong_are_not_done(things, monkeypatch):
    monkeypatch.setattr(stretch, "LOOK", 0.1)
    monkeypatch.setattr(by_name, "LIMIT", 0.4)
    d = things.desk
    assert "GOING ON" in again(d, {"do": "wait", "seconds": 0.3}, {"do": "click", "on": "PDF"}, repeat={"times": 2})
    time.sleep(1.2)
    with pytest.raises(ToolError, match='nothing called "PDF"'):
        again(d, {"do": "key", "keys": "enter"})
    assert not d.keys
    again(d, {"do": "key", "keys": "enter"})
    assert len(d.keys) == 1  # said once


def test_something_else_does_not_wait_for_what_has_no_end(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stretch, "LOOK", 0.1)
    again(desk, {"do": "key", "keys": "a"}, {"do": "wait", "seconds": 0.1}, repeat={"times": 10000})
    with pytest.raises(ToolError, match="instead = true"):
        drive.before_input(desk.ctx)
    drive.turn_over(desk.ctx)
    drive.before_input(desk.ctx)


def test_what_opened_under_the_users_pointer_is_pressed_with_it(desk, monkeypatch):  # noqa: F811
    """A menu that opens under a pointer opens only under the user's, and closes when another one comes by. The click after that is hers again."""
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    from alice.modes import own

    users = []

    @contextmanager
    def real():
        users.append(len([c for c in desk.pg.calls if c[0] == "click"]))
        yield

    hand = MagicMock()
    hand.types_elsewhere.return_value = False
    monkeypatch.setattr(own, "hand_for", lambda ctx: hand)
    monkeypatch.setattr(own, "real", real)
    monkeypatch.setattr(hands, "_off_limits", lambda *a: None)
    monkeypatch.setattr(hands, "_not_her_own", lambda *a: None)
    desk.do({"do": "move", "points": [[100, 100]]}, {"do": "click", "points": [[200, 100]]}, {"do": "click", "points": [[300, 100]]})
    assert users == [0] and len([c for c in desk.pg.calls if c[0] == "click"]) == 2
