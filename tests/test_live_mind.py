# ruff: noqa: F811  (the fixtures of test_one_model are arguments here)
"""What the one live model is told, remembers and how long it thinks (alice/voice/live_mind.py). The service is scripted."""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.providers import router as router_module
from alice.tools.base import ToolResult
from alice.voice import live_mind, live_models, one_model
from alice.voice.renew import Renewing
from tests.test_one_model import (LOUD, QUIET, Service, agent, app, asks, bar, calls, config, connect_bar, ear_of, heard, here, hey, idle,  # noqa: F401
                                  reflexes, says, talk, until)

THINKS = {"one_model_thinking": "low"}


def end(status="IDLE"):
    return {"serverContent": {"turnComplete": True, "interactionStatus": status}}


def words(text):
    return {"serverContent": {"outputTranscription": {"text": text}}}


# ------------------------------------------------------------------ the instructions
def told(s, model="gemini-live-1"):
    setup = s._setup(model)["setup"]
    return setup["systemInstruction"]["parts"][0]["text"], {d["name"]: d for t in setup["tools"] for d in t["functionDeclarations"]}


def test_the_bar_is_told_only_of_what_it_has(app):
    st, _ = app
    from alice.voice.one_model_bar import BarSession

    a = st.live_chat().agent
    a.sync_catalog()
    a.messages[0]["content"] += "\n<memory>how to write notes in the vault</memory>"
    text, tools = told(BarSession(st.cfg, a, open_mic=True))
    for nothing in ("load_tools", "Loadable tools", "run_command", "speech-to-text", "[saat", "<memory>", "with their words as the goal"):
        assert nothing not in text
    named = set(re.findall(r"`(\w+)`", text)) - {"at", "seconds", "keys", "left"}  # parameters
    assert named <= set(tools), named - set(tools)
    for d in tools.values():
        for other in ("web_fetch", "run_plan", "reflex target=", "computer ("):
            assert other not in json.dumps(d), d["name"]
    assert re.search(r"it was \d\d:\d\d, \w+ \d+ \w+ 20\d\d, UTC[+-]\d\d:\d\d", text)


def test_the_users_own_words_come_with_it(app, monkeypatch, tmp_path):
    st, _ = app
    from alice.config import alice_home
    from alice.voice.one_model_bar import BarSession

    alice_home().mkdir(parents=True, exist_ok=True)
    (alice_home() / "instructions.md").write_text("Bana kaptan de.", encoding="utf-8")
    monkeypatch.setitem(st.cfg.data.setdefault("live", {}), "instructions", "Tarayıcı olarak Firefox kullan.")
    text, _tools = told(BarSession(st.cfg, st.live_chat().agent))
    assert "Bana kaptan de." in text and "Firefox kullan" in text


def test_hey_alice_is_not_told_two_things_about_the_screen():
    s, _ws = hey(lambda m, w: None)
    text, _tools = told(s)
    assert "You see the screen" in text and "Called by voice" in text
    assert "action=screenshot" not in text and "run_plan" not in text


def test_a_service_that_is_not_connected_and_the_chat_models_advice_are_left_out():
    def tool(name, text, **props):
        return NS(spec=lambda: {"type": "function", "function": {"name": name, "description": text, "parameters": {
            "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in props.items()}, "required": list(props)}}})
    have = {"spotify": tool("spotify", "Spotify\n(not available right now: x)"), "web_search": tool("web_search", "follow up with web_fetch", query="q", max_results="n"),
            "look": tool("look", "as it is", box="b")}
    got = {s["function"]["name"]: s["function"] for s in one_model.seen_specs(have, one_model.TOOLS)}
    assert set(got) == {"web_search", "look"} and "web_fetch" not in got["web_search"]["description"]
    assert set(got["web_search"]["parameters"]["properties"]) == {"query"} == set(got["web_search"]["parameters"]["required"])
    assert got["look"]["description"] == "as it is"


# ------------------------------------------------------------------ what it still knows
def test_the_service_forgets_when_an_answer_is_made_from_less():
    w = live_mind.Window(9000)
    for n in (9000, 15000, 24000):
        w.answered({"promptTokenCount": n})
    assert not w.slid
    w.answered({"promptTokenCount": 23800})  # counted a little differently: nothing was dropped
    assert not w.slid
    w.answered({"promptTokenCount": 15500})
    assert w.slid
    w.told()
    w.answered({"promptTokenCount": 17000})
    assert not w.slid
    silent = live_mind.Window(3000)  # one that reports nothing
    for _i in range(3):
        silent.sent(live_mind.Window.PICTURE)
    assert silent.slid


CHAT = [{"role": "system", "content": "s"},
        {"role": "user", "content": "başlığı pembe yap"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "function": {"name": "reflex", "arguments": '{"goal": "\\"Başlık\\" satırına tıkla", "at": [1, 2]}'}}]},
        {"role": "tool", "tool_call_id": "a", "content": "RESULT: done"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "b", "function": {"name": "reflex", "arguments": '{"goal": "\\"Pembe\\" rengine tıkla"}'}}]},
        {"role": "tool", "tool_call_id": "b", "content": "ERROR: no window"},
        {"role": "assistant", "content": "Oldu."},
        {"role": "user", "content": "kaydet"}, {"role": "assistant", "content": "Kaydettim."}]


def test_the_story_has_the_steps_and_the_newest_requests():
    text = live_mind.story(CHAT)
    assert text.splitlines() == ["User: başlığı pembe yap", '(done: reflex "Başlık" satırına tıkla; reflex "Pembe" rengine tıkla (did not work))', "ALICE: Oldu.",
                                 "User: kaydet", "ALICE: Kaydettim."]
    long = CHAT[:1] + [{"role": r, "content": f"{r} {i} " + "x" * 300} for i in range(30) for r in ("user", "assistant")]
    text = live_mind.story(long, limit=20)
    assert "user 29" in text and "user 3 " not in text and len(text) < 3000
    assert live_mind.story([]) == live_mind.story(None) == ""
    assert live_mind.steps_so_far(CHAT[:6]) == 'reflex "Başlık" satırına tıkla; reflex "Pembe" rengine tıkla (did not work)'


def test_after_it_forgot_it_is_told_again_with_the_next_words(app, monkeypatch):
    st, _ = app
    n = []

    def on(m, w):
        if "audio" not in m.get("realtimeInput", {}) or m["realtimeInput"]["audio"]["data"].startswith("AAAA") or n and n[-1] > time.monotonic() - 1.5:
            return
        n.append(time.monotonic())
        size = {1: 24000, 2: 15000}.get(len(n), 16000)
        w.say(heard(["benim adım kaptan", "nasılsın", "ne haber"][min(len(n), 3) - 1]), {**words("Tamam."), "usageMetadata": {"promptTokenCount": size}},
              {"serverContent": {"turnComplete": True}})
    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    v, tid = ear_of(st, monkeypatch)
    for i in range(1, 4):
        until(lambda i=i: (v.mic(tid, LOUD), time.sleep(0.02), len(n) >= i)[2], 10)
        until(lambda i=i: (v.mic(tid, QUIET), time.sleep(0.02), sum(m.get("role") == "assistant" for m in chat.agent.messages) >= i and not chat.busy)[2], 10)
        end_of = time.monotonic() + 1.6
        while time.monotonic() < end_of:
            v.mic(tid, QUIET)
            time.sleep(0.05)
    notes = [t["parts"][0]["text"] for c in ws.of("clientContent") for t in c["turns"]]
    again = [t for t in notes if "no longer see the beginning" in t]
    assert len(again) == 1 and "benim adım kaptan" in again[0] and notes.index(again[0]) == len(notes) - 1
    assert all(re.search(r"It is \d\d:\d\d, ", t) for t in notes if t.startswith("[The screen"))
    v.end(tid)


# ------------------------------------------------------------------ how long it thinks
@pytest.mark.parametrize("model, want, how", [("gemini-live-1", "low", "LOW"), ("gemini-4-live", "High", "HIGH"), ("gemini-live-2.5", "medium", "MEDIUM"),
                                              ("gemini-3.8-live", "low", ""), ("gemini-live-1", "auto", ""), ("gemini-live-1", "minimal", ""), ("gemini-live-1", "huge", "")])
def test_only_a_model_that_takes_a_level_gets_one(model, want, how):
    assert live_mind.level(want, model) == how


def test_a_thinking_session_blocks_on_nothing():
    for s in (bar(lambda m, w: None, cfg=config(**THINKS))[0], hey(lambda m, w: None, cfg=config(**THINKS))[0]):
        setup = s._setup("gemini-live-1")["setup"]
        assert setup["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}
        assert {d["behavior"] for t in setup["tools"] for d in t["functionDeclarations"]} == {"NON_BLOCKING"}
        assert "thinkingConfig" not in s._setup("gemini-3.8-live")["setup"]["generationConfig"]
    s, _ = bar(lambda m, w: None)
    assert "thinkingConfig" not in s._setup("gemini-live-1")["setup"]["generationConfig"]


def test_a_model_that_refuses_to_think_is_opened_without_it():
    tried = []

    def connect(*a, **k):
        ws = Service()
        send = ws.send

        def once(raw):
            m = json.loads(raw)
            if "setup" in m:
                tried.append(m["setup"])
                if "thinkingConfig" in m["setup"]["generationConfig"]:
                    ws.say({"error": {"message": "1007 thinking level not supported"}})
                    return
            send(raw)
        ws.send = once
        return ws
    from alice.voice.one_model_bar import BarSession

    s = BarSession(config(**THINKS), agent(), connect=connect)
    s._open()
    assert len(tried) == 2 and tried[0]["model"] == tried[1]["model"] and s.how == "" and s.model.endswith(live_models.KNOWN[0])
    assert "mediaResolution" in tried[1]["generationConfig"]  # only what it refused was left out
    assert "thinks" in s.refused[live_models.KNOWN[0]]


def test_a_remark_on_the_way_ends_nothing(app, monkeypatch):
    st, _ = app
    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("Kaydet'e bas sonra kapat"), words("Hemen bakıyorum. Şimdi tıklıyorum."), {"serverContent": {"generationComplete": True}}, end("IN_PROGRESS"),
                  calls("reflex", "c1", goal='"Kaydet" düğmesine tıkla', at=[100, 700]))
        elif "toolResponse" in m:
            assert not any("scheduling" in r for r in m["toolResponse"]["functionResponses"])
            if len(w.of("toolResponse")) == 1:
                w.say(words("Şimdi kapatıyorum."), end("IN_PROGRESS"), calls("reflex", "c2", goal='"Kapat" düğmesine tıkla', at=[10, 990]))
            else:
                w.say(words("İkisi de tamam."), end())
    ws = connect_bar(monkeypatch, on)
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda self: (setattr(self, "model", "one-model gemini-live-1"), setattr(self, "how", "LOW"), ws)[2])
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert ran == ['"Kaydet" düğmesine tıkla', '"Kapat" düğmesine tıkla']
    assert chat.agent.messages[-1]["content"] == "İkisi de tamam."
    assert not any("called no tool" in json.dumps(m) for m in ws.sent)


def test_a_thinking_connection_is_not_renewed_in_the_middle_of_a_job():
    r = Renewing(NS(), lambda handle: None)
    r._owed = True
    r._in(json.dumps({"serverContent": {"modelTurn": {}, "turnComplete": True, "interactionStatus": "IN_PROGRESS"}}))
    assert r._owed
    r._in(json.dumps(end()))
    assert not r._owed


def test_hey_alice_thinks_to_the_end_before_the_answer_is_over():
    def on(m, w):
        if asks(m):
            w.say(words("Bir bakayım."), end("IN_PROGRESS"), calls("reflex", goal='"Mavi" videosuna tıkla'))
        elif "toolResponse" in m:
            w.say(words("Açtım."), end())
    ag = agent()
    s, ws = hey(on, ag, cfg=config(**THINKS))
    s.converse("mavi videoya tıkla", queue.Queue(), threading.Event())
    assert ag.ran[0][0] == "reflex" and not s.lost and not any("scheduling" in r for t in ws.of("toolResponse") for r in t["functionResponses"])


# ------------------------------------------------------------------ the stronger model beside it
class Strong:
    def __init__(self, answer="Toplam 340 lira.", wait=0.0):
        self.answer, self.wait, self.asked = answer, wait, []

    def newest(self, ref):
        return "gemini:gemini-9-flash" if ref == live_mind.ADVISOR else None

    def chat(self, model, messages, **kw):
        self.asked.append((model, messages))
        time.sleep(self.wait)
        if isinstance(self.answer, Exception):
            raise self.answer
        return NS(message={"content": self.answer})


@pytest.fixture
def strong(app, monkeypatch):
    st, _ = app
    router, mine = st.live_chat().agent.router, Strong()
    for name in ("newest", "chat"):
        monkeypatch.setattr(type(router), name, lambda self, *a, _n=name, **k: getattr(mine, _n)(*a, **k), raising=False)
    monkeypatch.setattr("alice.voice.one_model_bar.screen_frame", lambda width=1280: "V0lERQ==")
    return st, mine


def test_a_hard_question_goes_to_the_stronger_model_and_its_answer_to_the_user(strong, monkeypatch):
    st, mine = strong

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("bunların toplamı ne"), words("Bir bakayım."), calls("think", "t1", question="tablodaki tutarların toplamı"), {"serverContent": {"turnComplete": True}})
        elif "toolResponse" in m:
            row = m["toolResponse"]["functionResponses"][0]
            assert row["id"] == "t1" and "340" in row["response"]["result"] and "scheduling" not in row
            w.say(says("Toplam 340 lira."))
    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert got["text"] == "bunların toplamı ne" and chat.agent.messages[-1]["content"] == "Toplam 340 lira."
    model, messages = mine.asked[0]
    text, image = messages[0]["content"]
    assert model == "gemini:gemini-9-flash" and "tablodaki tutarların toplamı" in text["text"] and image["image_url"]["url"].endswith("V0lERQ==")


@pytest.mark.parametrize("answer, wait", [(RuntimeError("quota"), 0.0), ("geç", 1.0)])
def test_without_its_answer_she_goes_on_by_herself(strong, monkeypatch, answer, wait):
    st, mine = strong
    mine.answer, mine.wait = answer, wait
    monkeypatch.setattr(live_mind, "PATIENCE", 0.4)
    got_back = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("hangisi daha uygun"), calls("think", "t1", question="hangisi"), {"serverContent": {"turnComplete": True}})
        elif "toolResponse" in m:
            got_back.append(m["toolResponse"]["functionResponses"][0]["response"]["result"])
            w.say(says("Soldaki daha uygun."))
    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    time.sleep(max(0.0, wait - 0.3))
    assert chat.agent.messages[-1]["content"] == "Soldaki daha uygun." and len(got_back) == 1 and got_back[0].startswith("no answer")


def test_the_steps_that_do_not_need_it_are_not_kept_waiting(strong, monkeypatch):
    st, mine = strong
    mine.wait = 0.8
    at = {}

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            at["said"] = time.monotonic()
            w.say(heard("listeyi aç, en ucuzunu seç"), calls("think", "t1", question="en ucuzu hangisi"), calls("reflex", "c1", goal='"Liste" düğmesine tıkla', at=[1, 1]))
        elif "toolResponse" in m:
            row = m["toolResponse"]["functionResponses"][0]
            if row["name"] == "think":
                w.say(calls("reflex", "c2", goal='"Ova" satırına tıkla', at=[5, 5]))
            elif row["id"] == "c2":
                w.say(says("Ova en ucuzu, seçtim."))
    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = []
    monkeypatch.setattr(chat.agent.tools["reflex"], "run", lambda ctx, **kw: (ran.append((kw["goal"], time.monotonic())), ToolResult("goal done; the screen changed"))[1])
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert [g for g, _t in ran] == ['"Liste" düğmesine tıkla', '"Ova" satırına tıkla'] and ran[0][1] - at["said"] < 0.7


def test_no_gemini_and_turned_off_mean_no_such_tool():
    assert live_mind.advisor(NS(data={}), Strong()) == "gemini:gemini-9-flash"
    assert live_mind.advisor(NS(data={"live": {"one_model_advisor": ""}}), Strong()) == ""
    assert live_mind.advisor(NS(data={}), NS()) == "" and router_module.Router.newest
    text = live_mind.instructions(NS(data={}), [], think=False)
    assert "`think`" not in text


# ------------------------------------------------------------------ what the log says of a claim that went back
def test_the_log_tells_a_step_that_was_not_confirmed_from_one_that_never_was():
    from alice.voice.one_model_bar import BarSession

    s = BarSession(config(), agent())
    assert s._why_back().endswith("had not; sent back to do it")
    s._acted, s._steps_made = True, [("hands", "gizli pencere", "x")]
    s._last = "gizli yazı\nRESULT: NOT CONFIRMED: nothing on the screen changed."
    told_ = s._why_back()
    assert "(hands) says NOT CONFIRMED" in told_ and "gizli" not in told_
    s._last = "RESULT: done"
    assert "does not fit its steps" in s._why_back()


def at(minutes, text, now):
    from datetime import timedelta

    when = now - timedelta(minutes=minutes)
    return {"role": "user", "content": f"{text}\n\n[saat {when:%H:%M}, {when:%a %Y-%m-%d}, UTC+03:00; core mode: work]", "_display": text}


def test_the_story_names_the_requests_before_the_newest_ones():
    from datetime import datetime

    now = datetime.now()
    chat = CHAT[:1] + [m for i in range(9) for m in (at(9 - i, f"istek {i}", now), {"role": "assistant", "content": f"cevap {i}"})]
    first, *rest = live_mind.story(chat).splitlines()
    assert first.startswith("Before that they said: ") and all(f"istek {i}" in first for i in range(3)) and "istek 3" not in first
    assert rest[0] == "User: istek 3" and rest[-1] == "ALICE: cevap 8"
    chat[1] = at(60 * 24, "dünkü iş", now)
    assert "dünkü" not in live_mind.story(chat)


def test_a_step_of_her_own_is_no_request_in_the_story():
    from alice.session import OWN_STEP

    chat = [*CHAT[:6], {"role": "user", "content": f'{OWN_STEP}: "2048" sekmesine tıkla]', "_kind": "system_note"},
            {"role": "assistant", "content": "Açtım."}, {"role": "user", "content": "(said aloud)"}]
    text = live_mind.story(chat)
    assert "2048" not in text and text.count("User:") == 1 and text.endswith("ALICE: Açtım.")


def test_a_sentence_said_over_two_steps_is_told_as_one():
    step = {"id": "a", "function": {"name": "hands", "arguments": "{}"}}
    text = live_mind.story([*CHAT[:2], {"role": "assistant", "content": "Aşağı ve sağa", "tool_calls": [step]},
                            {"role": "tool", "tool_call_id": "a", "content": "RESULT: done"}, {"role": "assistant", "content": "yaparak devam ediyorum."}])
    assert "ALICE: Aşağı ve sağa yaparak devam ediyorum." in text


def test_an_answer_that_was_cut_is_told_from_a_whole_one():
    from alice.voice.endings import open_end

    assert open_end("Aşağı ve sağ") and not open_end("Oldu.") and not open_end("Hazır mısın? ") and not open_end("")
