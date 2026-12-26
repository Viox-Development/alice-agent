"""The eye of a voice that can't point (alice/reflex/eye.py, for_loop): a chat model that sees is asked where a thing without a
name is, and the step loop clicks there. The model, the mouse and the screen are fakes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from alice.reflex import eye
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen


class Router:
    def __init__(self, text="", chain=("cliproxy:claude-opus-5-6", "cliproxy:claude-haiku-5-5", "cliproxy:claude-sonnet-5-6")):
        self.text, self.order, self.calls = text, list(chain), []

    def chain(self, role):
        assert role == "vision"
        return self.order

    def chat(self, role, messages, **kw):
        self.calls.append((role, messages, kw))
        if isinstance(self.text, Exception):
            raise self.text
        return SimpleNamespace(text=self.text)


def config(**reflex):
    return SimpleNamespace(data={"reflex": reflex})


# ----------------------------------------------------------- which model
def test_the_quickest_measured_model_looks():
    assert eye.model_for(Router()) == "cliproxy:claude-sonnet-5-6"
    assert eye.model_for(Router(chain=["evren:gemma-4-31b"])) == ""  # not measured: it may point beside the thing
    assert eye.model_for(Router(), "off") == "" and eye.for_loop(Router(), config(eye="off")) is None
    assert eye.model_for(Router(), "x:y") == "x:y"


# ----------------------------------------------------------- its answer
@pytest.mark.parametrize("size, said, want", [
    ((1000, 500), '{"there": true, "x": 250, "y": 100}', (0.25, 0.2)),
    ((4600, 2000), 'Sure: {"there": true, "x": 1150, "y": 500}', (0.5, 0.5)),  # it saw half the size
    ((1000, 500), '{"there": false}', None),
    ((1000, 500), '{"there": true, "x": 2500, "y": 100}', None)])  # outside
def test_the_place_is_a_fraction_of_the_picture(size, said, want):
    router = Router(said)
    look = eye.for_loop(router, config())
    assert look("the bin", Image.new("RGB", size)) == (pytest.approx(want) if want else None)
    [(role, messages, _)] = router.calls
    assert role == "cliproxy:claude-sonnet-5-6" and messages[0]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("said", ["", "I can't", '{"there": true}', "{broken}", RuntimeError("limit")])
def test_no_answer_is_not_the_same_as_not_there(said):
    with pytest.raises(eye.NoAnswer):
        eye.for_loop(Router(said), config())("the bin", Image.new("RGB", (1000, 500)))


# ----------------------------------------------------------- the click
class Obs:
    kind = "desktop"

    def __init__(self, *pictures):
        self.pictures, self.clicks = list(pictures), []

    def picture(self):
        return self.pictures.pop(0) if len(self.pictures) > 1 else self.pictures[0]

    def click_at(self, x, y):
        self.clicks.append((x, y))


WHITE, BLACK = Image.new("RGB", (800, 600), "white"), Image.new("RGB", (800, 600), "black")


def run(obs, look, goal="click the bin icon", items=(), history=()):
    agent = ScreenAgent(obs, None, settle=0)
    agent.eye = look
    log: list[str] = []
    scr = Screen("Paint", "desktop", list(items), image=WHITE)
    can = agent._eye_can(goal, goal, scr, list(history))
    return can, agent._eye_click(1, scr, goal, log, []) if can else None, log


def test_it_clicks_where_the_thing_is_seen():
    obs = Obs(WHITE)
    _, res, _ = run(obs, lambda goal, picture: (0.3, 0.4))
    assert obs.clicks == [(0.3, 0.4)] and res.status == "clicked"  # nothing moved: it says that it wasn't verified


def test_a_change_on_the_screen_is_told():
    obs = Obs(WHITE, WHITE, BLACK)  # the look's check, the one before the click, after it
    _, res, _ = run(obs, lambda goal, picture: (0.3, 0.4))
    assert obs.clicks and res.status == "acted"


def test_it_looks_again_when_the_page_moved_on_meanwhile():
    looked = []
    obs = Obs(BLACK)
    run(obs, lambda goal, picture: looked.append(picture) or ((0.3, 0.4) if picture is WHITE else (0.6, 0.7)))
    assert looked == [WHITE, BLACK] and obs.clicks == [(0.6, 0.7)]


@pytest.mark.parametrize("answer", [None, eye.NoAnswer("limit")])
def test_without_a_place_nothing_is_clicked_and_the_loop_goes_on(answer):
    def look(goal, picture):
        if isinstance(answer, Exception):
            raise answer
        return answer

    obs = Obs(WHITE)
    can, res, log = run(obs, look)
    assert can and res is None and not obs.clicks and log


@pytest.mark.parametrize("goal", ["double-click the bin icon", "sağ tıkla çöp simgesine", "type hello in the search box"])
def test_only_a_plain_click_is_for_the_eye(goal):
    assert run(Obs(WHITE), lambda *a: (0.1, 0.1), goal)[0] is False


def test_not_after_a_first_step():
    assert run(Obs(WHITE), lambda *a: (0.1, 0.1), history=["clicked File"])[0] is False


def test_what_can_not_be_undone_waits_for_the_user_under_its_own_name():
    obs = Obs(WHITE)
    pay = Item("i1", "ax", "Button", "Pay now", (0.28, 0.38, 0.32, 0.42))
    _, res, _ = run(obs, lambda *a: (0.3, 0.4), "click the green icon", [pay])
    assert res.status == "needs_confirmation" and "Pay now" in res.reason and not obs.clicks


def test_the_loop_asks_it_when_no_name_fits():
    asked = []
    obs = Obs(WHITE)
    obs.screen = lambda *a, **k: Screen("Paint", "desktop", [Item("i1", "ax", "Button", "Colours", (0.8, 0.8, 0.9, 0.9))], image=WHITE)
    agent = ScreenAgent(obs, SimpleNamespace(supports_images=True, decide=lambda *a, **k: pytest.fail("one look is enough")), settle=0)
    agent.eye = lambda goal, picture: asked.append(goal) or (0.3, 0.4)
    res = agent.run("click the bin icon", max_steps=3)
    assert asked == ["click the bin icon"] and obs.clicks == [(0.3, 0.4)] and res.status in ("clicked", "acted")


def loop(goal, look, label="Colours", translate=None, images=True, decide=None):
    """One run of the whole step loop -> (its result, the clicks)."""
    obs = Obs(WHITE)
    obs.screen = lambda *a, **k: Screen("Paint", "desktop", [Item("i1", "ax", "Button", label, (0.8, 0.8, 0.9, 0.9))], image=WHITE)
    obs.act = lambda kind, item, **k: obs.clicks.append(item.label)
    agent = ScreenAgent(obs, SimpleNamespace(supports_images=images, decide=decide or (lambda *a, **k: pytest.fail("not needed"))),
                        translate=translate, settle=0)
    agent.eye = look
    return agent.run(goal, max_steps=1), obs.clicks


def test_a_look_that_finds_it_needs_no_translation_and_no_decision():
    _, clicks = loop("çöp simgesine tıkla", lambda *a: (0.3, 0.4), translate=lambda goal: pytest.fail("not needed"))
    assert clicks == [(0.3, 0.4)]


def test_a_look_that_finds_nothing_hands_over_to_the_translated_goal_and_the_decision():
    looked, translated = [], []

    def decide(*a, **k):
        raise KeyboardInterrupt  # far enough

    with pytest.raises(KeyboardInterrupt):
        loop("çöp simgesine tıkla", lambda goal, picture: looked.append(goal), decide=decide,
             translate=lambda goal: translated.append(goal) or "click the bin icon")
    assert looked == translated == ["çöp simgesine tıkla"]  # looked once, not again after the translation


def test_a_decision_engine_without_pictures_has_the_eye_too():
    assert loop("click the bin icon", lambda *a: (0.3, 0.4), images=False)[1] == [(0.3, 0.4)]


def test_a_thing_with_a_name_needs_no_look():
    assert loop("click Save picture", lambda *a: pytest.fail("not needed"), label="Save picture")[1] == ["Save picture"]
