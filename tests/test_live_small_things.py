"""What was left of the hunt in Live (#1686): who wakes ALICE, answers that were muted, a microphone plugged in later, and
settings that did nothing."""

from __future__ import annotations

import sys
import time
import types

import pytest

from alice.app import live_voice
from alice.app.quick import QuickBar
from alice.app.server import AppState
from alice.voice import audio
from alice.voice.assistant import VoiceAssistant
from alice.voice.listen import strip_wake
from alice.voice.live import looks_internal
from tests.conftest import FakeProvider, make_config


# ------------------------------------------------------------------------------------------------- who wakes her
@pytest.mark.parametrize("said", ["Elis geldi mi okuldan", "Aliş nerede", "Alış artık buna", "Elis dedi ki gelmeyecek",
                                  "Elise nereye gidiyor", "dün Elis geldi mi bilmiyorum"])
def test_somebody_with_a_name_like_hers_does_not_wake_her(said):
    assert strip_wake(said) is None


@pytest.mark.parametrize("said, rest", [
    ("Heey Alice", ""), ("Heyyy Alice saat kaç", "saat kaç"), ("Hey Eliz", ""), ("Haydi Alice müziği aç", "müziği aç"),
    # her own name, or a spelling of it with an order after it, still does
    ("Alice nerede kaldık", "nerede kaldık"), ("Elis, saat kaç?", "saat kaç?"), ("Aliş Spotify'ı aç", "Spotify'ı aç"),
    ("Hey Elis geldi mi mail", "geldi mi mail")])
def test_a_drawn_out_or_misspelled_call_does(said, rest):
    assert strip_wake(said) == rest


def test_a_real_ali_is_still_left_alone():
    assert strip_wake("Haydi Ali gel") is None and strip_wake("Hadi Aliye") is None


# ------------------------------------------------------------------------------------------------- the connection ahead
def _assistant() -> VoiceAssistant:
    return VoiceAssistant(types.SimpleNamespace(messages=[{}], ui=None), types.SimpleNamespace(), None)


def test_a_room_that_talks_opens_no_connection_for_every_sentence():
    a = _assistant()
    now = time.monotonic()
    a._not_called.extend([now - 5, now - 3])
    assert not a._room_talks()  # two sentences: she may be called next, and the connection is ready
    a._not_called.append(now)
    assert a._room_talks()
    a._not_called.clear()  # she was called
    assert not a._room_talks()
    a._not_called.extend([now - 500, now - 400, now])  # one now and then isn't a conversation
    assert not a._room_talks()


def test_sentences_said_to_others_stop_opening_connections():
    opened = []
    a = _assistant()
    a._live_ready = lambda: True
    a.wake_phrase = True
    a.live = types.SimpleNamespace(prefetch=lambda owner=None: opened.append(owner), discard=lambda owner=None: None,
                                   prefers_audio=False)
    a.stt = types.SimpleNamespace(wake_gate=types.SimpleNamespace(last_conf=0.0, heard=lambda audio: "akşam yemeği hazır"))
    a._full_text = lambda audio: ("akşam yemeği hazır", 0.0)
    for _i in range(6):
        a._handle_audio(audio.Audio.silence(4.0, 16000), False, time.monotonic(), False)
    assert len(opened) == 3


# ------------------------------------------------------------------------------------------------- muted answers
@pytest.mark.parametrize("said", ["HTML: web sayfalarının dili.", "NASA: Amerikan uzay ajansı, 1958'de kuruldu.",
                                  "I made the window bigger.", "There is a syntax error on line three.",
                                  "I need to know which file you mean."])
def test_an_ordinary_answer_is_heard(said):
    assert not looks_internal(said)


@pytest.mark.parametrize("said", ["TIRED: I made a syntax error in the function call", "THOUGHT: the user wants music",
                                  "I will call the browser tool now"])
def test_a_note_to_itself_is_not(said):
    assert looks_internal(said)


# ------------------------------------------------------------------------------------------------- a microphone plugged in later
class PortAudio(types.SimpleNamespace):
    """Lists the devices when it starts, as the real one does."""

    def __init__(self):
        super().__init__(plugged=False, known=False, starts=0, default=types.SimpleNamespace(device=(None, None)))

    def _terminate(self):
        self.known = None

    def _initialize(self):
        self.starts += 1
        self.known = self.plugged

    def query_devices(self, *a, **k):
        return {"name": "Headset", "index": 0}

    def RawInputStream(self, **k):  # noqa: N802 - the name of the library
        if not self.known:
            raise OSError("Error querying device -1")
        return types.SimpleNamespace(start=lambda: None, stop=lambda: None, close=lambda: None)


@pytest.fixture
def pa(monkeypatch):
    fake = PortAudio()
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr(audio.sys, "platform", "linux")
    return fake


def test_a_microphone_plugged_in_after_the_start_is_found(pa):
    a = _assistant()
    tries = []

    def wait(s):
        tries.append(s)
        pa.plugged = True

    a.stop_event = types.SimpleNamespace(is_set=lambda: len(tries) > 3, wait=wait)
    a.mic_factory = audio.Microphone
    cm, mic = a._open_mic(retry=0)
    assert mic.name == "Headset"
    cm.__exit__(None, None, None)
    assert audio.refresh_devices()  # nothing of it is left open


def test_what_plays_is_not_cut_off_to_look_for_one(pa):
    with audio.in_use():
        assert not audio.refresh_devices() and pa.starts == 0
    assert audio.refresh_devices() and pa.starts == 1


def test_a_microphone_that_does_not_open_leaves_nothing_in_use(pa):
    with pytest.raises(OSError):
        audio.Microphone().__enter__()
    assert audio.refresh_devices()


# ------------------------------------------------------------------------------------------------- settings
def _state(tmp_path) -> AppState:
    return AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), tmp_path, "auto",
                    provider_factory=lambda pc: FakeProvider("a", ["ok"]))


def test_who_hears_the_user_can_be_chosen_and_the_bar_keeps_to_it(tmp_path):
    s = _state(tmp_path)
    assert live_voice.on(s.cfg)
    assert s.assistant_set("voice", "live_backend", "gemini") and not live_voice.on(s.cfg)
    assert s.voice_view()["speaker"] == ""
    assert s.assistant_set("voice", "live_backend", "chatgpt") and live_voice.on(s.cfg)
    assert not s.assistant_set("voice", "live_backend", "somebody")


def test_the_voice_page_says_when_chatgpt_speaks(tmp_path, monkeypatch):
    from alice.voice import live_chatgpt, one_model

    monkeypatch.setattr(live_chatgpt.RealtimeSession, "available", property(lambda self: True))
    s = _state(tmp_path)
    view = s.voice_view()
    assert view["speaker"] == "ChatGPT" and view["chatgpt_voice"] == "marin" and not view["one_model"]
    monkeypatch.setattr(one_model, "enabled", lambda cfg: True)
    view = s.voice_view()
    assert view["speaker"] == "" and view["one_model"]


@pytest.mark.parametrize("on", [True, False])
def test_lives_shortcut_works_without_the_quick_bar(on, monkeypatch):
    from alice import hotkeys

    seen = {}

    class Keys:
        def __init__(self, mapping):
            seen.update(mapping)

        def start(self):
            return True

    monkeypatch.setattr(hotkeys, "WinHotkeys", Keys)
    monkeypatch.setattr(hotkeys, "PynputHotkeys", Keys)
    qb = QuickBar.__new__(QuickBar)
    qb.cfg = types.SimpleNamespace(data={"quick": {"enabled": on}})
    qb.hotkeys = {"open": "<a>", "region": "<b>", "clipboard": "<c>", "live": "<l>"}
    assert qb.start_hotkeys()
    assert set(seen) == ({"<a>", "<b>", "<c>", "<l>"} if on else {"<l>"})
