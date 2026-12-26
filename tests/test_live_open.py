"""The bar's open microphone with ChatGPT's live voice (alice/voice/live_open.py): one press, one request after the other."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS

import pytest

from alice.app import live_voice
from alice.voice.live_open import OpenCommands, OpenEar

VOICE, QUIET = b"\1\0" * 1024, bytes(2048)


class Server:
    """A realtime server: any sound that isn't zeros is speech, and `says` has its words, sentence by sentence. `answers`: what
    it makes of each `response.create`."""

    def __init__(self, says, answers=()):
        self.says, self.answers, self.sent = list(says), list(answers), []
        self.events, self.talking, self.n, self.closed = [{"type": "session.created"}], False, 0, False

    def send(self, raw):
        import base64

        m = json.loads(raw)
        self.sent.append(m)
        if m["type"] == "input_audio_buffer.append":
            loud = any(base64.b64decode(m["audio"]))
            if loud and not self.talking:
                self.n += 1
                self.events.append({"type": "input_audio_buffer.speech_started", "item_id": f"u{self.n}"})
            elif self.talking and not loud:
                self.events += [{"type": "input_audio_buffer.speech_stopped"},
                                {"type": "input_audio_buffer.committed", "item_id": f"u{self.n}"},
                                {"type": "conversation.item.input_audio_transcription.completed", "item_id": f"u{self.n}",
                                 "transcript": self.says.pop(0)}]
            self.talking = loud
        elif m["type"] == "response.create":
            rid = f"r{len(self.kinds('response.create'))}"
            self.events.append({"type": "response.created", "response": {"id": rid}})
            made = self.answers.pop(0) if self.answers else None
            if made:
                self.events += [{"type": "response.function_call_arguments.done", "response_id": rid, "name": made[0],
                                 "arguments": json.dumps(made[1])},
                                {"type": "response.output_item.done", "response_id": rid, "item": {"id": "c" + rid}},
                                {"type": "response.done", "response": {"id": rid, "status": "completed"}}]

    def recv(self, timeout=None):
        if self.closed:
            raise OSError("closed")
        if self.events:
            return json.dumps(self.events.pop(0))
        time.sleep(0.002)
        raise TimeoutError

    def close(self):
        self.closed = True

    def kinds(self, kind):
        return [m for m in self.sent if m["type"] == kind]


def opened(server, pause=0.3, busy=lambda: False, connect=True):
    agent = NS(tools={"reflex": NS(spec=lambda: {"function": {"name": "reflex", "description": "d"}})},
               messages=[{"role": "system", "content": "s"}], ctx=NS(state={}), ui=NS())
    s = OpenCommands(NS(data={"voice": {}, "providers": {}}), agent, connect=lambda *a: server, pause=pause, busy=busy)
    s._proxy = {"base": "http://127.0.0.1:1", "key": "k"}
    s.steps, s.ear, s.told = [], NS(answered=lambda kept=False: s.told.append(kept)), []
    s.on_step = s.steps.append
    if connect:
        s.connect()
    return s


def say(s, pieces=3):
    for _ in range(pieces):
        s.hear(VOICE, True)
    s.hear(QUIET, False)


def until(what, timeout=5.0):
    end = time.monotonic() + timeout
    while not what():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.005)


def test_one_press_takes_one_request_after_the_other():
    server = Server(["Bana Ankara'nın tarihini anlat", "Şimdi de İzmir'i anlat bana"],
                    [("hand_over", {"request": "a"}), ("hand_over", {"request": "b"})])
    s = opened(server)
    say(s)
    until(lambda: len(s.steps) == 1)
    say(s)
    until(lambda: len(s.steps) == 2)
    assert [d.words for d in s.steps] == ["Bana Ankara'nın tarihini anlat", "Şimdi de İzmir'i anlat bana"]
    assert s.usable and not server.closed  # the same connection, and it goes on listening
    until(lambda: {m["item_id"] for m in server.kinds("conversation.item.delete")} == {"u1", "cr1", "u2", "cr2"})
    s.close()


def test_what_is_not_said_to_alice_does_nothing_and_what_is_attached_waits():
    server = Server(["Kanka dün ne yaptın sen", "Bunu bana özetler misin"], [("not_for_me", {}), ("hand_over", {"request": "x"})])
    s = opened(server)
    s.show({"kind": "window", "text": "metin"})
    say(s)
    until(lambda: s.told == [True])
    assert s.steps == [] and s.usable
    say(s)
    until(lambda: s.steps)
    assert s.steps[0].along == {"kind": "window", "text": "metin"} and s.along is None
    s.close()


def test_a_pause_to_think_makes_one_request_of_both_halves():
    server = Server(["Bana Ankara'nın", "tarihini anlat"], [("hand_over", {"request": "x"})])
    s = opened(server, pause=0.4)
    say(s)
    time.sleep(0.15)
    say(s)
    until(lambda: s.steps)
    assert s.steps[0].words == "Bana Ankara'nın tarihini anlat" and len(server.kinds("response.create")) == 1
    s.close()


def test_whoever_goes_on_after_the_pause_takes_the_first_answer_back():
    server = Server(["Bana Ankara'yı anlat", "ama kısa olsun"], [None, ("hand_over", {"request": "x"})])
    s = opened(server, pause=0.3)
    say(s)
    until(lambda: s._answer)
    say(s)
    until(lambda: s.steps)
    assert s.steps[0].words == "Bana Ankara'yı anlat ama kısa olsun" and server.kinds("response.cancel")
    s.close()


@pytest.mark.parametrize("words", ["", "Altyazı M.K."])
def test_a_noise_is_no_request(words):
    server = Server([words])
    s = opened(server)
    say(s)
    until(lambda: s.told)
    assert not s.steps and not server.kinds("response.create")
    s.close()


def test_a_click_said_later_on_is_only_taken_at_once_when_it_names_alice():
    """The first words after the press are for ALICE. Later a video may say "click there": the model decides who is meant."""
    server = Server(["Kaydet'e tıkla", "Abone ol'a tıkla", "Alice, Kaydet'e tıkla"], [("not_for_me", {})])
    s = opened(server)
    say(s)
    until(lambda: len(s.steps) == 1)
    assert not server.kinds("response.create")
    say(s)
    until(lambda: s.told)
    assert len(s.steps) == 1
    say(s)
    until(lambda: len(s.steps) == 2)
    assert len(server.kinds("response.create")) == 1 and s.steps[1].call["function"]["name"] == "reflex"
    s.close()


def test_a_job_that_runs_waits_while_somebody_speaks_and_goes_on_when_it_was_not_for_her():
    server = Server(["Kanka dün ne yaptın sen"], [("not_for_me", {})])
    s = opened(server, busy=lambda: True)
    held = []
    s.on_speech, s.on_nothing = lambda: held.append("wait"), lambda: held.append("go on")
    say(s)
    until(lambda: "go on" in held)
    assert held[0] == "wait" and s.in_turn
    s.close()


def test_a_dropped_connection_is_known_and_keeps_the_sentence_for_the_next_one():
    server = Server(["x"])
    s = opened(server)
    s.hear(VOICE, True)
    server.closed = True
    until(lambda: s.lost)
    assert not s.usable and VOICE in s.sound


def test_after_a_long_silence_the_open_microphone_still_hears():
    """After 15 s without a word `Ear` lets a session sleep, and wakes it with the next one."""
    server = Server(["Bana Ankara'yı anlat"], [("hand_over", {"request": "x"})])
    s = opened(server, connect=False)
    ear = OpenEar(lambda: s, lambda why: None, NS(feed=lambda f: [[any(f)]], quiet=0.0))
    s.on_step = lambda step: (ear.answered(), s.steps.append(step))
    until(lambda: ear.session is s)
    s.asleep = True
    for _i in range(4):
        ear.feed(VOICE)
    for _i in range(3):
        ear.feed(QUIET)
    until(lambda: s.steps)
    assert not s.asleep and not ear.closed.is_set()
    ear.close()


# ------------------------------------------------------------------------------------------------- the bar
class Session:
    model, cfg, usable, in_turn = "gpt", None, True, False
    asleep = killed = leaving = mending = False
    lost, sound, line = "", b"", None

    def __init__(self, fails=""):
        self.fails, self.got = fails, b""

    def connect(self):
        if self.fails:
            from alice.voice.live import LiveError
            raise LiveError(self.fails)

    def hear(self, pcm, speech):
        self.got += pcm

    def nothing(self, *_a):
        return None

    show = look = no_more = close = nothing


def bar(monkeypatch, session, **conf):
    told = []
    chat = NS(agent=NS(tools={}), busy=False, ui=NS(publish=told.append))
    cfg = NS(data={"live": conf})
    v = live_voice.LiveVoice(NS(cfg=cfg, live_chat=lambda: chat, bus=NS(publish=told.append)), factory=lambda cfg, agent: None)
    session.cfg = cfg
    monkeypatch.setattr(v, "_open_session", lambda: session)
    monkeypatch.setattr(v, "one_model", lambda: conf.get("one_model", False))
    monkeypatch.setattr("alice.voice.one_model_bar.voice_gate", lambda *a: NS(feed=lambda f: [[any(f)]], quiet=0.0))
    return v, told


def test_a_press_opens_the_microphone_until_the_next_one(monkeypatch):
    s = Session()
    v, _ = bar(monkeypatch, s)
    got = v.start(open_mic=True, one=True, mic="Headset", rate=16000)
    assert got["open"] and isinstance(v.ear, OpenEar)
    for _i in range(8):
        assert v.mic(got["id"], QUIET)["ok"]
    until(lambda: s.got)
    assert v.end(got["id"])["done"] and v.ear is None


def test_without_the_open_way_the_page_records_as_before(monkeypatch):
    for conf in ({"auto_stop": 0}, {"direct_voice": False}):
        v, _ = bar(monkeypatch, Session(), **conf)
        got = v.start(open_mic=True, one=True, mic="Headset", rate=16000)
        assert not v.opens() and got["record"] and not got["live"]


def test_when_it_fails_the_bar_says_so_and_the_next_press_is_a_recording(monkeypatch):
    v, told = bar(monkeypatch, Session("realtime quota exceeded"))
    v.start(open_mic=True, one=True, mic="Headset", rate=16000)
    until(lambda: any(e.get("ear") is False for e in told))
    last = next(e for e in told if e.get("ear") is False)
    assert "ChatGPT" in last["closed"] and not last["why"] and not v.opens()
    assert v._rest_until - time.monotonic() > 3000


def test_what_was_attached_goes_to_the_chat_with_the_words():
    along = live_voice._along(NS(along={"kind": "selection", "title": "Not", "text": "abc", "image": "data:x"}))
    assert along["images"] == ["data:x"] and along["files"][0]["name"] == "Selected text - Not.txt"
    assert live_voice._along(NS(along=None)) == {}
