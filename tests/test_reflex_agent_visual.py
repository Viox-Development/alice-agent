"""Reflex agent: goal translation (make_translator, _english), drags across an area (_draw_across) and clicks on
something seen on screen but not in the element list (_visual_click). The model, the mouse and the screen are fakes."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.decider import Answer, Decision, DeciderError
from alice.reflex.agent import ZOOM_REF, ScreenAgent, make_translator
from alice.reflex.perceive import Item, Screen

# ----------------------------------------------------------- goal translation


class FakeRouter:
    def __init__(self, text):
        self.text = text
        self.calls: list[tuple] = []

    def chat(self, role, messages, **kw):
        self.calls.append((role, messages, kw))
        return SimpleNamespace(text=self.text)


def test_english_goal_is_not_sent_to_the_model():
    router = FakeRouter("unused")
    assert make_translator(router)("Click the 'Save' button") == "Click the 'Save' button"
    assert router.calls == []


def test_goal_is_translated_by_the_fast_model_keeping_names_and_quoted_text():
    goal = "'hedef' klasörünü aç ve \"merhaba dünya\" yaz"
    router = FakeRouter("Open the 'hedef' folder and type \"merhaba dünya\" there\n")
    assert make_translator(router)(goal) == "Open the 'hedef' folder and type \"merhaba dünya\" there"

    [(role, messages, kw)] = router.calls
    assert role == "fast" and kw == {"temperature": 0, "max_tokens": 200}
    [asked] = messages  # one message: with the goal alone in it, the model took it for a request and answered it
    assert asked["role"] == "user" and asked["content"].endswith(f"<instruction>{goal}</instruction>")  # the goal unchanged
    assert "quoted text exactly as written" in asked["content"]
    assert "'hedef' stays 'hedef'" in asked["content"]  # an ordinary word used as a name is not translated


@pytest.mark.parametrize("answer", [
    "Ekranda tıklama yapamam. Ben bir komut satırı aracıyım ve masaüstündeki simgelere erişimim yok, bunun yerine şunu yapabilirsiniz.",
    "I can't click.\n\n- Try Ctrl+X"])
def test_an_answer_instead_of_a_translation_leaves_the_users_words(answer):
    assert make_translator(FakeRouter(answer))("Makas simgesine tıkla") == "Makas simgesine tıkla"


def test_quotes_around_the_whole_answer_are_removed():
    router = FakeRouter('  "Open the Downloads folder"  ')
    assert make_translator(router)("İndirilenler klasörünü aç") == "Open the Downloads folder"


class Obs:
    """A fake observer: records clicks and drags given as 0-1 fractions of the window image."""

    def __init__(self, fail=None):
        self.clicks: list[tuple[float, float]] = []
        self.drags: list[tuple[float, float, float, float]] = []
        self.fail = fail

    def click_at(self, fx, fy):
        if self.fail:
            raise self.fail
        self.clicks.append((fx, fy))

    def drag_at(self, fx, fy, tx, ty):
        if self.fail:
            raise self.fail
        self.drags.append((fx, fy, tx, ty))


def test_agent_uses_the_translation():
    agent = ScreenAgent(Obs(), None, translate=lambda g: "  Open the settings  ")
    assert agent._english("ayarları aç") == "Open the settings"


@pytest.mark.parametrize("translate", [None, lambda g: "", lambda g: None])
def test_agent_keeps_the_goal_without_a_translation(translate):
    assert ScreenAgent(Obs(), None, translate=translate)._english("ayarları aç") == "ayarları aç"


def test_agent_keeps_the_goal_when_translation_fails():
    def broken(goal):
        raise TimeoutError("fast model timed out")

    assert ScreenAgent(Obs(), None, translate=broken)._english("ayarları aç") == "ayarları aç"


# ----------------------------------------------------------------- helpers


def box(left, top, right, bottom):
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def ans(value):
    return Answer("x", value, 1.0)


def screen(size=(800, 600), items=()):
    return Screen("Paint", "desktop", list(items), image=Image.new("RGB", size, "white"))


class ZoomDecider:
    """The close-up look: answers whether the target is visible in the zoomed crop and where."""

    supports_images = True

    def __init__(self, visible=0.9, where=None, fail=False):
        self.visible, self.where, self.fail = visible, where or box(0.7, 0.1, 0.9, 0.3), fail
        self.calls: list[tuple] = []

    def decide(self, state, questions, images=None):
        self.calls.append((state, questions, images))
        if self.fail:
            raise DeciderError("no image answers")
        return Decision({"target_visible": ans(self.visible), "target": ans(self.where)}, "fake", 0.01)


def run_click(agent, scr, a, step=3):
    log, history = [], []
    res = agent._visual_click(step, scr, "click the paint bucket icon", a, log, history)
    return res, log, history


# ----------------------------------------------------------------- _visual_click


def test_confident_answer_clicks_where_the_close_look_found_it():
    obs, dec = Obs(), ZoomDecider(visible=0.9)
    agent = ScreenAgent(obs, dec)
    res, log, history = run_click(agent, screen(), {"target_visible": ans(0.95), "target": ans(box(0.4, 0.4, 0.6, 0.6))})

    assert res is None  # the loop goes on and checks what the click did
    # The crop is 1.5x the box each way around its center, (0.2, 0.2)-(0.8, 0.8); the close look's box center
    # (0.8, 0.2) in the crop is (0.68, 0.32) in the window.
    [(fx, fy)] = obs.clicks
    assert (fx, fy) == (pytest.approx(0.68), pytest.approx(0.32))
    assert log == ["3. clicked where it was seen on screen (0.68, 0.32) there? 0.90"]
    assert history == ["clicked something visible on screen at top-right"]

    [(state, questions, images)] = dec.calls
    assert state["screen"] == ZOOM_REF and set(questions) == {"target_visible", "target"}
    w, h = Image.open(io.BytesIO(images[ZOOM_REF])).size
    assert abs(w - 480) <= 1 and abs(h - 360) <= 1  # only the crop (60% of 800x600) is sent


def test_confident_answer_clicks_the_box_center_if_the_close_look_fails():
    obs = Obs()
    agent = ScreenAgent(obs, ZoomDecider(fail=True))
    res, log, _ = run_click(agent, screen(), {"target_visible": ans(0.92), "target": ans(box(0.1, 0.2, 0.3, 0.4))})
    assert res is None and obs.clicks == [(pytest.approx(0.2), pytest.approx(0.3))]
    assert log[-1].endswith("there? 0.92")


def test_confident_answer_keeps_its_box_if_the_close_look_doesnt_see_it():
    obs = Obs()
    agent = ScreenAgent(obs, ZoomDecider(visible=0.3))
    run_click(agent, screen(), {"target_visible": ans(0.8), "target": ans(box(0.1, 0.2, 0.3, 0.4))})
    assert obs.clicks == [(pytest.approx(0.2), pytest.approx(0.3))]


def test_unsure_answer_looks_again_and_clicks_when_the_close_look_is_sure():
    obs, dec = Obs(), ZoomDecider(visible=0.85)
    agent = ScreenAgent(obs, dec)
    res, log, _ = run_click(agent, screen(), {"target_visible": ans(0.5), "target": ans(box(0.4, 0.4, 0.6, 0.6))})
    assert res is None and len(dec.calls) == 1
    assert obs.clicks == [(pytest.approx(0.68), pytest.approx(0.32))] and log[-1].endswith("there? 0.85")


def test_unsure_answer_that_stays_unsure_asks_for_help_without_clicking():
    obs, dec = Obs(), ZoomDecider(visible=0.4)
    agent = ScreenAgent(obs, dec)
    res, _, history = run_click(agent, screen(), {"target_visible": ans(0.5), "target": ans(box(0.4, 0.4, 0.6, 0.6))})
    assert obs.clicks == [] and history == [] and len(dec.calls) == 1
    assert (res.status, res.steps, res.reason) == ("needs_help", 2, "nothing to click found on screen (there? 0.50)")
    assert (res.title, res.location) == ("Paint", "desktop")


def test_target_unlikely_on_screen_asks_for_help_without_a_second_look():
    obs, dec = Obs(), ZoomDecider()
    res, _, _ = run_click(ScreenAgent(obs, dec), screen(),
                          {"target_visible": ans(0.2), "target": ans(box(0.4, 0.4, 0.6, 0.6))})
    assert res.status == "needs_help" and dec.calls == [] and obs.clicks == []


def test_no_visibility_answer_counts_as_not_seen():
    obs, dec = Obs(), ZoomDecider()
    res, _, _ = run_click(ScreenAgent(obs, dec), screen(), {"target": ans(box(0.4, 0.4, 0.6, 0.6))})
    assert res.reason == "nothing to click found on screen (there? 0.00)" and obs.clicks == []


def test_no_box_answer_means_the_screen_cant_be_looked_at():
    obs = Obs()
    res, _, _ = run_click(ScreenAgent(obs, ZoomDecider()), screen(), {"target_visible": ans(0.99)})
    assert res.status == "needs_help" and res.reason == "the goal isn't in the list and the screen can't be looked at"
    assert obs.clicks == []


def test_box_on_a_padded_image_is_mapped_back_to_the_window():
    """A wide, short window is padded to 280 px high before Jev sees it: Box fractions are of the padded image."""
    obs = Obs()
    agent = ScreenAgent(obs, ZoomDecider(fail=True))
    run_click(agent, screen(size=(1000, 140)), {"target_visible": ans(0.9), "target": ans(box(0.1, 0.1, 0.3, 0.3))})
    [(fx, fy)] = obs.clicks
    assert (fx, fy) == (pytest.approx(0.2), pytest.approx(0.4))  # y doubled: 140 px padded to 280


def test_failed_click_is_recorded_and_the_loop_goes_on():
    obs = Obs(fail=RuntimeError("a screenshot must be taken first"))
    res, log, history = run_click(ScreenAgent(obs, ZoomDecider(fail=True)), screen(),
                                  {"target_visible": ans(0.9), "target": ans(box(0.1, 0.1, 0.3, 0.3))})
    assert res is None
    assert log == ["3. click on screen -> ERROR a screenshot must be taken first"]
    assert history == ["click on screen failed: a screenshot must be taken first"]


# ----------------------------------------------------------------- _draw_across


def run_draw(agent, scr, item=None, see=False, a=None):
    log, history = [], []
    res = agent._draw_across(5, scr, item, see, a or {}, log, history)
    return res, log, history


def test_draws_across_a_large_item_from_quarter_to_quarter():
    obs = Obs()
    canvas = Item("7", "ax", "Pane", "Canvas", (0.1, 0.2, 0.9, 0.8))
    res, log, history = run_draw(ScreenAgent(obs, None), screen(items=[canvas]), canvas)
    assert res is None
    [(fx, fy, tx, ty)] = obs.drags
    assert (fx, fy, tx, ty) == (pytest.approx(0.3), pytest.approx(0.35), pytest.approx(0.7), pytest.approx(0.65))
    assert history == [f"drew across {canvas.describe(False)} from middle-left to middle-right"]
    assert log == [f"5. {history[0]}"]


def test_small_item_uses_the_area_seen_on_screen():
    obs = Obs()
    tiny = Item("2", "ax", "Button", "Brush", (0.0, 0.0, 0.1, 0.1))  # 1% of the window: not an area to draw in
    run_draw(ScreenAgent(obs, None), screen(), tiny, see=True, a={"draw_area": ans(box(0.2, 0.2, 0.6, 0.6))})
    assert obs.drags == [(pytest.approx(0.3), pytest.approx(0.3), pytest.approx(0.5), pytest.approx(0.5))]


def test_area_seen_on_a_padded_image_is_mapped_back_and_kept_inside_the_window():
    obs = Obs()
    _, _, history = run_draw(ScreenAgent(obs, None), screen(size=(1000, 140)), None, see=True,
                             a={"draw_area": ans(box(0.0, 0.1, 1.0, 0.7))})
    # y: 0.1 -> 0.2, 0.7 -> 1.4 cut to 1.0; drag from a quarter to three quarters of (0.2, 1.0)
    assert obs.drags == [(pytest.approx(0.25), pytest.approx(0.4), pytest.approx(0.75), pytest.approx(0.8))]
    assert history[0].startswith("drew across the area seen on screen")


def test_item_without_a_position_and_no_look_asks_for_help():
    obs = Obs()
    res, log, _ = run_draw(ScreenAgent(obs, None), screen(), Item("1", "ocr", "text", "Canvas"), see=False,
                           a={"draw_area": ans(box(0.2, 0.2, 0.6, 0.6))})  # an area answer without an image is ignored
    assert (res.status, res.steps, res.reason) == ("needs_help", 4, "no area to draw/select found")
    assert obs.drags == [] and log == []


def test_no_item_and_no_area_answer_asks_for_help():
    res, _, _ = run_draw(ScreenAgent(Obs(), None), screen(), None, see=True, a={})
    assert res.status == "needs_help"


def test_failed_drag_is_recorded_and_the_loop_goes_on():
    obs = Obs(fail=RuntimeError("mouse is locked"))
    canvas = Item("7", "ax", "Pane", "Canvas", (0.1, 0.2, 0.9, 0.8))
    res, log, history = run_draw(ScreenAgent(obs, None), screen(), canvas)
    assert res is None
    assert log == ["5. full-width drag -> ERROR mouse is locked"]
    assert history == ["draw across failed: mouse is locked"]
