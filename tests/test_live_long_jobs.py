# ruff: noqa: F811  (the fixtures of test_one_model are arguments here)
"""A long job of ALICE Live goes to computer_task as a whole when [computer_use] stream_commands is on: the model is told to, and
where it begins such a job by itself, what it says is `left` gives the rest away."""

from __future__ import annotations

import json

import pytest

from alice import feature_flags
from alice.tools.base import ToolResult
from alice.voice import one_model, one_model_bar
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
        assert name == "computer_task" and FORM in args["goal"] and left in args["goal"] and ("done already" in args["goal"]) is bool(made)


def test_a_list_of_steps_goes_too():
    s, _tools, _text = bar()
    one = {"do": "click", "points": [[1, 1]]}
    assert "run" not in s._whole([{"id": "c1", "name": "hands", "args": {"steps": [one, one]}}], FORM)[0]
    assert s._whole([{"id": "c1", "name": "hands", "args": {"steps": [one] * 3}}], FORM)[0]["run"] == ("computer_task", {"goal": FORM})
    s._steps_made = [("windows", "{}", "opened")]
    assert "run" not in s._whole(step(), FORM)[0], "opening an app was no step on the screen"


def test_what_stays_with_the_model():
    left = "şehir, haber kutusu, kaydet"
    s, _tools, _text = bar(False)
    assert "run" not in s._whole(step(left=left), FORM)[0], "off"
    s, _tools, _text = bar()
    assert "run" not in s._whole([*step(left=left), *step(left=left)], FORM)[0], "several at once: it knows them all"
    for other in (step("play", left=left), step("hands", left=left, repeat={"times": 9}), step("hands", left=left, more=True)):
        assert "run" not in s._whole(other, FORM)[0]
    s.agent.lasting = "ben dur diyene kadar oyna"
    assert "run" not in s._whole(step(left=left), FORM)[0]
    s.agent.lasting, s._steps_made = "", [("computer_task", "{}", "done: x")]
    assert "run" not in s._whole(step(left=left), FORM)[0], "once: what is missing after it the model does itself"


def test_a_form_is_done_in_one_go_and_the_model_hears_of_the_whole(app, monkeypatch):
    st, _ = app
    monkeypatch.setitem(feature_flags._overrides, "stream_commands", True)
    sent = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard(FORM), calls("reflex", goal="\"Ad\" alanına yaz", at=[100, 100], text="Ayla", left="şehir, haber kutusu, kaydet"))
        elif "toolResponse" in m:
            sent.append(m["toolResponse"]["functionResponses"])
            w.say(says("Doldurdum."))
    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    clicks, jobs = reflexes(chat, monkeypatch), []
    monkeypatch.setattr(chat.agent.tools["computer_task"], "run", lambda ctx, goal="", **kw: jobs.append(goal) or ToolResult("done: form dolu"))
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert clicks == [] and len(jobs) == 1 and FORM in jobs[0] and "haber kutusu" in jobs[0]
    row = sent[0][0]
    assert (row["id"], row["name"]) == ("c1", "reflex") and row["response"]["result"].startswith(one_model_bar.DID_THE_REST) and "form dolu" in row["response"]["result"]
    assert [m["content"] for m in chat.agent.messages if m["role"] == "assistant" and m.get("content")] == ["Doldurdum."]
