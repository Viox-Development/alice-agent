"""Spoken corrections in English as well as Turkish: "I wasn't talking to you", "you misheard me".

The patterns were Turkish only, so with an English speech language a false wake was never labelled in the corpus
and a correction never reached the test set.
"""

from __future__ import annotations

import time

import pytest

from alice.voice import assistant as A
from alice.voice import corpus
from alice.voice.assistant import VoiceAssistant
from alice.voice.lang import correction, misheard, not_for_me
from alice.voice.live_chatgpt import RealtimeSession

NOT_FOR_ME = ["I wasn't talking to you", "I was not talking to you.", "I wasnt talking to you",
              "I’m not talking to you", "I'm not speaking to you", "I didn't call you", "I did not mean you",
              "That wasn't for you.", "Sorry, it was not for you"]
MISHEARD = ["You misunderstood.", "you misheard me", "You heard me wrong", "You got it wrong",
            "You didn't understand", "I didn't say that", "I did not say this", "That's not what I said",
            "that is not what I meant"]
OTHER_CORRECTIONS = ["No, on YouTube", "No. The other one", "That's nonsense", "That makes no sense",
                     "You didn't do it", "It didn't work", "That's not what I asked"]
ORDINARY = ["play some music", "what time is it", "no problem", "Nobody called", "I know you heard it",
            "I was talking to Ahmet", "not you again", "That was for you, Alice", "I said turn it off",
            "Tell me about understanding", "Hayatım güzel", "şarkı aç"]


@pytest.mark.parametrize("text", NOT_FOR_ME)
def test_not_talking_to_you(text):
    assert correction(text) and not_for_me(text) and not misheard(text)
    assert corpus.correction_label(text) == "uyanmamaliydi"


@pytest.mark.parametrize("text", MISHEARD)
def test_misheard(text):
    assert correction(text) and misheard(text) and not not_for_me(text)
    assert corpus.correction_label(text) == "yanlis_dokum"


@pytest.mark.parametrize("text", OTHER_CORRECTIONS)
def test_task_corrections_say_nothing_about_the_wake(text):
    assert correction(text)
    assert corpus.correction_label(text) is None  # like "Hayır, YouTube'da": the wake itself was right


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_sentences_are_not_corrections(text):
    assert not correction(text) and not not_for_me(text) and not misheard(text)
    assert corpus.correction_label(text) is None


@pytest.mark.parametrize("text,label", [
    ("Sana demedim.", "uyanmamaliydi"), ("Yanlış anladın beni.", "yanlis_dokum"),
    ("Hayır, şarkı aç demedim", None), ("saçmaladın yine", None),
])
def test_turkish_corrections_are_unchanged(text, label):
    assert correction(text)
    assert corpus.correction_label(text) == label


def test_empty_and_missing_text():
    for t in ("", None):
        assert not correction(t) and not not_for_me(t) and not misheard(t)


class _Speaker:
    speaking = False

    def say(self, text, emotion=None, **kw):
        return True

    def stop(self):
        pass

    def wait(self, timeout=None):
        return True


class _Agent:
    ui = None

    def __init__(self):
        self.turns = []

    def run_turn(self, text):
        self.turns.append(text)
        return ""

    def stop(self):
        pass


def test_spoken_english_correction_reaches_the_corpus(monkeypatch):
    monkeypatch.setattr(A, "voice_log", lambda line: None)
    agent = _Agent()
    va = VoiceAssistant(agent, _Speaker(), stt=None)
    got = []
    va.on_correct = got.append
    va.handle_text("Alice, play some music", direct=False)  # a wake first
    end = time.monotonic() + 3
    while not agent.turns and time.monotonic() < end:
        time.sleep(0.01)
    va.handle_text("Alice, I wasn't talking to you", direct=False)
    va.handle_text("Alice, what time is it", direct=False)
    assert got == ["I wasn't talking to you"]


def test_english_not_for_me_hushes_the_chatgpt_live_session():
    assert RealtimeSession._is_hush("I wasn't talking to you.")
    assert not RealtimeSession._is_hush("what time is it")
