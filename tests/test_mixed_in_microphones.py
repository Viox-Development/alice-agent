"""Where the computer's own sound is taken out of the microphone's (alice/voice/mixed_in.py): the bar's open microphone, a held
key, and the microphone of "Hey Alice"."""

from __future__ import annotations

import sys
import time
from types import ModuleType
from types import SimpleNamespace as NS

import pytest

from alice.voice import mixed_in, one_model_bar
from alice.voice.audio import Microphone


class Mixed:
    """Keeps every second piece until the next one, as when a copy is looked for."""

    made: list = []

    def __init__(self, name="", plain=True, tell=None, log=None, outputs=None):
        self.name, self.plain, self.tell, self.kept, self.closed = name, plain, tell, b"", False
        self.took = self.waited = 0.0
        self.n = 0
        Mixed.made.append(self)

    def clean(self, pcm, last=False):
        self.kept += pcm
        self.n += bool(pcm)
        if self.n % 2 and not last:
            return b""
        out, self.kept = self.kept, b""
        return out

    def better(self):
        return "Headset"

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def _made(monkeypatch):
    Mixed.made = []
    monkeypatch.setattr(mixed_in, "MixedIn", Mixed)
    monkeypatch.setattr(one_model_bar, "MixedIn", Mixed)


def until(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.01)
    assert what()


class Session:
    usable, in_turn, asleep, lost, leaving, killed, mending, model = True, False, False, "", False, False, False, "m"

    def __init__(self):
        self.got, self.sound = b"", b""

    def connect(self):
        pass

    def hear(self, piece, speech):
        self.got += piece

    def show(self, att):
        pass

    def no_more(self):
        pass

    def close(self):
        pass


def test_the_open_microphone_sends_every_sample_and_says_what_it_listens_with():
    s, told, log = Session(), [], []
    gate = NS(feed=lambda frame: [frame], quiet=0.0)
    ear = one_model_bar.Ear(lambda: s, lambda why: None, gate, log.append, tell=lambda state, **more: told.append((state, more)), name="Mix")
    until(lambda: ear.session is s)
    pieces = [bytes([i, 1]) * 1024 for i in range(1, 6)]
    for p in pieces[:3]:
        ear.feed(p)
    ear.feed(pieces[3], plain=True)  # the page opened it again, without the browser's cleaning
    ear.feed(pieces[4], plain=True)
    until(lambda: len(s.got) == 5 * 2048)
    assert s.got == b"".join(pieces)
    assert [(m.name, m.plain, m.closed) for m in Mixed.made] == [("Mix", False, True), ("Mix", True, False)]
    Mixed.made[1].tell("mixed")
    Mixed.made[1].tell("unsure")
    assert [t for t in told if t[0] in ("mixed", "unsure")] == [("mixed", {"better": ""}), ("unsure", {"better": "Headset"})]
    ear.feed(bytes([9, 1]) * 1024, plain=True)  # one more word, and it is pressed again at once
    ear.finish()
    until(lambda: bytes([9, 1]) * 1024 in s.got)
    ear.close()
    assert Mixed.made[1].closed and "own sound taken out of" in log[-1]


def test_a_held_keys_last_word_is_not_kept_back(monkeypatch):
    from alice.app.live_voice import LiveVoice, Talk

    events = []
    v = LiveVoice.__new__(LiveVoice)
    v.state = NS(bus=NS(publish=events.append))
    v._rate, v._log = 16000, lambda s: None
    talk = Talk(id="t", session=NS(DECIDE_WAIT=0.0), one=True, mic="Mix")
    v._ear, v._get, v._mine = lambda tid: None, lambda tid: talk, lambda: None
    for i in range(1, 4):
        assert v.mic("t", bytes([i, 1]) * 1024, True) == {"ok": True}
    Mixed.made[0].tell("unsure")
    assert events == [{"type": "live", "ear_id": "t", "mic": "unsure", "better": "Headset"}]
    monkeypatch.setattr(v, "_listens_no_more", lambda: (_ for _ in ()).throw(StopIteration), raising=False)
    with pytest.raises(StopIteration):  # the rest of it is not what this is about
        v.end("t")
    sound = b""
    while not talk.frames.empty():
        sound += talk.frames.get()
    assert sound == b"".join(bytes([i, 1]) * 1024 for i in range(1, 4)) and Mixed.made[0].closed


def test_hey_alices_microphone_gives_whole_frames(monkeypatch):
    sent = [bytes([i % 200 + 1, 1]) * 480 for i in range(12)]
    left = list(sent)
    sd = ModuleType("sounddevice")
    sd.RawInputStream = lambda **k: NS(start=lambda: None, stop=lambda: None, close=lambda: None, read=lambda n: (left.pop(0), False))
    sd.query_devices = lambda *a, **k: {"name": "Mix"}
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr(sys, "platform", "linux")
    told = []
    with Microphone(device=0, auto_gain=False) as mic:
        mic.tell = lambda what, better: told.append((what, better))
        assert [mic.read() for _ in range(12)] == sent
        Mixed.made[0].tell("unsure")
        Mixed.made[0].clean = lambda pcm, last=False: bytes(len(pcm))
        left.append(sent[0])
        assert any(mic.read())  # the computer alone was heard: not a microphone that is off
        left.append(bytes(960))
        assert not any(mic.read())
    assert Mixed.made[0].closed and Mixed.made[0].name == "Mix" and told == [("unsure", "Headset")]


def test_hey_alice_says_it_once_and_names_a_better_one(monkeypatch):
    from alice.voice import assistant

    said = []
    monkeypatch.setattr(assistant, "voice_log", lambda s: None)
    a = assistant.VoiceAssistant.__new__(assistant.VoiceAssistant)
    a._mixed_told, a._trouble = set(), said.append
    for what in ("mixed", "unsure", "unsure", "room"):
        a._mixed_input("Mix", what, "Headset")
    a._mixed_input("Stereo Mix", "unsure", "")
    assert len(said) == 2 and "Mix also carries" in said[0] and "Choose Headset" in said[0] and "your own microphone" in said[1]
