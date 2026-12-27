# ruff: noqa: F811  (the fixtures of test_one_model are arguments here)
"""ALICE Live does what it says, and goes on until "dur". The live model here is the one the user met: it says "açıyorum" and
calls nothing, talks after two moves of a game that should go on, and forgets what it was asked. The service is scripted;
nothing connects, clicks or records. scripts/skydive_check.py plays the same on a real Windows desktop."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS

import pytest

from alice.tools.base import ToolResult
from alice.voice import deeds, one_model, one_model_bar
from tests.test_one_model import (LOUD, QUIET, agent, app, bar, calls, connect_bar, ear_of, heard, here, hey, idle,  # noqa: F401
                                  reflexes, says, talk, until)

UNTIL = "2048 oyna ben dur diyene kadar devam et"


# ------------------------------------------------------------------ the words
@pytest.mark.parametrize("text", ["Açıyorum.", "Tamam, hemen tıklıyorum.", "Siyah rengi seçtim.", "Uçağı çizdim!", "Oynamaya devam ediyorum.",
                                  "Birazdan başlatacağım", "Yaptım.", "Tamamlandı.", "Opening it now.", "Done.", "I've clicked it.", "I'll open Paint."])
def test_an_answer_that_tells_of_a_deed(text):
    assert deeds.says_it_acts(text)


@pytest.mark.parametrize("text", ["Merhaba, buradayım.", "Ekranda Chrome açık görünüyor, yanında da Paint var.", "Anladım.", "Seni duyuyorum.",
                                  "Bunu yapamıyorum.", "Bulamadım.", "Hangi videoyu istiyorsun?", "Teşekkür ederim.", "Saat üçü beş geçiyor.",
                                  "Açayım mı?", "It is a game about numbers.", "I liked it."])
def test_an_answer_that_does_not(text):
    assert not deeds.says_it_acts(text)


@pytest.mark.parametrize("words, yes", [
    (UNTIL, True), ("ben dur diyene kadar devam et", True), ("sen devam et ben dur diyene kadar", True), ("hiç durma oyna", True), ("dur demeden durma", True),
    ("keep playing until I say stop", True), ("durmadan oyna", True), ("dur", False), ("devam et", False), ("2048 aç", False),
    ("bilgisayarım sürekli donuyor", False), ("şu videoyu durdur", False)])
def test_until_i_say_stop(words, yes):
    assert deeds.until_stop(words) is yes


def test_a_result_that_says_it_did_not_work_is_no_success():
    from alice.tools import hands, pointed

    for bad in (pointed.POINT_AT_IT, pointed.WHICH, f"done: click\nRESULT: {hands.NOT_SEEN}: nothing changed", "ERROR: no window"):
        assert deeds.failed(bad)
    for good in ("done: click on 'Siyah' (Button)\nRESULT: goal done.", "done: key right, then key down\nThe screen changed.", "instant command (scroll): done: x"):
        assert not deeds.failed(good)


# ------------------------------------------------------------------ "yaptım" with nothing behind it
def test_a_promise_goes_back_and_becomes_a_step(app, monkeypatch):
    """14:55 on the user's PC: five requests in a row answered with a sentence, and nothing happened."""
    st, _ = app

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("Paint'i aç siyahı seç"), says("Tamam, siyah rengi seçiyorum."))
        elif "called no tool" in json.dumps(m):
            w.say(calls("reflex", goal='"Siyah" rengine tıkla', at=[100, 700]))
        elif "toolResponse" in m:
            w.say(says("Siyah seçili."))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    assert got["text"] == "Paint'i aç siyahı seç"  # the words stay with the request
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert ran == ['"Siyah" rengine tıkla']
    assert [m["content"] for m in chat.agent.messages if m["role"] == "assistant" and m.get("content")] == ["Siyah seçili."]


def test_said_twice_with_nothing_done_the_user_hears_the_truth(app, monkeypatch):
    st, _ = app

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("Paint'i aç"), says("Açıyorum."))
        elif "called no tool" in json.dumps(m):
            w.say(says("Paint'i açtım."))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    until(lambda: chat.agent.messages[-1]["role"] == "assistant")
    assert chat.agent.messages[-1]["content"] == deeds.honest()


def test_nothing_at_all_after_a_promise_is_told_as_well(app, monkeypatch):
    st, _ = app
    monkeypatch.setattr("alice.voice.one_model_bar.BarSession.BETTER", 0.3)
    connect_bar(monkeypatch, lambda m, w: "activityEnd" in m.get("realtimeInput", {}) and w.say(heard("Paint'i aç"), says("Açıyorum.")))
    chat = st.live_chat()
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    until(lambda: chat.agent.messages[-1]["role"] == "assistant")
    assert got["text"] == "Paint'i aç" and chat.agent.messages[-1]["content"] == deeds.honest()


def test_a_question_and_a_chat_are_answered_as_they_are(app, monkeypatch):
    st, _ = app
    sent = []

    def on(m, w):
        sent.append(m)
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("Paint'i açtın mı?"), says("Evet, açtım."))

    connect_bar(monkeypatch, on)
    assert talk(st)["text"] == "Paint'i açtın mı?"
    assert "called no tool" not in json.dumps(sent)


def test_the_next_request_has_nothing_behind_it_either(app, monkeypatch):
    """The first of several was done; the promises to the ones after it came at 14:55, 14:56 and 14:57."""
    st, _ = app

    def on(m, w):
        if "called no tool" in json.dumps(m):
            w.say(calls("reflex", cid="c2", goal="paint", at=[1, 1]))
        elif "toolResponse" in m:
            w.say(says("Oldu."))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    v, tid = ear_of(st, monkeypatch)
    for said, goal in ((("ayarları aç", calls("reflex", goal="ayarlar", at=[1, 1])), "ayarlar"), (("Paint'i aç", says("Hemen açıyorum.")), "paint")):
        for _ in range(4):
            v.mic(tid, LOUD)
        until(lambda: v.ear.session is not None and v.ear.session.usable)
        ws.say(heard(said[0]), said[1])
        until(lambda goal=goal: goal in ran)
        until(lambda: not chat.busy)
        time.sleep(0.4)  # words sooner than a person can say them count to the answer before (WORDS_GRACE)
    v.end(tid)


def test_a_word_about_the_last_job_does_not_take_the_next_request(monkeypatch):
    """"Kaydettim." came while the user already said the next thing, and got their words."""
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    took = []
    s.on_step = took.append
    s.enter()
    s._acted = True
    s.leave()
    s._voice_at = time.monotonic() + 0.1  # they are speaking again
    ws.say(says("Kaydettim."))
    time.sleep(0.2)
    ws.say(heard("Paint'i aç"), calls("windows", action="open", target="paint"))
    until(lambda: took)
    assert took[0].calls and took[0].heard == "Paint'i aç" and not [m for m in ws.of("clientContent") if m.get("turnComplete")]
    s.close()


def test_a_claim_that_was_given_up_leaves_the_next_one_its_chance(app, monkeypatch):
    st, _ = app
    monkeypatch.setattr("alice.voice.one_model_bar.BarSession.BETTER", 0.2)
    first = []

    def on(m, w):
        if "called no tool" in json.dumps(m) and first:
            w.say(calls("reflex", goal="paint", at=[1, 1]))
        elif "toolResponse" in m:
            w.say(says("Oldu."))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    v, tid = ear_of(st, monkeypatch)
    v.mic(tid, LOUD)
    until(lambda: v.ear.session is not None and v.ear.session.usable)
    ws.say(heard("ayarları aç"), says("Açıyorum."))  # and nothing better comes
    until(lambda: chat.agent.messages[-1].get("content") == deeds.honest() and not chat.busy)
    time.sleep(0.4)
    first.append(1)
    ws.say(heard("Paint'i aç"), says("Hemen açıyorum."))
    until(lambda: ran == ["paint"])
    v.end(tid)


def test_what_was_typed_as_a_question_is_answered_as_it_is(app, monkeypatch):
    st, _ = app
    sent = []

    def on(m, w):
        sent.append(m)
        if m.get("clientContent", {}).get("turnComplete"):
            w.say(says("Kod yazdım."))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    st.send("bugün ne yaptın?", sid=chat.sid)
    idle(chat)
    assert chat.agent.messages[-1]["content"] == "Kod yazdım." and "called no tool" not in json.dumps(sent)


def test_done_on_top_of_a_failed_step_goes_back_once(app, monkeypatch):
    st, _ = app
    notes = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("siyahı seç sonra çiz"), calls("reflex", goal="siyah", at=[1, 1]))
        elif "last step's result says" in json.dumps(m):
            notes.append(m)
            w.say(calls("reflex", cid="c2", goal="siyah", at=[100, 700]))
        elif "toolResponse" in m:
            w.say(says("Siyahı seçtim."))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch, lambda kw: ToolResult("RESULT: NOT CONFIRMED: nothing changed" if kw["at"] == [1, 1] else "RESULT: goal done."))
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert len(ran) == 2 and len(notes) == 1 and chat.agent.messages[-1]["content"] == "Siyahı seçtim."


@pytest.mark.parametrize("text, yes", [("Oldu.", True), ("Tamam, oldu!", True), ("Hepsi oldu", True), ("Oldu bile.", True),
                                       ("Ne oldu bilmiyorum.", False), ("Olmadı.", False), ("Bir sorun oldu.", False), ("", False)])
def test_oldu_alone_says_that_it_is_done(text, yes):
    assert deeds.says_done(text) is yes


def test_oldu_on_top_of_a_failed_step_goes_back_and_elsewhere_it_stands(monkeypatch):
    """A window had closed, the click was refused, and "Oldu." reached the user."""
    s, _ws = bar(lambda m, w: None)
    s._wanted, s.in_turn, s._acted = "kodu notlar alanına yaz", True, True
    s._last = "ERROR: ALICE's own window is at that point, not the user's app (0 of 2 steps were done before it)"
    step = one_model_bar.Step(text="Oldu.")
    assert "last step's result says" in s._baseless(step)
    s._last = "done: click\nRESULT: goal done."
    assert s._baseless(step) == ""
    s._acted, s._last = False, ""
    assert s._baseless(step) == ""  # "all right"


# ------------------------------------------------------------------ "ben dur diyene kadar"
class Player:
    """Plays a move or two, then talks: "devam edeyim mi?", "devam ediyorum", "Oldu." or nothing at all."""

    TALK = ["İki hamle yaptım, devam edeyim mi?", "Oynamaya devam ediyorum.", "", "Güzel gidiyor!"]

    def __init__(self, words=UNTIL, start="activityEnd"):
        self.words, self.start, self.moves, self.talks, self.asked, self.wishes = words, start, 0, 0, False, []
        self.over = False

    def __call__(self, m, w):
        if self.start in m.get("realtimeInput", {}) and not self.asked:
            self.asked = True
            w.say(heard(self.words))
            self.move(w)
        elif "toolResponse" in m and not self.over:
            self.wishes.append(m["toolResponse"]["functionResponses"][-1]["response"].get("the_user_asked"))
            if self.moves % 2 == 0:
                text = self.TALK[self.talks % len(self.TALK)]
                self.talks += 1
                w.say(says(text) if text else {"serverContent": {"turnComplete": True}})
            else:
                self.move(w)
        elif "have not said stop" in json.dumps(m) and not self.over:
            self.move(w)

    def move(self, w):
        self.moves += 1
        w.say(calls("reflex", cid=f"m{self.moves}", goal="oyna", keys=["right", "down"]))


def test_a_game_goes_on_until_dur(app, monkeypatch):
    """"BEN DUR DİYENE KADAR DEVAM ET DİYORM MESELA DURUYO 2 ADM SONRA"."""
    st, _ = app
    model = Player(start="audio")
    ws = connect_bar(monkeypatch, model)
    monkeypatch.setattr("alice.voice.one_model_bar.BarSession.QUIET", 0.05)
    chat = st.live_chat()
    chat.agent.max_steps = chat.agent._cfg_steps = 5  # nor does the step limit end it
    ran = reflexes(chat, monkeypatch)
    v, tid = ear_of(st, monkeypatch)
    for _ in range(4):
        v.mic(tid, LOUD)
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), len(ran) >= 14)[2], 20)
    assert chat.busy
    model.over = True
    ws.say(heard("dur"))
    until(lambda: not chat.busy, 5)
    n = len(ran)
    time.sleep(0.5)
    assert len(ran) == n and not chat.agent.lasting
    assert set(filter(None, model.wishes)) == {UNTIL}  # each result says what it is for
    v.end(tid)


def test_it_ends_when_there_is_nothing_more_to_do(app, monkeypatch):
    """No endless loop either: a reason given twice is a reason."""
    st, _ = app

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard(UNTIL), calls("reflex", goal="oyna", keys=["right"]))
        elif "toolResponse" in m or "have not said stop" in json.dumps(m):
            w.say(says("Oyun penceresi kapanmış."))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert len(ran) == 1 and chat.agent.messages[-1]["content"] == "Oyun penceresi kapanmış."


def test_the_chat_model_goes_on_too_and_devam_et_takes_the_job_up_again(app, monkeypatch):
    st, provider = app
    chat = st.live_chat()
    a = chat.agent
    a._keep_on(UNTIL)
    assert a.lasting == UNTIL and "Take the next step" in a._not_over("Biraz oynadım.")
    a._keep_on("aferin")
    assert a.lasting == UNTIL
    a._keep_on("bırak onu, Paint'i aç")
    assert "Paint'i aç" in a.lasting and UNTIL[:20] in a._not_over("Tamam.")
    a.lasting = ""  # the turn ended by itself
    a._keep_on("niye durdun, devam et")
    assert a.lasting == UNTIL
    a.lasting = ""
    a._keep_on("Paint'i aç")
    a._keep_on("devam et")
    assert a.lasting == ""  # that is about Paint now
    a.keeps_on = False  # any other chat
    a._keep_on(UNTIL)
    assert a.lasting == ""


def test_a_job_outlives_its_connection(app, monkeypatch):
    """A lost connection gave the job to the chat model, which needs seconds for a step."""
    st, provider = app
    got_notes = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("ayarları aç, sonra sesi kıs"), calls("reflex", goal="ayarlar", at=[1, 1]))
        elif "toolResponse" in m:
            w.say(says("Ses kısık.") if m["toolResponse"]["functionResponses"][0]["id"] == "c2" else ConnectionError("1006"))
        elif "new connection in the middle" in json.dumps(m):
            got_notes.append(json.dumps(m, ensure_ascii=False))
            w.say(calls("reflex", cid="c2", goal="ses", at=[2, 2]))

    from tests.test_one_model import Service

    made = []

    def opened(self):
        self.model = "one-model m"
        made.append(Service(on))
        return made[-1]

    monkeypatch.setattr(one_model.ScreenSession, "_open", opened)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert ran == ["ayarlar", "ses"] and len(made) == 2 and chat.agent.messages[-1]["content"] == "Ses kısık."
    assert "ayarları aç, sonra sesi kıs" in got_notes[0] and "clicked" in got_notes[0]


# ------------------------------------------------------------------ "Hey Alice"
def test_hey_alice_goes_on_until_dur_too():
    import queue
    import threading

    model = Player()
    ag = agent()
    s, ws = hey(model, ag)
    s.tool_budget = 3
    stop = threading.Event()
    first = []

    def on(m, w):
        if m.get("clientContent", {}).get("turnComplete") and not first:
            first.append(1)
            w.say(heard(UNTIL))
            model.asked = True
            model.move(w)
        else:
            model(m, w)

    ws.on = on
    t = threading.Thread(target=lambda: s.converse(UNTIL, queue.Queue(), stop), daemon=True)
    t.start()
    until(lambda: len(ag.ran) >= 10, 15)
    assert s.lasting == UNTIL
    model.over = True
    ws.say(heard("dur"))
    t.join(6)
    n = len(ag.ran)
    assert not t.is_alive() and s.lasting == ""
    time.sleep(0.2)
    assert len(ag.ran) == n
    stop.set()


def test_hey_alice_says_when_a_click_did_nothing():
    s, _ = hey(lambda m, w: None)
    s._turn = {"n": 0, "last": None, "seen": {}, "ok": 0, "errors": [], "calls": 0, "fails": {}, "at": time.monotonic()}
    s.agent._execute_calls = lambda cs: [ToolResult("RESULT: NOT CONFIRMED: nothing changed")]
    out = []
    s._run_call(NS(send=out.append), {"id": "a", "name": "reflex", "args": {"goal": "x", "at": [1, 1]}})
    assert s._turn["ok"] == 0 and s._turn["errors"]
    assert s._DONE_RX.search("Tıkladım, oldu.")


# ------------------------------------------------------------------ what the model is told of its hands
def test_the_live_model_is_told_to_point():
    for s in (bar(lambda m, w: None)[0], hey(lambda m, w: None)[0]):
        tools = {t["name"]: t for t in s._setup("m")["setup"]["tools"][0]["functionDeclarations"]}
        assert "at" in tools["reflex"]["parameters"]["properties"] and "target" not in tools["reflex"]["parameters"]["properties"]
    assert one_model.seen_args("reflex", {"at": [1, 2]}) == {"goal": "", "target": "desktop", "at": [1, 2]}
