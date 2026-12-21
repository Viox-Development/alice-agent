"""Screen agent corner cases: the trace file, typing text, the plan, consulting, a refused image request, failed
actions and the consultant built on the router. The model, the screen and the mouse are fakes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from alice.decider import Answer, Decision, DeciderError, _validate
from alice.reflex import agent as agent_mod
from alice.reflex.agent import ScreenAgent, make_consultant
from alice.reflex.perceive import Item, Screen

BOX = {"left": 0.4, "top": 0.4, "right": 0.6, "bottom": 0.6}


def button(key, label, rect, **kw):
    return Item(key, "ax", kw.pop("role", "Button"), label, rect, ref=int(key[1:]), **kw)


class Obs:
    """A window with named pages. `moves` says which (action, label) opens which page; anything can be made to fail."""

    def __init__(self, pages, page, moves=None, image=None, focused=""):
        self.pages, self.page, self.moves = pages, page, dict(moves or {})
        self.image, self.focused = image, focused
        self.acts: list[tuple] = []
        self.screen_error: Exception | None = None
        self.screen_ok = 10**6  # screen reads that work before screen_error is raised
        self.act_error: dict[str, Exception] = {}
        self.clicks: list[tuple] = []
        self.drag_error: Exception | None = None

    def screen(self, goal=""):
        error = self.screen_error
        if error is not None:
            if self.screen_ok <= 0:
                raise error
            self.screen_ok -= 1
        image = self.image(self.page) if callable(self.image) else self.image
        return Screen(self.page, "desktop", list(self.pages[self.page]), focused=self.focused, image=image)

    def act(self, action, item=None, text="", keys="", drop=None):
        if action in self.act_error:
            raise self.act_error[action]
        self.acts.append((action, item.label if item else None, text, keys))
        nxt = self.moves.get((action, item.label if item else None))
        if nxt:
            self.page = nxt

    def click_at(self, fx, fy):
        self.clicks.append((round(fx, 2), round(fy, 2)))

    def drag_at(self, fx, fy, tx, ty):
        error = self.drag_error
        if error is not None:
            raise error
        self.clicks.append(("drag", round(fx, 2), round(fy, 2), round(tx, 2), round(ty, 2)))


class Script:
    """A fake Jev: each step is a dict of answers (anything left out gets a quiet default), or an error to raise."""

    def __init__(self, *steps, images=False):
        self.steps, self.supports_images, self.calls = list(steps), images, []

    def decide(self, state, questions, images=None):
        _validate(questions)
        self.calls.append((state, questions, images))
        s = self.steps.pop(0)
        if isinstance(s, Exception):
            raise s
        first = {q: next(iter(c.criteria)) for q, c in questions.items() if hasattr(c, "criteria")
                 and q in ("item", "drop", "field")}
        defaults = {"action": ("choice", "click"), "done": ("noul", 0.05), "missing": ("noul", 0.05),
                    "key": ("choice", "enter"), "item": ("choice", first.get("item")),
                    "drop": ("choice", first.get("drop")), "field": ("choice", first.get("field")),
                    "target_visible": ("noul", 0.95), "target": ("box", BOX), "drag_visible": ("noul", 0.95),
                    "drag_source": ("box", BOX), "drop_place": ("box", BOX), "draw_area": ("box", BOX),
                    "changed_as_asked": ("noul", 0.0)}
        ans = {}
        for q in questions:
            kind, value = defaults[q]
            ans[q] = Answer(kind, s.get(q, value), s.get("conf", 0.9) if q == "action" else 0.9)
        return Decision(ans, "fake", 0.01)


PANEL = {"main": [button("i1", "Kaydet", (0.1, 0.9, 0.2, 0.95)), button("i2", "Ayarlar", (0.3, 0.9, 0.4, 0.95)),
                  button("i3", "Gönder", (0.8, 0.9, 0.9, 0.95))],
         "settings": [Item("i1", "ax", "Text", "Ayarlar açık", (0.1, 0.1, 0.5, 0.2))]}


def panel(**kw):
    return Obs(PANEL, "main", moves={("click", "Ayarlar"): "settings"}, **kw)


# ----------------------------------------------------------------------------------------------- helpers
def test_trace_file_is_halved_when_it_grows_too_big(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "TRACE_MAX", 50)
    trace = tmp_path / "trace.jsonl"
    trace.write_text("".join(f'{{"n": {n}}}\n' for n in range(10)), encoding="utf-8")
    ScreenAgent(panel(), None, trace_path=trace)._trace({"n": "new"})
    lines = trace.read_text(encoding="utf-8").splitlines()
    assert lines == [f'{{"n": {n}}}' for n in range(5, 10)] + ['{"n": "new"}']  # the older half is gone


def test_a_trace_that_cannot_be_written_does_not_stop_the_agent(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    ScreenAgent(panel(), None, trace_path=blocker / "trace.jsonl")._trace({"n": 1})  # its folder is a file
    assert blocker.read_text(encoding="utf-8") == "x"


def test_text_for_a_field_comes_from_the_one_input_or_the_writer():
    agent = ScreenAgent(panel(), None)
    field = Item("i1", "ax", "Edit", "Kullanıcı", (0.1, 0.1, 0.5, 0.2), editable=True)
    assert agent._text_for(field, "giriş yap", {"ad": "Hayat"}) == "Hayat"  # one input: used for any field
    with pytest.raises(DeciderError, match="no text to type"):
        agent._text_for(field, "giriş yap", {})
    agent.text_writer = lambda goal, where: f"{goal} -> {where}"
    assert agent._text_for(field, "giriş yap", {}) == "giriş yap -> Edit 'Kullanıcı' (top-left)"


def test_keyboard_text_comes_from_the_tool_then_the_one_input_then_the_writer():
    agent = ScreenAgent(panel(), None)
    agent._keyboard_text = "2^20="
    assert agent._keyboard("compute", {"x": "1"}) == "2^20="
    agent._keyboard_text = ""
    assert agent._keyboard("compute", {"x": "1"}) == "1"
    with pytest.raises(DeciderError, match="no text to type on the keyboard"):
        agent._keyboard("compute", {})
    agent.text_writer = lambda goal, where: where
    assert agent._keyboard("compute", {}).startswith("the whole window")


def test_second_look_that_fails_keeps_the_first_ranking():
    brain = Script(DeciderError("timeout"))
    agent = ScreenAgent(panel(), brain)
    scr = agent.obs.screen()
    first = Answer("choice", "i2", 0.45, {"i1": 0.4, "i2": 0.45, "i3": 0.15})
    assert agent._steady_item({}, scr, first, None, set()).label == "Ayarlar"
    assert set(brain.calls[0][1]) == {"item"}  # the second look was asked


def test_the_field_question_is_asked_only_when_there_are_several_fields():
    two = [Item("i1", "ax", "Edit", "Ad", (0.1, 0.1, 0.4, 0.15), editable=True),
           Item("i2", "ax", "Edit", "Soyad", (0.1, 0.2, 0.4, 0.25), editable=True)]
    agent = ScreenAgent(Obs({"form": two}, "form"), None)
    q = agent._questions(agent.obs.screen(), ["enter"], see=False)
    assert set(q["field"].criteria) == {"i1", "i2"}
    one = Obs({"form": two[:1]}, "form")
    assert "field" not in ScreenAgent(one, None)._questions(one.screen(), ["enter"], see=False)


# ----------------------------------------------------------------------------------------------- the plan
GOAL = "Önce ayarlar düğmesine tıkla, sonra ayarların açıldığını gör ve ardından orada bekle"


def test_plan_stops_when_the_steps_run_out_and_says_which_step_is_next():
    agent = ScreenAgent(panel(), Script({"item": "i2"}), translate=lambda g: g, settle=0)
    agent.plan = lambda g: ["Ayarlar düğmesine tıkla", "Ayarların açıldığını gör"]
    res = agent.run(GOAL, max_steps=1)
    assert res.status == "max_steps" and res.steps == 1
    assert res.reason == "the step limit ran out: 1/2 steps of the plan were done, next: Ayarların açıldığını gör"


def test_plan_step_that_changed_the_screen_but_never_said_done_is_reported_as_unsure(monkeypatch):
    monkeypatch.setattr(agent_mod, "PLAN_PART_STEPS", 2)
    obs = panel()
    brain = Script({"item": "i2"}, {"action": "press_key", "key": "escape"}, {"done": 0.95})
    agent = ScreenAgent(obs, brain, translate=lambda g: g, settle=0)
    agent.plan = lambda g: ["Ayarları aç ve bak", "Ayarların açıldığını gör"]
    res = agent.run(GOAL, max_steps=10)
    assert res.status == "steps_done" and res.steps == 2
    assert res.reason == ("all 2 steps of the plan were tried; it could not be confirmed that these steps finished: 1")
    assert obs.acts == [("click", "Ayarlar", "", ""), ("press_key", None, "", "escape")]


# ----------------------------------------------------------------------------------------------- consulting
def stuck_brain(*after):
    return Script({"item": "i1"}, {"item": "i1"}, *after)  # 'Kaydet' twice, nothing changes: stuck


def test_a_consultant_that_fails_leaves_the_stuck_result_to_the_main_model():
    agent = ScreenAgent(panel(), stuck_brain(), settle=0)

    def broken(situation):
        raise RuntimeError("the model is down")

    agent.consult = broken
    res = agent.run("bildirim ayarını bul")
    assert res.status == "needs_help" and "didn't change the screen twice" in res.reason


def test_a_consulted_step_that_needs_the_user_ends_the_run():
    obs = panel()
    agent = ScreenAgent(obs, stuck_brain({"item": "i3"}), settle=0)
    agent.consult = lambda situation: {"next": "Gönder düğmesine bas"}
    res = agent.run("bildirim ayarını bul")
    assert res.status == "needs_confirmation" and "Gönder" in res.reason
    assert "(consult 1) Gönder düğmesine bas" in res.log and ("click", "Gönder", "", "") not in obs.acts


# ----------------------------------------------------------------------------------------------- the loop
def test_typing_given_text_that_fails_is_logged_in_english_and_the_agent_goes_on():
    obs = panel()
    obs.act_error["type_keys"] = OSError("keyboard is locked")
    brain = Script({"done": 0.95})
    res = ScreenAgent(obs, brain, settle=0).run("hesapla", text="2^20=")
    assert res.status == "done"
    assert res.log[0].startswith("1. typing on the keyboard -> ERROR keyboard is locked")
    assert brain.calls[0][0]["recent_actions"][0].startswith("type_keys failed: keyboard is locked")


def test_failed_action_is_logged_in_english_and_the_agent_goes_on():
    obs = panel()
    obs.act_error["press_key"] = OSError("no window in front")
    brain = Script({"action": "press_key", "key": "escape"}, {"done": 0.95})
    res = ScreenAgent(obs, brain, settle=0).run("menüyü kapat")
    assert res.status == "done" and res.log[0].startswith("1. press_key -> ERROR no window in front")
    assert brain.calls[1][0]["recent_actions"][0].startswith("press_key failed: no window in front")


def test_hold_key_uses_the_chosen_key():
    # Holding 'w' moves the character on: the screen changes, so the held key counts as verified (#1362).
    obs = Obs({**PANEL, "walked": [Item("i1", "ax", "Text", "İleri gidildi", (0.1, 0.1, 0.5, 0.2))]}, "main",
              moves={("click", "Ayarlar"): "settings", ("hold_key", None): "walked"})
    obs.hold_seconds = 2.0
    brain = Script({"action": "hold_key", "key": "w"}, {"done": 0.95})
    res = ScreenAgent(obs, brain, settle=0).run("ileri yürü", keys=["w"])
    assert res.status == "done" and obs.acts == [("hold_key", None, "", "w")]
    assert brain.calls[1][0]["recent_actions"][0].startswith("held w for 2s")


def test_multiline_keyboard_text_is_not_typed_into_a_one_line_field():
    obs = panel(focused="Edit 'Dosya adı'")
    brain = Script({"action": "type_keys"}, {"done": 0.95})
    res = ScreenAgent(obs, brain, text_writer=lambda g, w: "1\n2\n3", settle=0).run("sayıları yaz")
    assert res.status == "done" and obs.acts == []
    assert res.log[0].startswith("1. not typed: the focus is in a single-line field (Edit 'Dosya adı')")
    assert brain.calls[1][0]["recent_actions"][0].startswith("did not type: keyboard focus is in Edit 'Dosya adı'")


def test_a_click_with_nothing_on_screen_to_click_asks_for_help():
    res = ScreenAgent(Obs({"empty": []}, "empty"), Script({"action": "click"}), settle=0).run("bir şey yap")
    assert res.status == "needs_help" and res.reason == "no item on screen to select"


def test_single_click_goal_keeps_evidence_when_tracking_changes():
    obs = panel()
    agent = ScreenAgent(obs, Script({"item": "i2"}), settle=0)
    agent.track_changes = True
    res = agent.run("Ayarlar düğmesine tıkla")
    assert res.status == "clicked" and res.title == "settings"
    [ev] = agent.evidence
    assert ev["changed"] and ev["action"].startswith("clicked Button 'Ayarlar'")
    assert "Ayarlar açık" in str(ev)


def test_single_click_goal_goes_on_when_the_screen_cannot_be_read_after_the_click():
    obs = panel()
    obs.screen_error, obs.screen_ok = OSError("UIA timeout"), 1  # the first read works, the rest fail
    # "preferences" is not written on the button: the decision engine picks it, not the rules of target.py
    res = ScreenAgent(obs, Script({"item": "i2"}), settle=0).run("tercihler düğmesine tıkla")
    assert obs.acts == [("click", "Ayarlar", "", "")]
    assert res.status == "error" and "could not read the screen" in res.reason  # the next step's read fails too


# ----------------------------------------------------------------------------------------------- visual decisions
def screen_image(page):
    return Image.new("RGB", (400, 300), "white" if page == "main" else "black")


def test_refused_image_request_goes_on_with_the_list_only():
    obs = panel(image=screen_image)
    brain = Script(DeciderError("images not allowed"), {"done": 0.95}, images=True)
    seen = []
    agent = ScreenAgent(obs, brain, emit=seen.append, settle=0)
    res = agent.run("tercihleri aç")
    assert res.status == "done" and agent.visual is False
    assert brain.calls[0][2] and brain.calls[1][2] is None and "screen" not in brain.calls[1][0]
    assert "target" not in brain.calls[1][1]  # the visual questions are not asked without the image
    assert any(line.startswith("no visual decision") for line in seen)


def test_a_second_decision_error_ends_the_run():
    obs = panel(image=screen_image)
    brain = Script(DeciderError("images not allowed"), DeciderError("rate limit"), images=True)
    res = ScreenAgent(obs, brain, settle=0).run("tercihleri aç")
    assert res.status == "error" and res.reason == "decision engine error: rate limit"


def test_nothing_more_to_click_after_a_change_that_looks_done_is_likely_done():
    obs = panel(image=screen_image)
    brain = Script({"item": "i2"}, {"missing": 0.9, "done": 0.7, "target_visible": 0.1}, images=True)
    res = ScreenAgent(obs, brain, settle=0).run("ayarları aç ve bildirimlere bak")
    assert res.status == "likely_done" and "done? 0.70" in res.reason


def test_nothing_to_click_on_screen_without_a_change_asks_for_help():
    obs = panel(image=screen_image)
    brain = Script({"missing": 0.9, "done": 0.7, "target_visible": 0.1}, images=True)
    res = ScreenAgent(obs, brain, settle=0).run("dişli ikonunu bul")
    assert res.status == "needs_help" and res.reason.startswith("nothing to click found on screen")
    assert obs.clicks == []


def test_single_click_goal_on_something_seen_on_screen_stops_after_the_click():
    obs = panel(image=screen_image)
    brain = Script({"missing": 0.9}, {"target_visible": 0.95, "target": BOX}, images=True)  # look, then zoom
    res = ScreenAgent(obs, brain, settle=0).run("dişli ikonuna tıkla")
    assert res.status == "clicked" and res.reason == "clicked where the goal was seen on screen"
    assert len(obs.clicks) == 1 and res.steps == 1


def test_a_drag_on_screen_that_fails_is_logged_and_the_agent_goes_on():
    obs = panel(image=screen_image)
    obs.drag_error = OSError("mouse is busy")
    brain = Script({"action": agent_mod.VISUAL_DRAG}, {"target_visible": 0.1}, {"done": 0.95}, images=True)
    res = ScreenAgent(obs, brain, settle=0).run("kartı sürükle")
    assert res.status == "done" and res.log[0].startswith("1. drag on screen -> ERROR mouse is busy")
    assert brain.calls[2][0]["recent_actions"][0].startswith("drag on screen failed: mouse is busy")


# ----------------------------------------------------------------------------------------------- consultant
class Router:
    def __init__(self, text):
        self.text, self.calls = text, []

    def chat(self, role, messages, **kw):
        self.calls.append((role, messages, kw))
        return SimpleNamespace(text=self.text)


def test_consultant_asks_the_brain_once_and_reads_the_json_from_its_answer():
    router = Router('Sure: {"next": "Click \'Ayarlar\'", "answer": "", "give_up": false} done')
    advice = make_consultant(router)({"goal": "ayarları aç", "on_screen": ["Button 'Ayarlar'"]})
    assert advice == {"next": "Click 'Ayarlar'", "answer": "", "give_up": False}
    [(role, messages, kw)] = router.calls
    assert role == "brain" and kw == {"temperature": 0, "max_tokens": 200}
    assert messages[0]["role"] == "system" and "Answer with JSON only" in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": '{"goal": "ayarları aç", "on_screen": ["Button \'Ayarlar\'"]}'}


@pytest.mark.parametrize("text", ["I can't tell.", None])
def test_consultant_without_json_gives_no_advice(text):
    assert make_consultant(Router(text))({"goal": "x"}) == {}


def test_a_decision_error_without_an_image_ends_the_run():
    res = ScreenAgent(panel(), Script(DeciderError("rate limit")), settle=0).run("tercihleri aç")
    assert res.status == "error" and res.reason == "decision engine error: rate limit" and res.steps == 0
