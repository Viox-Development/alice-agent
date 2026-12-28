# ruff: noqa: F811  (the fixtures of test_one_model are arguments here)
"""A long job of ALICE Live goes to computer_task as a whole when [computer_use] stream_commands is on: the model is told to, and
where it begins such a job by itself, what it says is `left` gives the rest away."""

from __future__ import annotations

import json

import pytest

from alice import feature_flags
from alice.tools.base import ToolResult
from alice.voice import deeds, one_model, one_model_bar
from alice.voice.one_model_bar import BarSession
from tests.test_one_model import app, calls, connect_bar, heard, here, idle, reflexes, says, talk  # noqa: F401
from tests.test_short_tools import config, live_agent

FORM = "Formu doldur: adı Ayla, şehri Van. Haber istemiyor"


def bar(on=True):
    cfg = config()
    cfg.data["computer_use"] = {"stream_commands": on}
    s = BarSession(cfg, live_agent(cfg), open_mic=True)
    setup = s._setup("m")["setup"]
    return s, {d["name"]: d["description"] for t in setup["tools"] for d in t["functionDeclarations"]}, setup["systemInstruction"]["parts"][0]["text"]


def test_the_model_is_told_one_thing_about_long_jobs():
    _s, tools, text = bar(False)
    assert "computer_task" not in text + json.dumps(tools) and one_model_bar._ALL_BY_HAND in text
    assert one_model_bar._ALL_BY_HAND in one_model.ONE_MODEL_PROMPT  # else nothing would be put in its place
    _s, tools, text = bar()
    assert "# More than one step" in text and one_model_bar._FEW_BY_HAND in text and one_model_bar._ALL_BY_HAND not in text
    assert all("computer_task" in tools[n] for n in ("reflex", "hands")) and "computer_task" not in tools["play"]


def step(name="reflex", **args):
    return [{"id": "c1", "name": name, "args": {"goal": "\"Ad\" alanına yaz", "text": "Ayla", **args}}]


@pytest.mark.parametrize("left, made, given", [
    ("şehir, haber kutusu, kaydet", 0, True), ("kaydet", 0, True), ("", 1, True), ("", 0, False), (" - ", 0, False)])
def test_one_step_is_the_models_and_all_beyond_it_goes_to_the_commands(left, made, given):
    s, _tools, _text = bar()
    s._steps_made = [("reflex", "{}", "done")] * made
    got = s._whole(step(left=left), FORM)
    assert ("run" in got[0]) is given
    if given:
        name, args = got[0]["run"]
        assert name == "computer_task" and FORM in args["goal"] and left in args["goal"] and ("done or tried already" in args["goal"]) is bool(made)


def test_a_list_of_steps_goes_too():
    s, _tools, _text = bar()
    one = {"do": "click", "points": [[1, 1]]}
    assert "run" not in s._whole([{"id": "c1", "name": "hands", "args": {"steps": [one, one]}}], FORM)[0]
    assert s._whole([{"id": "c1", "name": "hands", "args": {"steps": [one] * 3}}], FORM)[0]["run"] == ("computer_task", {"goal": FORM})
    s._steps_made = [("windows", "{}", "opened")]
    assert "run" not in s._whole(step(), FORM)[0], "opening an app was no step on the screen"


def test_steps_in_a_call_each_are_a_list_too():
    """A real model pressed six buttons so, the first at the wrong place, and then all of them twice more."""
    s, _tools, _text = bar()
    told = []
    s._answer = lambda calls, text: told.append([c["id"] for c in calls])
    calls = [{**step()[0], "id": f"c{n}"} for n in range(6)]
    got = s._whole(calls, FORM)
    assert len(got) == 1 and got[0]["id"] == "c0" and got[0]["run"][0] == "computer_task" and told == [["c1", "c2", "c3", "c4", "c5"]]


def test_a_step_that_came_to_nothing_counts_too():
    s, _tools, _text = bar()
    s._as_call(step()[0])
    assert s._whole(step(), FORM)[0]["run"][0] == "computer_task"
    s.leave()
    assert "run" not in s._whole(step(), FORM)[0], "another request"


def test_what_stays_with_the_model():
    left = "şehir, haber kutusu, kaydet"
    s, _tools, _text = bar(False)
    assert "run" not in s._whole(step(left=left), FORM)[0], "off"
    s, _tools, _text = bar()
    assert "run" not in s._whole([*step(), *step()], FORM)[0], "two at once are as good as one call of hands"
    assert "run" not in s._whole([*step(), *step("sketch"), *step()], FORM)[0], "not all of them are steps on the screen"
    for other in (step("play", left=left), step("hands", left=left, repeat={"times": 9}), step("hands", left=left, more=True)):
        assert "run" not in s._whole(other, FORM)[0]
    s.agent.lasting = "ben dur diyene kadar oyna"
    assert "run" not in s._whole(step(left=left), FORM)[0]
    s.agent.lasting, s._steps_made = "", [("computer_task", "{}", "done: x")]
    assert "run" not in s._whole(step(left=left), FORM)[0], "once: what is missing after it the model does itself"


def test_work_that_still_goes_on_is_not_given_away(monkeypatch):
    """A long text was still being typed. The empty call that waits for it became the whole job, and it was done twice."""
    s, _tools, _text = bar()
    s._tried = 1
    one = {"do": "key", "keys": "x"}
    assert "run" not in s._whole([{"id": "c1", "name": "hands", "args": {}}], FORM)[0]
    assert "run" not in s._whole([{"id": "c1", "name": "hands", "args": {"steps": [one], "instead": True}}], FORM)[0]
    assert "run" in s._whole(step(), FORM)[0]
    monkeypatch.setattr(one_model_bar.going_on, "now", lambda ctx: object())
    assert "run" not in s._whole(step(), FORM)[0]


def test_what_worked_is_named_so_that_it_is_not_done_again():
    s, _tools, _text = bar()
    s._steps_made = [("reflex", '{"goal": "Gönder düğmesine tıkla"}', "clicked")]
    goal = s._whole(step(), FORM)[0]["run"][1]["goal"]
    assert "don't do them again" in goal and "Gönder düğmesine tıkla" in goal


def test_the_end_of_a_long_request_goes_with_the_job():
    asked = "Bu metni belgeye yaz: " + "kelime " * 300 + "ve sakın gönderme"
    messages = [{"role": "user", "content": asked}]
    assert "gönderme" not in one_model_bar._wish(messages)  # a reminder may be short
    whole = one_model_bar._wish(messages, each=4000, all_of_it=6000)
    s, _tools, _text = bar()
    assert whole.endswith("ve sakın gönderme") and "ve sakın gönderme" in s._whole(step(left="kaydet"), whole)[0]["run"][1]["goal"]


def test_a_job_that_failed_is_not_given_away_a_second_time():
    s, _tools, _text = bar()
    s._as_call({"id": "c1", "name": "computer_task", "args": {"goal": FORM}})
    assert "run" not in s._whole(step(left="kaydet"), FORM)[0]
    s.leave()
    assert "run" in s._whole(step(left="kaydet"), FORM)[0], "another request"


@pytest.mark.parametrize("status", ["fail", "error", "max_steps", "stopped", "needs_user"])
def test_what_did_not_get_to_its_end_is_no_step_that_worked(status):
    came = f"{status}: düğme yok\nsteps:\n1. click 5,5"
    assert deeds.failed(came) and deeds.failed(one_model_bar.NOT_THE_REST + came)
    assert not deeds.failed("done: the error: line is gone") and not deeds.failed(one_model_bar.DID_THE_REST + "done: form dolu")


@pytest.mark.parametrize("asked, came, again", [
    (FORM, "done: form dolu", False), (FORM + ", sonra ne yazdığını söyle", "done: form dolu", True), (FORM, "fail: düğme yok", True)])
def test_a_form_is_done_in_one_go(app, monkeypatch, asked, came, again):
    """When the other hand says it is done, the model isn't asked again: it pressed everything once more. Words that were asked for it still says."""
    st, _ = app
    monkeypatch.setitem(feature_flags._overrides, "stream_commands", True)
    sent = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard(asked), calls("reflex", goal="\"Ad\" alanına yaz", at=[100, 100], text="Ayla", left="şehir, haber kutusu, kaydet"))
        elif "toolResponse" in m:
            sent.append(m["toolResponse"]["functionResponses"])
            w.say(says("Doldurdum."))
    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    clicks, jobs = reflexes(chat, monkeypatch), []
    monkeypatch.setattr(chat.agent.tools["computer_task"], "run", lambda ctx, goal="", **kw: jobs.append(goal) or ToolResult(came))
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert clicks == [] and len(jobs) == 1 and FORM in jobs[0] and "haber kutusu" in jobs[0]
    row = sent[0][0]
    assert (row["id"], row["name"]) == ("c1", "reflex") and row["response"]["result"] == (one_model_bar.DID_THE_REST if came.startswith("done") else one_model_bar.NOT_THE_REST) + came
    answers = [m["content"] for m in chat.agent.messages if m["role"] == "assistant" and m.get("content")]
    assert len(answers) == 1 and (answers == ["Doldurdum."]) is again


@pytest.mark.parametrize("asked, again", [(FORM, False), (FORM + " ve Spotify'da Teoman aç", True)])
def test_a_job_the_model_gave_away_itself_ends_there_too_unless_a_part_was_left_out(app, monkeypatch, asked, again):
    st, _ = app
    monkeypatch.setitem(feature_flags._overrides, "stream_commands", True)

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard(asked), calls("computer_task", goal=FORM))
        elif "toolResponse" in m:
            w.say(says("Doldurdum."))
    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    monkeypatch.setattr(chat.agent.tools["computer_task"], "run", lambda ctx, goal="", **kw: ToolResult("done: form dolu"))
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    answers = [m["content"] for m in chat.agent.messages if m["role"] == "assistant" and m.get("content")]
    assert ("Doldurdum." in answers) is again
