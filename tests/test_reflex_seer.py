"""A chat model that sees decides the steps on the screen (alice/reflex/seer.py): it stops when the goal is reached, and does nothing
it isn't sure of. No model is asked here."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from alice.decider import DeciderError
from alice.reflex import seer
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen

SIZE = (1000, 500)


class Router:
    """Answers one after the other; an exception is raised."""

    def __init__(self, *said, chain=("cliproxy:claude-sonnet-5-6", "cliproxy:gpt-6.1-terra")):
        self.said, self.order, self.calls = list(said), list(chain), []

    def chain(self, role):
        return self.order

    def chat(self, model, messages, **kw):
        self.calls.append((model, messages))
        said = self.said.pop(0)
        if isinstance(said, Exception):
            raise said
        return NS(text=said if isinstance(said, str) else json.dumps(said))


class Window:
    """Every page has its own colour and names; `then` says which page an action leads to."""

    kind = "desktop"

    def __init__(self, items=(), pages=("white", "black", "red", "blue")):
        self.items, self.pages, self.did, self.n = list(items), pages, [], 0

    def screen(self, *a, **k):
        page = self.pages[min(self.n, len(self.pages) - 1)]
        return Screen(f"page {page}", "desktop", list(self.items) + [Item("i9", "ocr", "text", page, (0.8, 0.8, 0.9, 0.85))],
                      image=Image.new("RGB", SIZE, page) if page != "nothing" else None)

    def act(self, kind, item=None, text="", keys="", drop=None):
        self.did.append((kind, item.label if item else keys, item and tuple(round(v, 2) for v in item.center), *([drop.label] if drop else []), *([text] if text else [])))
        self.n += 1

    def click_at(self, x, y):
        raise AssertionError("a place goes through the same gate as a control")

    def drag_at(self, *a):
        raise AssertionError("as above")


def run(router, window, goal="ana sayfaya geri dön", steps=8, **k):
    class NoEngine:
        supports_images = True

        def decide(self, *a, **k):
            raise AssertionError("the decision engine is not asked")

    agent = ScreenAgent(window, NoEngine(), lambda goal, what: "merhaba", lambda goal: pytest.fail("no translation"), settle=0)
    agent.consult = lambda s: pytest.fail("no adviser")
    agent.plan = lambda g: pytest.fail("no plan")
    agent.use_seer(seer.for_loop(router, NS(data={})))
    return agent.run(goal, max_steps=steps, **k)


def click(x, y, name, sure=0.95):
    return {"do": "click", "at": [x, y], "name": name, "sure": sure}


def test_it_stops_as_soon_as_the_goal_is_reached():
    router, window = Router(click(50, 50, "YouTube logo"), {"done": True}), Window()
    res = run(router, window)
    assert window.did == [("click", "YouTube logo", (0.05, 0.1))] and res.status == "done" and res.steps == 1
    system, user = (m["content"] for m in router.calls[0][1])
    assert "1000x500" in system and "ana sayfaya geri dön" in user[1]["text"]
    assert "screen changed" in router.calls[1][1][1]["content"][1]["text"]  # what the last step did


@pytest.mark.parametrize("said, why", [
    (click(50, 50, "Premium", 0.45), "Premium"),
    ({"do": "click", "at": [50, 50], "name": "Premium"}, "not sure"),  # it doesn't say how sure it is
    ({"stuck": "two buttons are called Home"}, "two buttons"),
])
def test_what_it_is_not_sure_of_is_not_done(said, why):
    window = Window()
    res = run(Router(said), window)
    assert window.did == [] and res.status == "needs_help" and why in res.reason


def test_a_control_goes_by_its_own_name_and_waits_for_the_user():
    window = Window([Item("i1", "ax", "Button", "Buy now", (0.28, 0.38, 0.32, 0.42)), Item("i2", "ax", "Pane", "page", (0, 0, 1, 1))])
    res = run(Router(click(300, 200, "a green icon")), window, "yeşil simgeye geç")
    assert res.status == "needs_confirmation" and "Buy now" in res.reason and window.did == []


def test_a_thing_without_a_control_waits_under_the_name_it_was_given():
    window = Window()
    res = run(Router(click(300, 200, "Pay now")), window, "devam et")
    assert res.status == "needs_confirmation" and window.did == []


def test_keys_text_and_a_drag():
    field = Item("i1", "ax", "Edit", "Message", (0.1, 0.1, 0.5, 0.2), editable=True)
    other = Item("i2", "ax", "Edit", "Search", (0.6, 0.1, 0.9, 0.2), editable=True)
    window = Window([field, other])
    run(Router({"do": "press_key", "key": "Down", "sure": 0.9},
               {"do": "type_text", "at": [300, 70], "name": "the box", "sure": 0.9},
               {"do": "drag", "at": [700, 300], "name": "a card", "to": [100, 400], "to_name": "the pile", "sure": 0.9}, {"done": True}), window, "oyna")
    assert window.did == [("press_key", "down", None), ("type_text", "Message", (0.3, 0.15), "merhaba"),
                          ("drag", "a card", (0.7, 0.6), "the pile")]


@pytest.mark.parametrize("first", [RuntimeError("limit"), "I can't click.", {"do": "fly", "sure": 1}, {"do": "press_key", "key": "alt+f4", "sure": 1},
                                   click(5000, 50, "outside"), {"do": "click", "name": "nowhere", "sure": 1}])
def test_the_next_model_is_asked_when_the_first_gives_no_step(first):
    router, window = Router(first, click(50, 50, "logo"), {"done": True}), Window()
    assert run(router, window).status == "done"
    assert [c[0] for c in router.calls][:2] == ["cliproxy:claude-sonnet-5-6", "cliproxy:gpt-6.1-terra"]


def test_without_an_answer_nothing_is_guessed():
    window = Window()
    res = run(Router(RuntimeError("limit"), RuntimeError("limit")), window)
    assert res.status == "error" and "did not answer" in res.reason and window.did == []


def test_without_a_picture_nothing_is_guessed():
    router, window = Router(), Window(pages=("nothing",))
    res = run(router, window)
    assert res.status == "needs_help" and "no picture" in res.reason and window.did == [] and router.calls == []


def test_who_decides():
    config = lambda **k: NS(data={"reflex": k})  # noqa: E731
    assert seer.for_loop(Router(), config()).models == ["cliproxy:claude-sonnet-5-6", "cliproxy:gpt-6.1-terra"]
    assert seer.for_loop(Router(), config(decides="jev")) is None and seer.for_loop(None, config()) is None
    assert seer.for_loop(Router(chain=["evren:gemma-4-31b"]), config()) is None  # none that was measured
    assert seer.for_loop(Router(), config(decides="x:y")).models == ["x:y"]


def test_the_picture_is_big_enough_for_small_icons():
    jpeg = seer.Seer(Router(), ["m"]).picture(Image.new("RGB", (3440, 1440)))
    assert max(Image.open(io.BytesIO(jpeg)).size) == seer.Seer.SIDE


def test_it_needs_the_picture():
    with pytest.raises(DeciderError):
        seer.Seer(Router(), ["m"]).decide({"goal": "x"}, {}, None)
