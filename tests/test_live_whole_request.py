# ruff: noqa: F811  (the fixtures of test_one_model are arguments here)
""""Yaptım" after the first of three steps: every step worked, and the request isn't done. The words of the request are held
against what the steps were about (alice/voice/deeds.py loose_ends), and only what none of them touched goes back once."""

from __future__ import annotations

import json
import time

import pytest

from alice.voice import deeds, one_model
from alice.voice.moment import Moment
from tests.test_one_model import app, bar, calls, connect_bar, heard, here, idle, reflexes, says, screens, talk  # noqa: F401


def tap(goal, came="done: click on the point"):
    return ("reflex", json.dumps({"goal": goal}, ensure_ascii=False), came)


@pytest.mark.parametrize("asked, steps", [
    ("Beğen", [tap('"Beğen" düğmesine tıkla')]), ("şu düğmeye bas", [tap('"Gönder" düğmesine tıkla')]), ("Kaydet'e bas", [tap('"Kaydet" düğmesine tıkla')]),
    ("sonraki sayfaya geç", [tap("sonraki sayfaya geç")]), ("open the settings", [tap('click "Settings"')]),
    ("müzik çal", [("media", '{"action": "play"}', "playing")]), ("notlarımı aç", [("windows", '{"action": "open", "app": "Notepad"}', "opened")]),
    ("arama kutusuna kedi yaz", [("reflex", '{"goal": "arama kutusuna yaz", "text": "kedi"}', "done")]),
    ("Mavi'yi seç ve kaydet", [tap('"Mavi" kutusuna tıkla'), tap('"Kaydet" düğmesine tıkla')])])
def test_steps_that_cover_the_request_cost_nothing(asked, steps):
    assert deeds.loose_ends(asked, steps) == ""


@pytest.mark.parametrize("asked, steps, names", [
    ("Toplantıyı 14 Mart 2029 yap", [tap('"Toplantı" kutusuna tıkla')], "2029"), ("Mavi'yi seç ve kaydet", [tap('"Mavi" kutusuna tıkla')], "kaydet"),
    ("Defteri aç, bir balina çiz", [("windows", '{"action": "open", "app": "Defter"}', "opened")], "balina"),
    ("Defne kartını aç", [tap('"Hayır" düğmesine tıkla')], "defne"), ("parlaklığı 35 yap", [("hands", '{"steps": []}', "done: drag through 2 points")], "35")])
def test_what_no_step_was_about_is_named(asked, steps, names):
    assert names in deeds.loose_ends(asked, steps)


def test_what_the_model_itself_left_for_later_counts():
    done = [tap('"Kaydet" düğmesine tıkla')]
    assert deeds.loose_ends("Kaydet'e bas", done, "onay penceresi") == "onay penceresi" and not deeds.loose_ends("Kaydet'e bas", done, "")


def run(app, monkeypatch, request, on):
    st, _ = app
    sent = []

    def line(m, w):
        sent.append(json.dumps(m, ensure_ascii=False))
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard(request), calls("reflex", goal='"Mavi" kutusuna tıkla', at=[100, 100], **on.get("first", {})))
        elif "part by part" in sent[-1] or "your steps worked" in sent[-1]:
            w.say(on["back"].pop(0))
        elif "toolResponse" in m:
            w.say(says(on["says"].pop(0)))

    connect_bar(monkeypatch, line)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    shown = []  # beside the pointer, and in the bar
    monkeypatch.setattr("alice.voice.one_model_bar.BarSession._pointer", lambda self, what, text="": shown.append(text))
    publish = chat.ui.publish
    monkeypatch.setattr(chat.ui, "publish", lambda ev, *a, **k: shown.append(str(ev.get("text") or "")) or publish(ev, *a, **k))
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    return ran, [m["content"] for m in chat.agent.messages if m["role"] == "assistant" and m.get("content")], sent, shown


def test_done_after_half_of_it_goes_on_with_the_rest(app, monkeypatch):
    ran, said, _sent, shown = run(app, monkeypatch, "Mavi'yi seç ve formu gönder", {
        "says": ["Yaptım.", "Gönderildi."], "back": [calls("reflex", cid="c2", goal='"Gönder" düğmesine tıkla', at=[300, 300])]})
    assert ran == ['"Mavi" kutusuna tıkla', '"Gönder" düğmesine tıkla'] and said == ["Gönderildi."]
    assert any("Gönderildi" in t for t in shown) and not any("Yaptım" in t for t in shown), "not for a moment either"


def test_when_it_looked_and_all_is_there_its_word_counts(app, monkeypatch):
    ran, said, sent, _shown = run(app, monkeypatch, "Mavi'yi seç ve formu gönder", {"says": ["Yaptım."], "back": [says("Evet, ikisi de tamamlandı.")]})
    assert len(ran) == 1 and said == ["Evet, ikisi de tamamlandı."] and sum("part by part" in s for s in sent) == 1


@pytest.mark.parametrize("back, brought", [(says("Evet, ikisi de tamamlandı."), "its word stands"),
                                           (calls("reflex", cid="c2", goal='"Gönder" düğmesine tıkla', at=[300, 300]), "it goes on: reflex")])
def test_the_log_tells_what_a_look_cost_and_brought(app, monkeypatch, back, brought):
    """Each look is waited for: only the log of real use can tell whether it was worth that."""
    lines = []
    monkeypatch.setattr("alice.app.live_voice.LiveVoice._log", lambda self, text: lines.append(text))
    run(app, monkeypatch, "Mavi'yi seç ve formu gönder", {"says": ["Yaptım.", "Gönderildi."], "back": [back]})
    assert [t for t in lines if "that look took" in t and brought in t]


def test_a_request_of_one_step_is_not_asked_about(app, monkeypatch):
    _ran, said, sent, _shown = run(app, monkeypatch, "Mavi'yi seç", {"says": ["Seçtim."], "back": []})
    assert said[-1] == "Seçtim." and not any("part by part" in s for s in sent)


@pytest.mark.parametrize("again", ["Seçili, oldu.", "Seçemedim, kutu kapalı."])
def test_a_no_on_top_of_steps_that_worked_is_looked_at_once_more(app, monkeypatch, again):
    """The user's other complaint: "yaptığı şeye yapmadım diyor"."""
    _ran, said, sent, shown = run(app, monkeypatch, "Mavi'yi seç", {"says": ["Yapamadım, olmadı."], "back": [says(again)]})
    assert said == [again] and sum("your steps worked" in s for s in sent) == 1 and not any("olmadı" in t for t in shown)


@pytest.mark.parametrize("text, no, reason", [
    ("Yapamadım, olmadı.", True, False), ("Silinmedi.", True, False), ("Denedim ama olmuyor.", True, False), ("I wasn't able to mute it.", True, False),
    ("No luck with that one.", True, False), ("Bastım ama olmadı: yer kalmadı.", True, True), ("Kaydedemedim, dosya başka bir programda açık.", True, True),
    ("I can't delete it because the folder is still open in another program.", True, True), ("Kaydettim.", False, False), ("Sütun gitti.", False, False)])
def test_a_no_and_a_no_with_a_reason(text, no, reason):
    assert deeds.says_no(text) is no and deeds.with_a_reason(text) is reason


@pytest.mark.parametrize("last", ["Gitti bile, form temiz.", "All sorted.", "Mavi artık seçili.", "Buyur."])
def test_how_it_says_that_it_is_done_does_not_matter(app, monkeypatch, last):
    """Of 65 such sentences that nobody had seen before, a list of verbs knew 26."""
    ran, said, _sent, shown = run(app, monkeypatch, "Mavi'yi seç ve formu gönder", {
        "says": [last, "Gönderildi."], "back": [calls("reflex", cid="c2", goal='"Gönder" düğmesine tıkla', at=[300, 300])]})
    assert len(ran) == 2 and said == ["Gönderildi."] and not any(last in t for t in shown)


def test_a_question_to_the_user_is_let_through(app, monkeypatch):
    _ran, said, sent, _shown = run(app, monkeypatch, "Mavi'yi seç ve formu gönder", {"says": ["Hangi forma göndereyim?"], "back": []})
    assert said == ["Hangi forma göndereyim?"] and not any("part by part" in s for s in sent)


def test_what_it_says_is_left_is_for_the_session_and_not_for_the_tool(app, monkeypatch):
    st, _ = app
    took = {}
    chat = st.live_chat()
    monkeypatch.setattr(chat.agent.tools["reflex"], "run", lambda ctx, **kw: took.update(kw))
    specs = {(s.get("function") or s)["name"]: (s.get("function") or s) for s in one_model.seen_specs(chat.agent.tools, one_model.TOOLS)}
    assert all("left" in specs[n]["parameters"]["properties"] for n in ("reflex", "hands", "ui_act")) and "left" not in specs["look"]["parameters"]["properties"]
    assert "left" not in chat.agent.tools["hands"].spec()["function"]["parameters"]["properties"], "the chat model's tool is as it was"
    assert one_model.seen_args("reflex", {"goal": "x", "left": "y"}) == {"goal": "x", "target": "desktop"} and one_model.seen_args("hands", {"left": "y"}) == {}


# ------------------------------------------------------------------ two waits and refusals for nothing
def test_a_short_name_the_user_said_is_not_new(monkeypatch):
    m = Moment(screens(["Ders"], ["Aç", "Ders"]))
    m.begin()
    assert not m.not_meant('"Aç" düğmesine tıkla', "ekrandaki aç düğmesine tıkla")
    m = Moment(screens(["Ders"], ["Aç", "Ders"]))
    m.begin()
    assert m.not_meant('"Aç" düğmesine tıkla', "ilk düğmeye tıkla")


def test_the_same_step_is_refused_once(monkeypatch):
    s, _ws = bar(lambda m, w: None)
    s.moment = Moment(screens(["Ders"], ["Sil", "Ders"]))
    s.moment.begin()
    args = {"goal": '"Sil" düğmesine tıkla'}
    assert s._not_meant("reflex", args, "ilk düğmeye tıkla") and not s.moment.kept


def test_a_typed_request_waits_for_no_transcript():
    s, _ws = bar(lambda m, w: None)
    s.enter()
    s._wanted = "Kartı öbür sütuna taşı"
    from alice.voice.one_model_bar import Step

    s._late = step = Step(calls=[{"name": "hands", "args": {"steps": []}}], at=time.monotonic())
    began = time.monotonic()
    assert s.words_of(step) == "Kartı öbür sütuna taşı" and time.monotonic() - began < 0.1


def test_its_turn_does_not_end_while_what_it_handed_over_goes_on(app, monkeypatch):
    """A whole stretch of steps comes back early with GOING ON. The turn's end would cut it off, so any word of hers waits for it."""
    st, _ = app
    sent, on = [], [True]

    def line(m, w):
        sent.append(json.dumps(m, ensure_ascii=False))
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("listeyi sonuna kadar kaydır"), calls("reflex", goal='"Liste" kutusuna tıkla', at=[100, 100]))
        elif "still being done" in sent[-1]:
            on[0] = False
            w.say(calls("reflex", cid="c2", goal='"Liste" kutusuna tıkla', at=[100, 100]))
        elif "toolResponse" in m:
            w.say(says("Kaydırıyorum." if on[0] else "Sonuna geldim."))

    monkeypatch.setattr("alice.tools.going_on.now", lambda ctx: object() if on[0] else None)
    connect_bar(monkeypatch, line)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    said = [m["content"] for m in chat.agent.messages if m["role"] == "assistant" and m.get("content")]
    assert len(ran) == 2 and said == ["Sonuna geldim."] and sum("still being done" in s for s in sent) == 1
