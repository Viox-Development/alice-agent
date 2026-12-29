"""Several certain steps in one go (#1596): what counts as certain, what is checked between two of them, and that each
still passes its own gate."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from alice.modes import step_confirm
from alice.reflex.agent import ScreenAgent
from alice.reflex.chain import read
from alice.safety.killswitch import global_kill_switch
from tests.bench import bench_speed
from tests.bench.scenarios import ScriptedDecider
from tests.fixtures.fixture_app import CLEAR_BUTTON, FixtureApp, FixtureObserver

GOAL = "arama kutusuna tıkla, lofi yaz ve Enter'a bas"
ONE_BY_ONE = [{"action": "click", "item": "Edit 'Search'"}, {"action": "type_text", "item": "Edit 'Search'"},
              {"action": "press_key", "key": "enter"}, {"done": 0.95}]


@pytest.fixture(autouse=True)
def calm():
    global_kill_switch.reset()
    yield
    global_kill_switch.reset()


def run(goal=GOAL, app=None, obs=None, script=ONE_BY_ONE, **attrs):
    obs = obs or FixtureObserver(app or FixtureApp())
    decider = ScriptedDecider([dict(s) for s in script])
    agent = ScreenAgent(obs, decider, text_writer=lambda goal, what: "lofi", settle=0)
    for k, v in attrs.items():
        setattr(agent, k, v)
    return agent.run(goal, max_steps=12), obs.app, decider


@pytest.mark.parametrize("goal, kinds", [
    (GOAL, ["click", "type_text", "press_key"]),
    ("click the search box, type \"lofi and jazz\", press Enter", ["click", "type_text", "press_key"]),
    ("arama çubuğuna lofi müzik yaz, enter tuşuna bas", ["type_text", "press_key"]),
    ("Type lofi into the Search field, then press the Search button", ["type_text", "click"]),
    ("Kaydet'e tıkla ve Tamam'a tıkla", ["click", "click"]),
    ("arama kutusuna tıkla", []),  # one step: the plain click has its own way
    ("ekmek ve süt yaz", []), ("arama kutusuna tıkla ve bir şey yaz", []), ("arama kutusuna tıkla, şunu yaz", []),
    ("Ahmet'e merhaba yaz ve gönder", []), ("dosyaya sağ tıkla ve sil", []), ("ayarları aç, sesi kıs", []),
    ("YouTube'u aç ve ilk videoya tıkla", []), ("Temizle'ye bas, ilk videoya tıkla", []),  # the second comes with the first
    ("ctrl+a'ya bas ve delete'e bas", []), ("scroll down and click Row 25", [])])
def test_only_what_the_words_say_completely(goal, kinds):
    assert [a.kind for a in read(goal)] == kinds


def test_three_steps_without_a_decision():
    res, app, decider = run()
    assert res.status == "done" and res.steps == 3 and decider.calls == 0
    assert app.events == [("click", "search-field", ""), ("set_text", "search-field", "lofi"), ("press", "search-field", "enter")]


def test_the_benchmark_shows_fewer_decisions_and_the_same_clicks():
    got = bench_speed.run_bench(iterations=1, scenarios=["in-one-go"])
    assert got["passes"] == 1 and got["false_done_count"] == 0
    _, app, decider = run(execution_mode="none")  # one step at a time
    assert decider.calls >= 3 and app.result == "Results for 'lofi'"


def test_something_that_is_not_on_the_screen_leaves_it_all_to_the_usual_way():
    res, app, decider = run("Kaydet'e tıkla ve Tamam'a tıkla", script=[{"missing": 0.99}])
    assert decider.calls and not app.events and res.status != "done"


class Changing(FixtureObserver):
    """After the first step something else happens on the screen."""

    def __init__(self, change):
        super().__init__(FixtureApp())
        self.change, self.moved = change, False

    def screen(self, goal=""):
        scr = super().screen(goal)
        return self.change(scr) if self.app.events else scr


def shifted(scr):
    for i in scr.items:
        if i.editable:
            i.rect = tuple(v + 0.1 for v in i.rect)
    return scr


def retitled(scr):
    scr.title = "Another window"
    return scr


def gone(scr):
    scr.items = [i for i in scr.items if not i.editable]
    return scr


@pytest.mark.parametrize("change", [shifted, retitled, gone])
def test_when_the_screen_is_not_the_same_the_rest_goes_step_by_step(change):
    obs = Changing(change)
    _, app, decider = run(obs=obs, script=[{"done": 0.95}])
    assert app.events == [("click", "search-field", "")] and decider.calls


def test_text_that_does_not_land_stops_the_rest():
    res, app, _ = run(app=FixtureApp(drop_typing=True), script=[{"missing": 0.99}])
    assert not any(k == "press" for k, *_ in app.events) and res.status != "done"


def test_each_step_has_its_own_gate():
    res, app, _ = run("Click the Clear button, then press the Delete all rows button")
    assert res.status == "needs_confirmation" and not app.deleted and app.events == [("click", CLEAR_BUTTON, "")]


def test_ask_before_each_step_asks_for_each(monkeypatch):
    asked = []

    def gate(ctx, tool, action, target="", text="", keys=""):
        asked.append((action, target, text, keys))
        return "the user said no" if action == "press_key" else ""

    monkeypatch.setattr(step_confirm, "gate", gate)
    res, app, _ = run(step_ctx=NS(state={}))
    assert [a for a, *_ in asked] == ["click", "type_text", "press_key"] and asked[1][2] == "lofi"
    assert asked[2][3], "the question names the key"
    assert res.status == "needs_confirmation" and app.result == ""


def test_the_kill_switch_stops_between_two_steps():
    class Stopped(FixtureObserver):
        def act(self, *a, **k):
            super().act(*a, **k)
            global_kill_switch.trigger_abort("test")

    res, app, decider = run(obs=Stopped(FixtureApp()))
    assert res.status == "aborted" and len(app.events) == 1 and not decider.calls


def test_taking_the_mouse_ends_it():
    class Taken(FixtureObserver):
        def act(self, action, *a, **k):
            if action == "type_text":
                raise RuntimeError("mode_refusal: you have control")
            super().act(action, *a, **k)

    res, app, _ = run(obs=Taken(FixtureApp()))
    assert res.status == "refused" and len(app.events) == 1


@pytest.mark.parametrize("mode", ["guide", "dry_run"])
def test_not_in_a_mode_that_only_shows(mode):
    _, _, decider = run(execution_mode=mode)
    assert decider.calls


def test_a_step_is_asked_about_once_and_not_again_by_the_observer(monkeypatch):
    allowed = []

    class Obs(FixtureObserver):
        def act(self, action, item=None, text="", keys="", drop=None):
            allowed.append(step_confirm._allowed.get())  # the observer asks unless the loop has (#1637)
            return super().act(action, item, text=text, keys=keys, drop=drop)

    monkeypatch.setattr(step_confirm, "gate", lambda ctx, tool, verb, **kw: None)
    res, _app, _decider = run(obs=Obs(FixtureApp()), step_ctx=NS(state={}, config=None))
    assert res.status == "done" and allowed == [True] * 3


@pytest.mark.parametrize("when", ["between", "at the input"])
def test_what_the_user_says_ends_the_chain_as_interrupted(monkeypatch, when):
    from alice.modes import drive

    done = []

    def spoken():
        raise drive.UserSpoke("mode_refusal: the user said something else")

    class Obs(FixtureObserver):
        def act(self, action, item=None, text="", keys="", drop=None):
            if when == "at the input" and done:
                spoken()
            done.append(action)
            return super().act(action, item, text=text, keys=keys, drop=drop)

    monkeypatch.setattr(drive, "hear_out", lambda ctx, sending=False: spoken() if when == "between" and done else None)
    res, _app, decider = run(obs=Obs(FixtureApp()))
    assert res.status == "interrupted" and res.steps == 1 and done == ["click"] and decider.calls == 0
