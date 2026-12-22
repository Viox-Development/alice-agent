"""Voice assistant paths the other voice tests leave out: the UI forwarding, the job worker's fallbacks, the listening
loop and its microphone recovery, and the Live helpers.

Everything is faked (speaker, agent, STT, voice print, Live, microphone): no model, device or network is used.
"""

from __future__ import annotations

import queue
import threading
import time
from types import SimpleNamespace

import pytest

from alice.config import alice_home
from alice.voice import assistant as A
from alice.voice.assistant import VoiceAssistant, VoiceUI
from alice.voice.audio import Audio
from alice.voice.live import LiveError
from alice.voice.stt import STTError
from tests.test_voice_assistant import FakeAgent, FakeGate, FakeSpeaker, FakeSTT, FakeVoicePrint, speech, wait_for

REAL_VOICE_LOG = A.voice_log


@pytest.fixture(autouse=True)
def log(monkeypatch):
    lines: list[str] = []
    monkeypatch.setattr(A, "voice_log", lines.append)
    return lines


class StopAgent(FakeAgent):
    def __init__(self):
        super().__init__()
        self.stops = 0
        self.messages = [{"role": "system", "content": "sys"}]

    def stop(self):
        self.stops += 1


class FakeLive:
    available = True
    prefers_audio = False

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls: list[tuple] = []
        self.discarded = 0
        self.playing = False

    def prefetch(self, owner=None):
        self.calls.append(("prefetch",))

    def discard(self, owner=None):
        self.discarded += 1

    def converse(self, text, q, stop, **kw):
        self.calls.append(("converse", text, kw))
        if self.error is not None:
            raise self.error


def make(stt=None, agent=None, **kw):
    agent = agent or StopAgent()
    sp = FakeSpeaker()
    va = VoiceAssistant(agent, sp, stt=stt, **kw)
    return va, agent, sp


class Recorder:
    """An inner UI that records every forwarded call."""

    def __init__(self):
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a: self.calls.append((name, *a))


# -- VoiceUI -------------------------------------------------------------------------------------------------------


def test_voice_ui_forwards_the_other_events_to_the_inner_ui():
    sp, inner = FakeSpeaker(), Recorder()
    ui = VoiceUI(sp, inner)
    old = ui.splitter
    ui.stream_start()
    ui.thinking_delta("hm")
    ui.stream_reset()
    ui.tool_end("c1", "shell", "ok")
    ui.info("bilgi")
    assert [c[0] for c in inner.calls] == ["stream_start", "thinking_delta", "stream_reset", "tool_end", "info"]
    assert sp.said == ["<stop>"] and ui.splitter is not old  # a reset stream is not spoken half way


def test_permission_goes_to_the_inner_ui_when_there_is_no_voice_question():
    inner = SimpleNamespace(ask_permission=lambda name, summary, risk: f"{name}:{risk}")
    assert VoiceUI(FakeSpeaker(), inner).ask_permission("shell", "rm", "high") == "shell:high"


def test_permission_without_any_way_to_ask_is_refused():
    assert VoiceUI(FakeSpeaker()).ask_permission("shell", "rm", "high") == "n"


@pytest.mark.parametrize("answer,expected", [(True, "y"), (False, "n")])
def test_permission_is_asked_out_loud(answer, expected):
    asked = []
    ui = VoiceUI(FakeSpeaker(), ask=lambda q: asked.append(q) or answer)
    assert ui.ask_permission("shell", "x" * 300, "high") == expected
    assert len(asked) == 1 and "x" * 120 in asked[0] and "x" * 121 not in asked[0]


# -- small helpers ---------------------------------------------------------------------------------------------------


def test_voice_log_rotates_a_large_file():
    p = alice_home() / "voice.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * 2_000_001)
    REAL_VOICE_LOG("yeni satir")
    assert p.with_suffix(".log.1").stat().st_size == 2_000_001
    assert p.read_text(encoding="utf-8").endswith(" yeni satir\n")


def test_hey_before_the_name_is_skipped_when_guessing_a_wake_word():
    assert A._wake_like("hey alis naber")
    assert not A._wake_like("hey ahmet gel")


def test_live_text_options_read_the_voice_settings():
    off = A.live_text_options({"live_text_min": ""})
    assert off["live_text_min"] is None and off["live_gate"] is True and off["smart_route"] is True
    on = A.live_text_options({"live_text_min": "-0.5", "live_text_wait": 2, "live_follow": 3, "live_gate": False,
                              "smart_route": 0, "social_follow": False})
    assert on == {"live_text_min": -0.5, "live_text_wait": 2.0, "live_follow": 3.0, "live_gate": False,
                  "smart_route": False, "social_follow": False}


def test_make_live_is_off_outside_live_mode():
    cfg = SimpleNamespace(data={"voice": {"mode": "classic"}})
    assert A.make_live(cfg, None) is None


def test_make_live_with_only_chatgpt_gives_up_when_realtime_fails(monkeypatch, log):
    import alice.voice.live_chatgpt as lc

    def boom(*a, **kw):
        raise RuntimeError("no proxy")

    monkeypatch.setattr(lc, "RealtimeSession", boom)
    cfg = SimpleNamespace(data={"voice": {"mode": "live", "live_backend": "chatgpt"}})
    assert A.make_live(cfg, None) is None
    assert log == ["ChatGPT realtime cannot be used: no proxy"]


# -- construction and events -----------------------------------------------------------------------------------------


def test_live_barge_in_needs_a_verified_voice():
    live = FakeLive()
    live.barge_ok = None
    va, _agent, _sp = make(live=live)
    assert live.barge_ok() is False
    va.live_gate.verify = lambda pcm: True
    assert live.barge_ok() is True


def test_interrupting_while_a_question_waits_only_stops_the_speech():
    va, agent, sp = make()
    sp.speaking = True
    va._awaiting_answer = True
    va._interrupt()
    assert sp.said == ["<stop>"] and not va.ui.muted and agent.stops == 0


def test_interrupting_a_running_turn_stops_the_agent():
    va, agent, sp = make()
    va._busy.set()
    va._interrupt()
    assert va.ui.muted and agent.stops == 1


def test_hush_during_a_turn_stops_the_agent():
    va, agent, _sp = make()
    va._busy.set()
    va._hush()
    assert va.muted and va.ui.muted and agent.stops == 1


def test_a_stale_answer_that_vanishes_does_not_block_the_question():
    va, _agent, _sp = make()

    class Answers:
        def empty(self):
            return False  # says it has one, then it is gone (another thread took it)

        def get_nowait(self):
            raise queue.Empty

        def get(self, timeout=None):
            return "evet"

    va._answers = Answers()
    assert va.ask_yes_no("Silinsin mi?", timeout=1) is True


def test_blank_text_is_ignored():
    va, _agent, sp = make()
    va.handle_text("   ", direct=True)
    assert sp.said == [] and va._jobs.empty()


def test_hush_while_a_question_waits_answers_no():
    va, _agent, _sp = make()
    va._awaiting_answer = True
    va.handle_text("Alice sus", direct=False)
    assert va._answers.get_nowait() == "hayır" and va.muted


def test_a_new_request_during_a_turn_stops_the_old_one():
    va, agent, _sp = make()
    va._jobs = queue.Queue()  # keep the job here: the worker thread reads the old queue
    va._busy.set()
    va.handle_text("Alice YouTube'u aç", direct=False)
    assert agent.stops == 1 and va.ui.muted and va._jobs.get_nowait() == "YouTube'u aç"


def test_a_failing_second_ear_keeps_the_first_decision():
    class Broken:
        name = "groq:whisper"

        def transcribe(self, audio):
            raise OSError("down")

    va, _agent, _sp = make(stt=SimpleNamespace(engines=[Broken()]))
    assert va._second_ear(speech(), "") == ""


# -- recordings and decisions ----------------------------------------------------------------------------------------


def test_old_recordings_are_pruned():
    va, _agent, _sp = make()
    d = alice_home() / "voice" / "recent"
    d.mkdir(parents=True)
    (d / "00000000-000000-000.wav").write_bytes(b"x")
    (d / "00000000-000000-000.json").write_text("{}")
    va.RECENT_KEEP = 1
    path = va._keep_recent(speech(0.5))
    assert path is not None and sorted(p.name for p in d.iterdir()) == [path.name]


def test_a_recording_that_cannot_be_saved_is_skipped():
    va, _agent, _sp = make()

    def broken(path):
        raise OSError("disk full")

    assert va._keep_recent(SimpleNamespace(save=broken)) is None


def test_decision_file_errors_do_not_stop_listening(tmp_path):
    va, _agent, _sp = make()
    va.keep_recent = True
    wav = tmp_path / "s.wav"
    (tmp_path / "s.json").mkdir()  # writing the decision file fails
    va._keep_recent = lambda audio: wav

    class Unsaveable(Audio):
        def save(self, path):
            raise OSError("no room")

    joined = Unsaveable(b"\x01\x00" * 16000, 16000)

    def handle(audio, direct, started, ptt):
        va._final_audio = joined  # the decision was made on a joined recording
        va._decide("uyandi", woke=True)

    va._handle_audio = handle
    seen = []
    va.on_decision = lambda audio, d, path: seen.append((audio, d))
    va.handle_audio(speech(0.5), direct=False)
    assert seen[0][0] is joined and seen[0][1]["joined"] is True and seen[0][1]["reason"] == "uyandi"


# -- handle_audio branches -------------------------------------------------------------------------------------------


def test_a_friend_in_the_discord_follow_up_window_gets_no_answer(log):
    stt = FakeSTT("naber")
    va, agent, _sp = make(stt=stt, speaker_gate=FakeVoicePrint(0.40), social=lambda: "discord")
    va.handle_audio(speech(1.0), direct=True, started=time.monotonic())
    assert va.decision["reason"] == "gri" and stt.calls == 0
    assert "someone else spoke in the follow-up window (voice print), no answer" in log


def test_an_unwoken_sentence_releases_the_prefetched_live_connection():
    live = FakeLive()
    va, _agent, _sp = make(stt=FakeSTT(gate=FakeGate("merhaba nasılsın")), live=live)
    va.handle_audio(speech(1.0), direct=False)
    assert va.decision["reason"] == "uyandirma_yok" and live.calls == [("prefetch",)] and live.discarded == 1


def test_a_gray_follow_up_releases_the_prefetched_live_connection():
    live = FakeLive()
    va, _agent, _sp = make(stt=FakeSTT(gate=FakeGate("bugün hava güzel")), live=live,
                           speaker_gate=FakeVoicePrint(0.40))
    va.armed_until = time.monotonic() + 5  # follow-up window: no "Alice" needed
    va.handle_audio(speech(1.0), direct=False, started=time.monotonic())
    assert va.decision["reason"] == "gri" and live.discarded == 1 and va._jobs.empty()


def test_saying_alice_lifts_the_hush(log):
    stt = FakeSTT("Alice saat kaç", gate=FakeGate("Alice saat kaç"))
    va, _agent, _sp = make(stt=stt)
    va._jobs = queue.Queue()
    va.muted = True
    va.handle_audio(speech(1.0), direct=False)
    assert not va.muted and "hush lifted" in log and va._jobs.get_nowait() == "saat kaç"


# -- voice print ----------------------------------------------------------------------------------------------------


def test_a_voice_print_that_turns_out_empty_accepts_everyone():
    class Empty(FakeVoicePrint):
        def check(self, pcm, rate):
            self.active = False  # no voice enrolled after all
            return False

    va, _agent, _sp = make(speaker_gate=Empty(0.1))
    assert va._is_user(speech()) is True


def test_an_unscored_sentence_teaches_the_voice_print_nothing():
    learned = []
    gate = FakeVoicePrint(0.9)
    gate.learn = lambda *a, **kw: learned.append(a)
    va, _agent, _sp = make(speaker_gate=gate)
    va._learn_voice(speech(1.5))
    time.sleep(0.05)
    assert learned == [] and gate.checked == 0


def test_a_failing_voice_print_update_is_logged(log):
    gate = FakeVoicePrint(0.9)

    def learn(*a, **kw):
        raise RuntimeError("disk")

    gate.learn = learn
    va, _agent, _sp = make(speaker_gate=gate)
    va._learn_voice(speech(1.5), sure=True)
    assert wait_for(lambda: "could not update the voice print: disk" in log)


# -- wake scan and local transcript ----------------------------------------------------------------------------------


def test_wake_scan_stops_when_too_little_audio_is_left():
    gate = FakeGate("")
    va, _agent, _sp = make()
    audio = speech(2.5)
    assert va._scan_wake(gate, audio, "") == (audio, "") and gate.calls == 0


def test_wake_scan_stops_at_real_speech_without_the_name():
    gate = FakeGate("ahmet gel buraya")
    va, _agent, _sp = make()
    audio = speech(6.0)
    assert va._scan_wake(gate, audio, "") == (audio, "") and gate.calls == 1


class TextGate(FakeGate):
    def __init__(self, result):
        super().__init__("")
        self.result = result
        self.prompts = []

    def transcribe(self, audio, prompt=None):
        self.prompts.append(prompt)
        return self.result


def test_the_first_sentence_is_transcribed_locally_while_live_connects():
    gate = TextGate(("Alice hava nasıl", -0.2))
    va, _agent, _sp = make(stt=FakeSTT(gate=gate), live=FakeLive())
    result = va._local_text(speech())
    assert result() == "hava nasıl" and len(gate.prompts) == 1


def test_a_local_transcript_that_does_not_arrive_sends_the_audio(log):
    gate = TextGate(None)
    va, _agent, _sp = make(stt=FakeSTT(gate=gate), live=FakeLive(), live_text_wait=0.5)
    assert va._local_text(speech())() is None
    assert "the local transcript was not ready in time, sending the audio" in log


def test_live_gets_the_moment_the_user_stopped_talking():
    live = FakeLive()
    live.prefers_audio = True
    va, _agent, _sp = make(live=live)
    audio = speech()
    audio.ended = 123.0
    assert va._converse_live("", audio) is True
    assert live.calls[0][2]["ended"] == 123.0


def test_the_live_gate_verifies_the_voice_only_while_alice_speaks():
    live = FakeLive()
    gate = FakeVoicePrint(0.9)
    va, _agent, _sp = make(live=live, speaker_gate=gate)
    live.playing = True
    va._tune_live_gate()
    assert va.live_gate.vad.boost == 2.5 and va.live_gate.verify(b"\x00\x00") is True and gate.checked == 1
    live.playing = False
    va._tune_live_gate()
    assert va.live_gate.vad.boost == 1.0 and va.live_gate.verify is None


# -- workers ---------------------------------------------------------------------------------------------------------


def test_a_sentence_that_crashes_leaves_a_trace(log):
    va, _agent, _sp = make()

    def boom(*a):
        raise ValueError("bad frame")

    va.handle_audio = boom
    va._utter_q.put((speech(), True, None, True, time.monotonic()))
    assert wait_for(lambda: "could not handle the sentence (ValueError): bad frame" in log)


def test_a_late_background_result_is_shown_and_said(monkeypatch, log):
    from alice.hud import views

    def broken(text):
        raise RuntimeError("no hud")

    monkeypatch.setattr(views, "speech", broken)
    va, _agent, sp = make()
    va._announce("Derleme bitti.")
    assert sp.said == ["Derleme bitti."] and log == ["background result delivered outside the conversation: Derleme bitti."]
    va.muted = True
    va._announce("Bir daha.")
    assert sp.said == ["Derleme bitti."]


def test_a_broken_hud_does_not_break_the_conversation(monkeypatch):
    from alice.hud import views

    def broken(state, detail=""):
        raise RuntimeError("no hud")

    monkeypatch.setattr(views, "voice_state", broken)
    make()[0]._hud("think")


# -- _handle_job -----------------------------------------------------------------------------------------------------


def test_a_live_crash_falls_back_to_transcription(log):
    live = FakeLive(error=RuntimeError("socket"))
    va, agent, _sp = make(stt=FakeSTT("Alice saat kaç"), live=live)
    va._handle_job(speech())
    assert "live error: socket" in log and agent.turns == ["saat kaç"] and va._live_q is None


def test_a_follow_up_sentence_is_answered_when_live_cannot_open():
    live = FakeLive(error=LiveError("connection refused"))
    va, agent, _sp = make(stt=FakeSTT("YouTube'u aç"), live=live)
    va._handle_job(speech())  # a follow-up or push-to-talk sentence: no "Alice" in it
    assert agent.turns == ["YouTube'u aç"]


def test_a_fallback_transcript_that_is_only_noise_is_not_answered():
    va, agent, _sp = make(stt=FakeSTT("Altyazı M.K."), live=FakeLive(error=LiveError("down")))
    va._handle_job(speech())
    assert agent.turns == []


def test_a_fallback_transcription_error_is_shown():
    shown = []
    va, agent, _sp = make(stt=FakeSTT(error=STTError("timeout")), live=FakeLive(error=LiveError("down")),
                          emit=shown.append)
    va._handle_job(speech())
    assert agent.turns == [] and "Speech recognition failed: the connection was lost. Check the internet connection." in shown
    assert not any("timeout" in s for s in shown)  # the raw text goes to voice.log, not the screen (#1047)


def test_a_live_crash_on_text_carries_on_with_the_agent(log):
    va, agent, _sp = make(live=FakeLive(error=RuntimeError("socket")))
    va._handle_job("saat kaç")
    assert "live error: socket" in log and agent.turns == ["saat kaç"]


def test_an_empty_job_without_live_does_nothing():
    va, agent, sp = make()
    va._handle_job("")
    assert agent.turns == [] and sp.said == []


def test_a_long_silence_starts_a_new_conversation():
    va, agent, _sp = make()
    agent.messages += [{"role": "user", "content": "eski"}, {"role": "assistant", "content": "cevap"}]
    va._last_turn = time.monotonic() - va.idle_reset - 1
    seen = []
    agent.run_turn = lambda text: seen.append(list(agent.messages)) or ""
    va._handle_job("yeni konu")
    assert seen == [[{"role": "system", "content": "sys"}]]


def test_a_question_that_needs_thought_goes_to_the_brain_for_one_turn(log, monkeypatch):
    from alice.voice import latency

    recorded = []
    monkeypatch.setattr(latency, "record", lambda kind, wait, **kw: recorded.append((kind, wait, kw)))
    va, agent, sp = make()
    agent.role = "voice"
    roles = []
    agent.run_turn = lambda text: roles.append(agent.role) or "Çünkü..."
    expected = []
    sp.expect = lambda started, cb=None: expected.append(cb)
    va._handle_job("gökyüzü neden mavi")
    assert roles == ["brain"] and agent.role == "voice"
    assert "question that needs thinking: going to the brain model" in log
    assert expected[-1] is None and callable(expected[0])
    expected[0](0.4)
    assert recorded == [("klasik", 0.4, {"tools": False, "stt": False, "model": ""})]


# -- run and the listening loop --------------------------------------------------------------------------------------


class Mic:
    def __init__(self, reads, stop: threading.Event, reopen_error: Exception | None = None):
        self.reads = list(reads)
        self.stop = stop
        self.reopen_error = reopen_error
        self.reopened = 0
        self.name = "Headset"

    def read(self):
        if not self.reads:
            self.stop.set()
            return b"\x01\x00" * 480
        item = self.reads.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def reopen(self):
        self.reopened += 1
        if self.reopen_error is not None:
            raise self.reopen_error


class FastEvent(threading.Event):
    def wait(self, timeout=None):
        return super().wait(0)


def listening_va(monkeypatch, audios=(), **kw):
    """A VoiceAssistant whose listening loop runs in the test thread; utterances() is faked to drain the frames, then
    hand back the given sentences."""
    va, agent, sp = make(**kw)
    va.stop_event = FastEvent()
    va._utter_q = queue.Queue()  # sentences stay here: the worker thread reads the old queue

    def fake_utterances(frames, vad, stop, end_silence, on_start, preroll, hand_over):
        seen = list(frames)
        va.frames_seen = seen
        yield from audios

    monkeypatch.setattr(A, "utterances", fake_utterances)
    return va, agent, sp


def test_run_keeps_live_warm_and_gives_up_without_a_mic_package(monkeypatch):
    live = FakeLive()
    warm = []
    live.keep_warm = lambda ready, stop: warm.append(ready)

    def no_package():
        raise ImportError("no sounddevice", name="sounddevice")

    shown = []
    va, _agent, _sp = make(live=live, mic_factory=no_package, emit=shown.append)
    va.run()
    assert warm and warm[0]() is True
    assert any("sounddevice" in s for s in shown)


class MicCM:
    def __init__(self, mic):
        self.mic = mic
        self.exited = False

    def __enter__(self):
        return self.mic

    def __exit__(self, *a):
        self.exited = True


def test_a_failing_listening_loop_restarts(monkeypatch, log):
    cm = MicCM(object())
    va, _agent, _sp = make(mic_factory=lambda: cm)
    monkeypatch.setattr(A, "time", SimpleNamespace(**{**vars(time), "sleep": lambda s: None}))
    runs = []

    def listen(mic, ptt, wake):
        runs.append(mic)
        if len(runs) == 1:
            raise RuntimeError("driver")

    va._listen = listen
    va.run()
    assert len(runs) == 2 and cm.exited and "the listening loop failed, restarting: RuntimeError('driver')" in log


def test_a_listening_loop_failing_on_stop_ends_quietly(log):
    cm = MicCM(object())
    va, _agent, _sp = make(mic_factory=lambda: cm)

    def listen(mic, ptt, wake):
        va.stop_event.set()
        raise RuntimeError("closed")

    va._listen = listen
    va.run()
    assert cm.exited and not any("restarting" in line for line in log)


def test_opening_the_mic_after_stop_gives_nothing():
    va, _agent, _sp = make()
    va.stop_event.set()
    assert va._open_mic() is None


def test_mic_read_errors_and_failed_reopen_keep_listening(monkeypatch, log):
    va, _agent, _sp = listening_va(monkeypatch)
    mic = Mic([OSError("unplugged")], va.stop_event, reopen_error=OSError("still gone"))
    va._listen(mic, None, None)
    assert mic.reopened == 1 and "could not read the microphone, retrying: unplugged" in log


def test_a_digitally_silent_mic_is_reopened(monkeypatch, log):
    va, _agent, _sp = listening_va(monkeypatch)
    silent = b"\x00\x00" * 480
    mic = Mic([silent, silent], va.stop_event, reopen_error=None)
    va._mic_silent_since = va._mic_retry = time.monotonic() - 20
    va._mic_warned = True

    calls = []

    def reopen():
        calls.append(1)
        if len(calls) == 2:
            raise OSError("busy")

    mic.reopen = reopen
    va._listen(mic, None, None)
    # the second frame comes too soon after the first reopen, so reset the timer between them
    assert calls == [1] and "microphone reopened: Headset" in log
    va.stop_event.clear()
    va._mic_retry = time.monotonic() - va.MIC_REOPEN - 1  # sound has come from it by now: a noise gate, tried less often
    mic.reads = [silent]
    va._listen(mic, None, None)
    assert "could not reopen the microphone: busy" in log


def test_frames_go_to_live_while_a_conversation_is_open(monkeypatch):
    live = FakeLive()
    va, _agent, _sp = listening_va(monkeypatch, live=live)
    fed = []
    va.live_gate = SimpleNamespace(feed=lambda f: fed.append(f) or [f, f], vad=SimpleNamespace(boost=1.0),
                                   verify=None)
    q: queue.Queue = queue.Queue()
    va._live_q, va._live_q_at = q, time.monotonic()
    frame = b"\x05\x00" * 480
    va._listen(Mic([frame], va.stop_event), None, None)
    assert fed == [frame, b"\x01\x00" * 480] and q.qsize() == 4 and va.frames_seen == []


def test_frames_go_to_live_unfiltered_without_a_gate(monkeypatch):
    va, _agent, _sp = listening_va(monkeypatch, live=FakeLive(), live_gate=False)
    q: queue.Queue = queue.Queue()
    va._live_q, va._live_q_at = q, time.monotonic()
    va._listen(Mic([b"\x05\x00" * 480], va.stop_event), None, None)
    assert q.qsize() == 2


def test_an_orphaned_live_queue_gives_the_mic_back(monkeypatch, log):
    va, _agent, _sp = listening_va(monkeypatch, live=FakeLive())
    va._live_q, va._live_q_at = queue.Queue(), time.monotonic() - va.LIVE_Q_ORPHAN - 1
    va._listen(Mic([b"\x05\x00" * 480], va.stop_event), None, None)
    assert va._live_q is None and len(va.frames_seen) == 2
    assert "the live conversation queue was left without an owner, the microphone went back to normal" in log


def test_a_wake_word_model_hit_opens_the_window(monkeypatch):
    shown = []
    va, _agent, _sp = listening_va(monkeypatch, emit=shown.append)
    va.muted = True
    wake = SimpleNamespace(detect=lambda frame: True)
    va._listen(Mic([], va.stop_event), None, wake)
    assert not va.muted and va.armed_until > time.monotonic() and "I'm awake" in shown


def test_heard_sentences_are_queued_with_their_window(monkeypatch):
    warmed = []
    gate = SimpleNamespace(warm_up=lambda: warmed.append(1))
    a1, a2 = speech(0.5), speech(1.0)
    va, _agent, _sp = listening_va(monkeypatch, audios=[a1, a2], stt=FakeSTT(gate=gate))
    va._speech_at = time.monotonic()
    va.armed_until = time.monotonic() + 5
    va._listen(Mic([], va.stop_event), None, None)
    first = va._utter_q.get_nowait()
    assert warmed == [1] and first[0] is a1 and first[1] is True and first[3] is False
    assert isinstance(a1.ended, float) and va._utter_q.get_nowait()[0] is a2


def test_open_mic_sentences_are_skipped_in_push_to_talk_social_mode(monkeypatch):
    va, _agent, _sp = listening_va(monkeypatch, audios=[speech()], ptt_key="f9", social_ptt=True,
                                   social=lambda: "discord")
    va._listen(Mic([], va.stop_event), None, None)
    assert va._utter_q.empty()


def test_stop_ends_listening_and_speech():
    va, _agent, sp = make()
    va.stop()
    assert va.stop_event.is_set() and sp.said == ["<stop>"]


def test_alice_be_quiet_releases_the_prefetched_live_connection():
    live = FakeLive()
    va, _agent, _sp = make(stt=FakeSTT(gate=FakeGate("Alice sus")), live=live)
    va.handle_audio(speech(1.0), direct=False)
    assert va.decision["reason"] == "susturma" and va.muted and live.discarded == 1
    assert [c for c in live.calls if c[0] == "converse"] == []
