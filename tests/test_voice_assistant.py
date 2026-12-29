"""Voice assistant: wake corrections, one recorded utterance end to end, and the voice agent (#536).

STT, the wake gate, the voice print and the agent are all faked: no model, microphone, speaker or network.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.config import alice_home
from alice.voice import assistant as A
from alice.voice.assistant import VoiceAssistant, VoiceUI, build_voice_agent
from alice.voice.audio import Audio
from alice.voice.stt import STTError
from tests.conftest import make_config


class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.speaking = False

    def say(self, text, emotion=None, **kw):
        self.said.append(text)
        return True

    def stop(self):
        self.said.append("<stop>")

    def wait(self, timeout=None):
        return True


class FakeAgent:
    def __init__(self):
        self.ui = None
        self.turns = []

    def run_turn(self, text):
        self.turns.append(text.split("\n\n[now: ")[0])  # the clock is added to every sentence
        self.ui.stream_delta("Tamam.")
        self.ui.stream_end("Tamam.", "x")
        return "ok"

    def stop(self):
        pass


class FakeGate:
    """Local wake check: returns what it "heard" at the start of the audio."""

    def __init__(self, head):
        self.head = head
        self.calls = 0
        self.last_conf = -0.2

    def heard(self, audio):
        self.calls += 1
        return self.head


class FakeSTT:
    def __init__(self, text="", gate=None, error=None):
        self.text = text
        self.wake_gate = gate
        self.error = error
        self.calls = 0
        self.last = "yerel"

    def transcribe(self, audio):
        self.calls += 1
        if self.error:
            raise self.error
        return self.text


class FakeVoicePrint:
    active = True

    def __init__(self, score, threshold=0.45):
        self.score = score
        self.threshold = threshold
        self.checked = 0
        self.forgot = 0
        self.last_score = None
        self.last_note = ""
        self.last_embedding = None

    def usable(self):
        return True

    def check(self, pcm, rate):
        self.checked += 1
        self.last_score = self.score
        return self.score >= self.threshold

    def forget_last(self):
        self.forgot += 1
        return True


def wait_for(cond, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def speech(seconds=1.0, rate=16000) -> Audio:
    return Audio(b"\x01\x00" * int(seconds * rate), rate)


@pytest.fixture(autouse=True)
def quiet_voice_log(monkeypatch):
    lines = []
    monkeypatch.setattr(A, "voice_log", lines.append)  # keep the real voice.log untouched, and let tests read it
    return lines


def make_va(stt=None, **kw):
    agent, sp = FakeAgent(), FakeSpeaker()
    va = VoiceAssistant(agent, sp, stt=stt, **kw)
    seen = []
    va.on_decision = lambda audio, d, path: seen.append((audio, dict(d), path))
    return va, agent, sp, seen


# -- _corrected ----------------------------------------------------------------------------------------------------


def _woke_va(**kw):
    va, agent, sp, _seen = make_va(**kw)
    corrections = []
    va.on_correct = corrections.append
    va._last_wake_at = time.monotonic()  # ALICE just woke up
    return va, corrections


@pytest.mark.parametrize("text", ["sana demedim", "yanlış anladın, onu demedim", "I wasn't talking to you",
                                  "you misheard me"])
def test_correction_right_after_a_wake_reaches_the_corpus(text):
    va, corrections = _woke_va()
    va._corrected(text)
    assert corrections == [text]


def test_correction_with_no_recent_wake_is_ignored():
    va, corrections = _woke_va()
    va._last_wake_at = 0.0  # never woke
    va._corrected("sana demedim")
    va._last_wake_at = time.monotonic() - 121  # woke more than two minutes ago
    va._corrected("I wasn't talking to you")
    assert corrections == []


def test_correction_undoes_the_last_voice_print_update(quiet_voice_log):
    gate = FakeVoicePrint(0.9)
    va, corrections = _woke_va(speaker_gate=gate)
    va._corrected("sana demedim")
    assert gate.forgot == 1 and corrections == ["sana demedim"]
    assert any("voice sample was undone" in line for line in quiet_voice_log)


def test_correction_hook_error_does_not_break_listening(quiet_voice_log):
    va, _corrections = _woke_va()

    def broken(text):
        raise OSError("disk full")

    va.on_correct = broken
    va._corrected("yanlış anladın")  # no exception
    assert any("disk full" in line for line in quiet_voice_log)


def test_correction_without_a_hook_does_nothing():
    va, _corrections = _woke_va()
    va.on_correct = None
    va._corrected("sana demedim")


def test_live_session_corrections_go_through_the_same_check():
    live = SimpleNamespace(available=True, gated=None)
    va, _agent, _sp, _seen = make_va(live=live)
    assert live.on_correction == va._corrected


@pytest.mark.parametrize("text,expected", [
    ("sana demedim", ["sana demedim"]),  # Turkish correction said after the wake word
    ("yanlış anladın", ["yanlış anladın"]),
    ("saat kaç", []),  # an ordinary sentence is not a correction
])
def test_spoken_correction_after_a_wake_calls_the_hook(text, expected):
    va, agent, _sp, _seen = make_va()
    got = []
    va.on_correct = got.append
    va.handle_text("Alice, müzik aç", direct=False)  # a wake first
    assert wait_for(lambda: agent.turns == ["müzik aç"])
    va.handle_text(f"Alice, {text}", direct=False)
    assert wait_for(lambda: len(agent.turns) == 2)
    assert got == expected


# -- handle_audio --------------------------------------------------------------------------------------------------


def test_wake_word_hit_is_transcribed_and_answered():
    gate = FakeGate("Alice saat kaç")
    stt = FakeSTT("Alice, saat kaç?", gate)
    va, agent, sp, seen = make_va(stt)
    audio = speech(1.2)
    va.handle_audio(audio, direct=False)

    assert gate.calls == 1 and stt.calls == 1
    assert wait_for(lambda: agent.turns == ["saat kaç?"])
    assert wait_for(lambda: "Tamam." in sp.said)
    d = va.decision
    assert d["reason"] == "uyandi" and d["woke"] is True
    assert d["head"] == "Alice, saat kaç?" and d["path"] == "stt"
    assert d["direct"] is False and d["ptt"] is False and d["dur"] == 1.2
    assert "final" not in d
    (got_audio, got, path), = seen
    assert got_audio is audio and got["reason"] == "uyandi" and path is None
    assert va._last_wake_at > 0


def test_wake_word_miss_never_reaches_the_cloud_or_the_agent():
    gate = FakeGate("bugün hava güzel")
    stt = FakeSTT("Alice bugün hava güzel", gate)
    va, agent, _sp, seen = make_va(stt)
    audio = speech(1.0)
    va.handle_audio(audio, direct=False)

    time.sleep(0.1)
    assert stt.calls == 0 and agent.turns == []
    d = va.decision
    assert d["reason"] == "uyandirma_yok" and d["woke"] is False
    assert d["head"] == "bugün hava güzel" and d["path"] == "heard"
    assert va._unwoken[0] is audio  # kept for a moment: "Alice" ... "naber" said as two sentences
    assert seen[0][1]["reason"] == "uyandirma_yok"
    assert va._last_wake_at == 0.0


def test_push_to_talk_needs_no_wake_word():
    gate = FakeGate("hiçbir şey")
    stt = FakeSTT("ışıkları kapat", gate)
    va, agent, _sp, _seen = make_va(stt)
    va.handle_audio(speech(1.0), direct=True, ptt=True)

    assert gate.calls == 0 and stt.calls == 1  # the wake check is skipped
    assert wait_for(lambda: agent.turns == ["ışıkları kapat"])
    d = va.decision
    assert d["reason"] == "takip" and d["woke"] is True and d["ptt"] is True and d["direct"] is True


def test_push_to_talk_skips_the_voice_print():
    gate = FakeVoicePrint(0.05)  # would be rejected as another speaker
    stt = FakeSTT("müziği durdur")
    va, agent, _sp, _seen = make_va(stt, speaker_gate=gate)
    va.handle_audio(speech(1.5), direct=True, ptt=True)
    assert wait_for(lambda: agent.turns == ["müziği durdur"])
    assert gate.checked == 0


def test_push_to_talk_goes_straight_to_a_live_model_that_hears_audio():
    live = SimpleNamespace(available=True, gated=None, prefers_audio=True)
    stt = FakeSTT("kullanılmamalı")
    va, agent, _sp, _seen = make_va(stt, live=live)
    jobs = []
    va._jobs = SimpleNamespace(put=jobs.append)  # don't open a real live conversation
    audio = speech(1.0)
    va.handle_audio(audio, direct=True, ptt=True)
    assert stt.calls == 0 and jobs == [audio]
    assert va.decision["reason"] == "takip" and va.decision["path"] == "live_audio"
    assert va._live_q is not None


def test_wake_with_live_ready_sends_the_audio_to_live():
    gate = FakeGate("Alice naber")
    live = SimpleNamespace(available=True, gated=None, prefers_audio=False, prefetched=[], discarded=[])
    live.prefetch = lambda owner=None: live.prefetched.append(owner)
    live.discard = lambda owner=None: live.discarded.append(owner)
    stt = FakeSTT("kullanılmamalı", gate)
    va, _agent, _sp, _seen = make_va(stt, live=live)
    va.full_text_max = 0  # the old head check, not the one-pass transcript
    jobs = []
    va._jobs = SimpleNamespace(put=jobs.append)
    audio = speech(1.0)
    va.handle_audio(audio, direct=False)
    assert stt.calls == 0 and jobs == [audio]
    assert va.decision["reason"] == "uyandi" and va.decision["woke"] is True
    assert len(live.prefetched) == 1 and live.discarded == []


def test_too_short_audio_is_dropped():
    stt = FakeSTT("Alice", FakeGate("Alice"))
    va, agent, _sp, seen = make_va(stt)
    va.handle_audio(speech(0.2), direct=True)
    assert stt.calls == 0 and va.decision["reason"] == "kisa" and va.decision["dur"] == 0.2
    assert len(seen) == 1


def test_another_speakers_voice_is_dropped_before_transcription(quiet_voice_log):
    gate = FakeVoicePrint(0.1)
    stt = FakeSTT("Alice saat kaç", FakeGate("Alice saat kaç"))
    va, agent, _sp, _seen = make_va(stt, speaker_gate=gate)
    va.handle_audio(speech(2.0), direct=False)
    assert stt.calls == 0 and stt.wake_gate.calls == 0 and agent.turns == []
    d = va.decision
    assert d["reason"] == "ses_izi" and d["spk"] == 0.1 and d["thr"] == 0.45
    assert any("someone else spoke" in line for line in quiet_voice_log)


def test_stt_failure_is_recorded(quiet_voice_log):
    stt = FakeSTT(error=STTError("Groq: 503"))
    va, agent, _sp, _seen = make_va(stt)
    emitted = []
    va.emit = emitted.append
    va.handle_audio(speech(1.0), direct=True)
    assert va.decision["reason"] == "stt_hata" and agent.turns == []
    # a sentence for the screen (#1047), the engine's own text for voice.log
    assert emitted == ["Speech recognition failed: the service had an error on its side. This usually passes; try "
                       "again in a little while."]
    assert "stt error: Groq: 503" in quiet_voice_log


def test_noise_transcript_is_not_answered():
    stt = FakeSTT("Altyazı M.K.")
    va, agent, _sp, _seen = make_va(stt)
    va.handle_audio(speech(1.0), direct=True)
    time.sleep(0.1)
    assert va.decision["reason"] == "halusinasyon" and agent.turns == []


def test_alice_be_quiet_mutes_without_answering():
    stt = FakeSTT("kullanılmamalı", FakeGate("Alice sus"))
    va, agent, sp, _seen = make_va(stt)
    va.handle_audio(speech(1.0), direct=False)
    assert va.decision["reason"] == "susturma" and va.decision["woke"] is True
    assert va.muted is True and va.armed_until == 0.0 and "<stop>" in sp.said
    assert stt.calls == 0 and agent.turns == []


def test_decision_and_audio_are_kept_next_to_each_other_in_the_fake_home():
    stt = FakeSTT("Alice, saat kaç?", FakeGate("Alice saat kaç"))
    va, agent, _sp, seen = make_va(stt)
    va.keep_recent = True
    va.handle_audio(speech(1.0), direct=False)
    (_audio, _d, path), = seen
    assert path.parent == alice_home() / "voice" / "recent"
    assert Audio.load(path).seconds == 1.0
    side = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert side["reason"] == "uyandi" and side["head"] == "Alice, saat kaç?"


def test_a_broken_decision_hook_does_not_stop_listening(quiet_voice_log):
    stt = FakeSTT("Alice, saat kaç?", FakeGate("Alice saat kaç"))
    va, agent, _sp, _seen = make_va(stt)

    def broken(audio, d, path):
        raise ValueError("corpus locked")

    va.on_decision = broken
    va.handle_audio(speech(1.0), direct=False)
    assert wait_for(lambda: agent.turns == ["saat kaç?"])
    assert any("corpus locked" in line for line in quiet_voice_log)


# -- build_voice_agent ---------------------------------------------------------------------------------------------


class VolumeSpeaker(FakeSpeaker):
    alert_volume = 0.0
    volume = 0.0
    alerts_muted = False


def _cfg(**voice):
    cfg = make_config({"fast": ["a:m"], "smart": ["a:m"], "voice": ["a:v"]})
    cfg.data.setdefault("voice", {}).update(voice)
    return cfg


def test_voice_agent_gets_the_voice_instructions(tmp_path):
    inner = object()
    sp = VolumeSpeaker()
    agent, speaker, ctx = build_voice_agent(_cfg(), inner, sp, cwd=tmp_path)
    system = agent.messages[0]["content"]
    assert system.count("# Voice mode") == 1
    assert "Answer in Turkish" in system  # the speech language from the test environment
    assert "{language}" not in system
    assert speaker is sp
    assert isinstance(agent.ui, VoiceUI) and agent.ui.speaker is sp and agent.ui.inner is inner
    assert Path(ctx.cwd) == tmp_path
    assert agent.role == "voice"


def test_voice_agent_follows_the_speech_language(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_SPEECH_LANG", "en")
    agent, _sp, _ctx = build_voice_agent(_cfg(), None, VolumeSpeaker(), cwd=tmp_path)
    assert "Answer in English" in agent.messages[0]["content"]


def test_voice_agent_applies_the_volume_settings(tmp_path):
    sp = VolumeSpeaker()
    build_voice_agent(_cfg(volume=0.7, alert_volume=0.2, game_alerts=True), None, sp, cwd=tmp_path)
    assert (sp.volume, sp.alert_volume, sp.alerts_muted) == (0.7, 0.2, False)
    sp2 = VolumeSpeaker()
    build_voice_agent(_cfg(), None, sp2, cwd=tmp_path)
    assert (sp2.volume, sp2.alert_volume, sp2.alerts_muted) == (1.0, 0.5, True)  # game alerts are off by default


def test_voice_agent_without_a_voice_role_keeps_the_default_role(tmp_path):
    cfg = make_config({"fast": ["a:m"], "smart": ["a:m"]})
    agent, _sp, _ctx = build_voice_agent(cfg, None, VolumeSpeaker(), cwd=tmp_path)
    assert agent.role != "voice"


def test_voice_agent_builds_its_own_speaker_when_none_is_given(tmp_path, monkeypatch):
    made = []

    class FakeTTS:
        warmed = False

        def warm_up(self):
            self.warmed = True

    class MadeSpeaker(VolumeSpeaker):
        def __init__(self, tts):
            super().__init__()
            self.tts = tts
            made.append(self)

    tts = FakeTTS()
    monkeypatch.setattr("alice.voice.tts.make_tts", lambda cfg: tts)
    monkeypatch.setattr(A, "Speaker", MadeSpeaker)
    _agent, speaker, _ctx = build_voice_agent(_cfg(), None, cwd=tmp_path)
    assert made == [speaker] and speaker.tts is tts and tts.warmed


def test_wake_gate_time_is_written_in_english():
    # #480: "woke [base 1.20s, 0.80 wait]: ..." is what the night report and mood readers see now.
    from types import SimpleNamespace

    from alice.voice.assistant import _gate_time

    assert _gate_time(SimpleNamespace(model_name="base", last_seconds=1.2, last_wait=0.8)) == "base 1.20s, 0.80 wait"
    assert _gate_time(SimpleNamespace(model_name="base", last_seconds=0.5, last_wait=None)) == "base 0.50s"


def test_sus_over_an_announcement_stops_it_with_hey_alice_off():
    stt = FakeSTT(text="sus", gate=FakeGate("sus"))
    va, _agent, sp, _seen = make_va(stt)
    va.wake_phrase = False
    sp.speaking = True  # a reminder or a finished job is being read out
    va.handle_audio(speech(1.0), direct=False)
    assert va.muted and va.decision["reason"] == "susturma"
    assert stt.calls == 0  # heard by the local model only: nothing leaves the computer
