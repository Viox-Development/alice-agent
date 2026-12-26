"""The ALICE Live bar and "Hey Alice" as one ALICE (#1643): one chat, one at a time, silent in the bar and spoken by name. The
service is scripted; nothing connects, clicks or records."""

from __future__ import annotations

import os
import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice import session as sess
from alice.app import live as app_live
from alice.app.server import AppState
from alice.modes import step_confirm
from alice.tools.base import ToolResult
from alice.voice import floor, one_alice, one_model
from alice.voice.audio import Audio
from alice.voice.one_model import OneModelSession, OneModelSwitch
from tests.conftest import FakeProvider, make_config
from tests.test_one_model import Out, Service, agent, asks, calls, heard, here, idle, picture, reflexes, says, until  # noqa: F401
from tests.test_voice_assistant_paths import make

FIRST = '"Mavi" videosuna tıkla'


class Today:
    available, hushed, last_active, declined = True, False, 0.0, False

    def __init__(self):
        self._history, self.knew = [], None

    def converse(self, text, frames, stop, **kw):
        self.knew = list(self._history)
        time.sleep(0.01)
        self._history = [*self._history, (time.time(), "hava nasıl", "Güneşli.")]


@pytest.fixture
def both(workdir, monkeypatch):
    """The app and the voice assistant of one core: (state, voice, connect)."""
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    cfg.data.setdefault("live", {})["one_alice"] = True
    cfg.data["voice"] = {**cfg.data.get("voice", {}), "live_fillers": False}
    provider = FakeProvider("a", [])
    st = AppState(cfg, workdir, "yolo", provider_factory=lambda pc: provider)
    st.cfg.agent["quick_replies"] = False
    monkeypatch.setattr(one_model, "setting", lambda c, key: bool(c.data["live"].get(key)))
    monkeypatch.setattr("alice.voice.live.screen_frame", picture)
    va, _agent, sp = make()
    mind = agent()
    one = OneModelSession(cfg, mind, connect=lambda *a, **k: None, out_factory=Out)
    one.grab, one.idle = picture, 0.3
    va.live = OneModelSwitch(cfg, Today(), one)
    one_alice.attach(cfg, va, st)

    def connect(on):
        ws = Service(on)
        one._connect = lambda *a, **k: ws
        one.line.drop()
        return ws

    yield NS(st=st, va=va, one=one, mind=mind, connect=connect, provider=provider, sp=sp, cfg=cfg)
    one.line.drop()


def speak(b, text="Hey Alice, mavi videoya tıkla"):
    b.va.live.converse(text, queue.Queue(), threading.Event())


def rows(b):
    done = threading.Event()
    b.st.live_chat().run(done.set)  # what was handed to its thread is written
    assert done.wait(5)
    return [(m["role"], m.get("content") or m["tool_calls"][0]["function"]["name"]) for m in b.st.live_chat().agent.messages[1:]]


def click(m, w):
    if asks(m):
        w.say(calls("reflex", goal=FIRST, target="desktop"))
    elif "toolResponse" in m:
        w.say(says("Videoyu açtım."))


# ------------------------------------------------------------------------------------------------- "Hey Alice" in the bar's chat
def test_hey_alice_works_with_the_bars_hands_and_says_what_came_of_it(both, monkeypatch):
    ws = both.connect(click)
    chat = both.st.live_chat()
    where = []
    ran = reflexes(chat, monkeypatch, lambda kw: (where.append(threading.current_thread().name), ToolResult("clicked"))[1])
    events = both.st.bus.subscribe()
    ui, mind = chat.agent.ui, both.one.agent
    speak(both)
    assert ran == [FIRST] and not both.mind.ran and where[0].startswith("alice-chat-")  # the chat's own thread
    assert rows(both) == [("user", "mavi videoya tıkla"), ("assistant", "reflex"), ("tool", "clicked"), ("assistant", "Videoyu açtım.")]
    # One plain click is told too: the result goes first, and the picture behind it is what the model answers
    at = next(i for i, m in enumerate(ws.sent) if "toolResponse" in m)
    assert next(m for m in ws.sent[at:] if "clientContent" in m)["clientContent"]["turnComplete"] is True
    assert "Called by name" in ws.sent[0]["setup"]["systemInstruction"]["parts"][0]["text"]
    assert chat.agent.ui is ui and both.one.agent is mind and both.one.chat is None and not both.st.hey_alice._session
    seen = []
    while not events.empty():
        seen.append(events.get())
    kinds = [e["type"] for e in seen if e.get("sid") == sess.LIVE_SID and e["type"] in ("user", "tool_start", "tool_end", "live_said")]
    assert kinds == ["user", "tool_start", "tool_end", "live_said"]
    saved = sess.load(sess.LIVE_SID)[1]
    assert [m["role"] for m in saved] == ["user", "assistant", "tool", "assistant"]


def test_what_is_no_use_by_ear_goes_on_the_page(both, monkeypatch):
    prompts = []

    def works(self, prompt, *a, **k):
        prompts.append(prompt)
        return "Üç joystick buldum, en ucuzu ekranda.\nON SCREEN:\n* [T.16000M](https://a.example)"

    def on(m, w):
        if asks(m):
            w.say(calls("think", question="hangi joystick"))
        elif "toolResponse" in m:
            w.say(says("Üç tane buldum, hepsi ekranda."))

    monkeypatch.setattr("alice.agent.Agent.run_turn", works)
    ws = both.connect(on)
    speak(both, "Hey Alice, hangi joystick")
    told = str(ws.of("toolResponse"))
    assert "en ucuzu ekranda" in told and "a.example" not in told and "ON SCREEN:" in prompts[0]
    assert rows(both)[-1] == ("assistant", "Üç tane buldum, hepsi ekranda.\n\n* [T.16000M](https://a.example)")


def test_an_answer_after_the_conversation_still_reaches_the_page(both):
    assert both.one._shows("Buldum.\nON SCREEN:\n* a") == "Buldum."
    assert rows(both)[-1] == ("assistant", "* a")


def test_the_mark_is_one_only_on_a_line_of_its_own():
    from alice.voice.live import split_screen

    assert split_screen("It says ON SCREEN: hello") == ("It says ON SCREEN: hello", "")
    assert split_screen("ON SCREEN:\nlist")[1] == "list" and "screen" in split_screen("ON SCREEN:\nlist")[0]
    assert split_screen("Kısa.") == ("Kısa.", "")


def test_each_knows_what_the_other_did(both, monkeypatch):
    chat = both.st.live_chat()
    chat.agent.messages += [{"role": "user", "content": "Spotify'ı aç"}, {"role": "assistant", "content": "Spotify açık."}]
    ws = both.connect(click)
    reflexes(chat, monkeypatch)
    speak(both)
    assert "User: Spotify'ı aç\nALICE: Spotify açık." in ws.sent[0]["setup"]["systemInstruction"]["parts"][0]["text"]
    rows(both)
    from alice.voice.one_model_bar import BarSession

    assert BarSession(both.cfg, chat.agent)._recent().endswith("ALICE: Videoyu açtım.")


def test_after_a_restart_the_saved_conversation_is_known_from_the_first_word(both):
    both.st.live_chat().agent.messages += [{"role": "user", "content": "Spotify'ı aç"}, {"role": "assistant", "content": "Açık."}]
    both.st.live_chat().save()
    both.st.live = None
    assert "Spotify'ı aç" in both.one.history_text()


def test_the_kept_connection_is_told_only_what_was_said_in_the_bar(both, monkeypatch):
    ws = both.connect(click)
    chat = both.st.live_chat()
    reflexes(chat, monkeypatch)
    speak(both)
    rows(both)
    assert both.one.line.waiting
    notes = lambda: [t["turns"][0]["parts"][0].get("text", "") for t in ws.of("clientContent") if "A note" in str(t)]  # noqa: E731
    speak(both)
    assert not notes()
    rows(both)
    chat.agent.messages.append({"role": "user", "content": "sesi kapat"})
    speak(both)
    assert len(notes()) == 1 and "sesi kapat" in notes()[0] and len(ws.of("setup")) == 1


def test_off_they_are_two_again_from_the_next_request(both, monkeypatch):
    both.cfg.data["live"].update(one_alice=False, one_model=True)
    ws = both.connect(click)
    speak(both)
    assert [r[0] for r in both.mind.ran] == ["reflex"] and both.st.live is None
    assert "Called by name" not in ws.sent[0]["setup"]["systemInstruction"]["parts"][0]["text"]
    both.cfg.data["live"]["one_model"] = False
    assert both.va.live._pick() is both.va.live.today
    both.cfg.data["live"]["one_alice"] = True  # this alone is enough
    assert both.va.live._pick() is both.one


def test_the_setting_in_config_toml(monkeypatch, tmp_path):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    cfg = NS(data={"live": {}})
    path = tmp_path / "config.toml"
    for text, both_on, model in (("[live]\none_alice = true\n", True, True), ("[live]\none_model = true\n", False, True), ("", False, False)):
        path.write_text(text, encoding="utf-8")
        assert one_alice.on(cfg) is both_on and one_model.enabled(cfg) is model
    for text, both_on in (("[live]\none_alice = true\n", True), ("[live]\none_model = true\n", False)):  # as long, in the same tick
        path.write_text(text, encoding="utf-8")
        os.utime(path, (now := time.time(), now))
        monkeypatch.setitem(one_model._disk, "stamp", (path.stat().st_mtime_ns, path.stat().st_size))
        assert one_alice.on(cfg) is both_on
    monkeypatch.delenv("GEMINI_API_KEY")
    path.write_text("[live]\none_alice = true\n", encoding="utf-8")
    assert not one_alice.on(cfg)


# ------------------------------------------------------------------------------------------------- one at a time
def test_a_request_to_the_bar_ends_the_voice_conversation_first(both, monkeypatch):
    began, stopped = threading.Event(), []
    chat = both.st.live_chat()

    def slow(kw):
        began.set()
        until(chat.agent.cancel.is_set)
        stopped.append(1)
        return ToolResult("stopped", is_error=True)

    reflexes(chat, monkeypatch, slow)
    both.connect(click)
    both.provider.script.append("Kapattım.")
    t = threading.Thread(target=speak, args=(both,))
    t.start()
    assert began.wait(5)
    assert both.st.send("pencereyi kapat", sid=sess.LIVE_SID)[0]
    idle(chat)
    t.join(5)
    assert not t.is_alive() and stopped and not both.one.hushed  # not a "dur": "Hey Alice" goes on listening
    said = rows(both)
    asked = [r[1] for r in said if r[0] == "user"]
    assert len(asked) == 2 and asked[0] == "mavi videoya tıkla" and asked[1].startswith("pencereyi kapat")
    assert said[-1] == ("assistant", "Kapattım.")


def test_while_the_bar_listens_the_voice_waits(both, monkeypatch):
    waits = []
    monkeypatch.setattr(both.one, "wait_for_user", waits.append)
    app_live.listening(both.st, True)
    assert not waits
    both.st.hey_alice._session = both.one
    app_live.listening(both.st, True)
    assert waits == [4.0] and floor.holder() == floor.BAR


def test_hey_alice_during_the_bars_job_joins_it_and_the_end_is_told_aloud(both, monkeypatch):
    chat, go = both.st.live_chat(), threading.Event()
    told = []
    both.st.hey_alice._say = told.append

    def answer(_model, messages, tools, **_kw):
        go.wait(5)
        return "İkinci videoyu açtım. Ses açık. Başka bir şey var mı?"

    both.provider.script = answer

    def on(m, w):
        if asks(m):
            w.say(calls("hand_over", request="bir video bul"))
        elif "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("Hey Alice, ikincisini aç"), calls("reflex", goal="ikinci", target="desktop"))

    services = []
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda s: (services.append(Service(on)), setattr(s, "model", "m"), services[-1])[2])
    assert both.st.send("bir video bul", sid=sess.LIVE_SID)[0]
    until(lambda: chat.busy and chat.agent.pilot is None and services)  # the chat model has it
    both.va.stt = NS(transcribe=lambda audio: pytest.fail("speech-to-text was asked"))
    both.va._live_q = queue.Queue()
    both.va._handle_job(Audio(b"\1\0" * 16000, 16000))
    assert both.va._live_q is None and not both.mind.ran
    go.set()
    until(lambda: told)
    assert told == ["İkinci videoyu açtım. Ses açık."]
    assert any("ikincisini aç" in str(m.get("content")) for m in chat.agent.messages)
    told.clear()
    chat.last_final, chat.outcome = "", "error"
    both.st.hey_alice._tell_the_end(chat)
    assert "wrong" in told[0]  # never "done" for a job that failed


def test_dur_ends_the_voices_step_and_its_voice(both, monkeypatch):
    began = threading.Event()
    chat = both.st.live_chat()

    def slow(kw):
        began.set()
        until(chat.agent.cancel.is_set)
        return ToolResult("stopped", is_error=True)

    reflexes(chat, monkeypatch, slow)
    both.connect(click)
    t = threading.Thread(target=speak, args=(both,))
    t.start()
    assert began.wait(5)
    both.va._live_q = queue.Queue()
    both.va._stopped_elsewhere()  # said to the bar
    t.join(5)
    assert not t.is_alive() and both.one.hushed


# ------------------------------------------------------------------------------------------------- questions, faults
def test_ask_before_each_step_is_asked_aloud():
    inner = NS(tool_start=lambda *a: None, tool_end=lambda *a: None)
    ui = one_alice.SharedUI(inner)
    ctx = NS(state={"confirm_each": True, "agent": NS(ui=ui)}, config=None)
    gate = lambda: step_confirm.gate(ctx, "reflex", "click", target="Gönder")  # noqa: E731
    assert "Ask the user aloud" in gate()
    ui.heard("evet yap")
    assert gate() is None
    assert "Ask the user aloud" in gate()  # the next step is a question of its own
    ui.heard("hayır")
    assert gate() is not None
    assert ui.ask_confirm("send the mail", 10, {}) == "unavailable"  # can't be undone: not on a word


def test_a_step_that_hangs_leaves_the_chat_usable(both, monkeypatch):
    chat, free = both.st.live_chat(), threading.Event()
    shared = both.st.hey_alice
    gave_up = []
    monkeypatch.setattr(both.st, "_abandon", lambda c: (gave_up.append(c), free.set()))
    assert shared.run(chat, lambda: (free.wait(5), ToolResult("late"))[1], 0.1, grace=0.1) is None
    assert gave_up == [chat]


def test_when_todays_session_has_to_answer_it_knows_the_chat_and_writes_to_it(both, monkeypatch):
    chat = both.st.live_chat()
    chat.agent.messages += [{"role": "user", "content": "Spotify'ı aç"}, {"role": "assistant", "content": "Açtım."}]
    monkeypatch.setattr(OneModelSwitch, "uses_one", lambda self: False)
    speak(both, "hava nasıl")
    assert both.va.live.today.knew[-1][1:] == ("Spotify'ı aç", "Açtım.")
    assert rows(both)[-2:] == [("user", "hava nasıl"), ("assistant", "Güneşli.")]


def test_without_the_app_in_the_same_process_nothing_is_joined(both):
    assert one_alice.attach(both.cfg, NS(live=Today()), both.st) is None
    assert one_alice.attach(both.cfg, both.va, None) is None


def test_a_written_answer_is_said_in_two_sentences():
    assert one_alice.in_short("Bitti. İki dosya var.\n\n* a\n* b\n```\nx = 1\n```\nBaşka?") == "Bitti. İki dosya var."
    assert one_alice.in_short("") == ""
