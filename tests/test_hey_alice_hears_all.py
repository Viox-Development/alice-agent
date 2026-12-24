""""Hey Alice" from her name to the answer: nothing said is lost, a volume request is no "be quiet", "thanks" ends the talk
and not the job, and what goes wrong is told."""

from __future__ import annotations

import base64
import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.voice import assistant as A
from alice.voice import listen
from alice.voice.audio import Audio
from alice.voice.lang import not_for_me
from alice.voice.live import NoAnswer
from alice.voice.listen import ends_with_hush, is_goodbye, is_yes
from tests.test_live_paths import FakeOut, ScriptWS, agent_ns, sc, session, wait_for
from tests.test_voice_assistant_paths import FakeLive, StopAgent, make

LOUD, NONE = b"\x05\x20" * 480, b"\0\0" * 480


# ------------------------------------------------------------------ the words
@pytest.mark.parametrize("text", ["Müziğin sesini kıs", "Spotify'ın sesini kapat", "Discord'u sessize al", "videonun sesini kes",
                                  "bilgisayarı uyku moduna geç", "Müziğin sesini kıs Alice"])
def test_a_request_about_sound_is_no_hush(text):
    assert not ends_with_hush(text)


@pytest.mark.parametrize("text", ["sesini kıs", "Alice sesini kes", "bir şey diyeceğim Alice sessize geç", "tamam artık sus"])
def test_a_hush_about_her_voice_still_is_one(text):
    assert ends_with_hush(text)


@pytest.mark.parametrize("text, yes", [
    ("İptal et tamam", False), ("Tamam, İptal", False), ("İstemiyorum, tamam", False), ("Tamam mı?", False), ("doğru değil", False),
    ("Aynen", True), ("Tabi", True), ("He", True), ("Evet, gönder", True), ("CONFIRM", True), ("Hayır", False), ("saat kaç", False)])
def test_what_counts_as_a_yes(text, yes):
    assert is_yes(text) is yes


@pytest.mark.parametrize("text, no", [("sana demedim", True), ("sana söylemiyorum", True), ("sana konuşmuyorum", True),
                                      ("Sana söylemiştim zaten", False), ("bunu sana söylemek istedim", False),
                                      ("sana demedim mi Spotify'ı aç", False)])
def test_only_a_denial_means_it_was_not_for_her(text, no):
    assert not_for_me(text) is no


def test_thanks_ends_the_talk_and_dur_ends_the_work():
    assert all(map(is_goodbye, ("Tamam, teşekkürler", "Bu kadar", "iyi geceler Alice", "thank you")))
    assert not any(map(is_goodbye, ("dur", "sus teşekkürler", "yeter", "saat kaç")))


# ------------------------------------------------------------------ a live conversation
def words(*pieces):
    return [sc(inputTranscription={"text": p}) for p in pieces]


CALL = {"toolCall": {"functionCalls": [{"id": "1", "name": "media", "args": {}}]}}


def talk(script, **voice):
    """A conversation in which Gemini's transcript comes in pieces, and then a call. (session, ran the call, stopped)"""
    ran, stops = [], []
    agent = agent_ns(_execute_calls=lambda calls: ran.append(1) or [NS(text="ok", is_error=False, images=None, meta={})],
                     stop=lambda: stops.append(1))
    s, logs = session(ScriptWS(script), agent=agent, **voice)
    s.ANSWER_WAIT = 0.5
    try:
        s.converse("", queue.Queue(), threading.Event())
    except NoAnswer:
        pass  # some of these conversations end without an answer
    return s, bool(ran), bool(stops), logs


@pytest.mark.parametrize("pieces", [("Dur", "um nedir"), ("Kes", "inlikle öyle"), ("Dur", ", onu değil ötekini aç"),
                                    ("Teşekkürler", ", şimdi Spotify'ı aç"), ("Müziğin", " sesini", " kıs")])
def test_the_first_words_do_not_hang_up(pieces):
    s, ran, stopped, _ = talk([*words(*pieces), CALL, sc(turnComplete=True)])
    assert ran and not s.hushed and not stopped


@pytest.mark.parametrize("said, stops", [("Alice dur", True), ("Sus", True), ("Tamam, teşekkürler", False), ("sana demedim", False)])
def test_what_ends_a_conversation_and_what_ends_the_work(said, stops):
    t0 = time.monotonic()
    s, _ran, stopped, logs = talk(words(said), live_idle=5)
    assert s.hushed and s.goodbye is not stops and stopped is stops
    assert time.monotonic() - t0 < 3 and any("live hushed" in m for m in logs)


def test_her_voice_waits_at_once_while_the_words_settle():
    holds = []
    out = FakeOut()
    out.hold = lambda seconds: holds.append(seconds) or True
    s, _logs = session(ScriptWS(words("Dur")), out=out, live_idle=5)
    at = []
    s.hush = lambda text="", hush=s.hush: at.append((time.monotonic(), text)) or hush(text)
    s.converse("", queue.Queue(), threading.Event())
    assert holds and holds[0] >= s.STOP_SETTLE and at[0][1] == "Dur"


def test_a_first_request_without_an_answer_is_given_back():
    s, _logs = session(ScriptWS([{"goAway": {}}]), live_idle=5)
    with pytest.raises(NoAnswer) as e:
        s.converse("", queue.Queue(), threading.Event(), first_audio=LOUD * 10)
    assert e.value.heard is False


def test_a_later_one_is_not_begun_again_from_the_first():
    pcm = base64.b64encode(b"\1\0" * 2400).decode()
    answer = sc(modelTurn={"parts": [{"inlineData": {"data": pcm}}]}, outputTranscription={"text": "Açtım."})
    s, _logs = session(ScriptWS([answer, sc(turnComplete=True), *words("bir de ışığı kapat"), {"goAway": {}}]), live_idle=5)
    told = []
    s.announce = told.append
    s.converse("YouTube'u aç", queue.Queue(), threading.Event())
    assert len(told) == 1 and "Say it again" in told[0]


def test_silence_after_her_yes_is_no_lost_request():
    s, _logs = session(ScriptWS([]), live_idle=0.1)
    s.ANSWER_WAIT = 0.2
    s.converse("", queue.Queue(), threading.Event())  # opened after "Evet?", and nobody said anything


def test_a_tv_does_not_keep_the_conversation_open():
    s, logs = session(ScriptWS([sc(outputTranscription={"text": "Açtım."}), sc(turnComplete=True)]), live_idle=0.3)
    s.gated, s.quiet_for, s.ROOM = True, lambda: 0.0, 0.8
    frames: queue.Queue = queue.Queue()
    over = threading.Event()

    def tv():
        while not over.is_set():
            frames.put(LOUD)
            time.sleep(0.03)

    threading.Thread(target=tv, daemon=True).start()
    t0 = time.monotonic()
    try:
        s.converse("YouTube'u aç", frames, threading.Event())
    finally:
        over.set()
    assert 0.7 < time.monotonic() - t0 < 5 and any("nothing for ALICE" in m for m in logs)


def sentence_without_an_end(s, ws=None, answer_after=None):
    """Somebody speaks and never pauses. `answer_after` s the service answers."""
    s.gated, s.quiet_for, s.ROOM = True, lambda: 0.0, 0.3
    frames, over = queue.Queue(), threading.Event()

    def speak():
        t0 = time.monotonic()
        while not over.is_set():
            frames.put(LOUD)
            if answer_after is not None and time.monotonic() - t0 > answer_after:
                for m in [sc(outputTranscription={"text": "Tamam."}), sc(turnComplete=True)]:
                    ws.inbox.put(m)
                return
            time.sleep(0.03)

    threading.Thread(target=speak, daemon=True).start()
    told = []
    s.announce = told.append
    try:
        s.converse("", frames, threading.Event(), first_audio=LOUD * 10)
    finally:
        over.set()
    return told


def test_a_long_request_is_heard_to_its_end():
    """More than ROOM seconds without a pause, right after "Hey Alice": the conversation was closed without a word."""
    ws = ScriptWS([], late=True)
    s, _ = session(ws, live_idle=0.3)
    said = []
    s._flush_log = lambda state, ui: said.extend(state["said"])
    assert not sentence_without_an_end(s, ws, answer_after=1.0) and "Tamam." in said


@pytest.mark.parametrize("pieces, told", [(("Hey Alice bana", " bir şey"), 1), ((), 0)])
def test_talk_without_an_end_is_over_some_time_and_not_silently(pieces, told):
    s, logs = session(ScriptWS(words(*pieces)), live_idle=0.3)
    s.LONGEST = 1.0
    t0 = time.monotonic()
    assert [("without a pause" in t) for t in sentence_without_an_end(s)] == [True] * told
    assert 0.9 < time.monotonic() - t0 < 5 and any("nothing for ALICE" in m for m in logs)


# ------------------------------------------------------------------ the same with ChatGPT's voice
def chatgpt(*events):
    """The events come as given; a number waits so many seconds. (session, stopped the work, s from the last event to the end)"""
    from tests.test_live_chatgpt import FakeWS, make_session

    class WS(FakeWS):
        last = 0.0

        def recv(self, timeout=None):
            if self.events and isinstance(self.events[0], float):
                time.sleep(self.events.pop(0))
            if self.events:
                self.last = time.monotonic()
            return super().recv(timeout)

    ws, stops = WS([{"type": "session.created"}, *events]), []
    s = make_session(live_idle=0.6)
    s._connect, s._secret = (lambda url, secret: ws), (lambda: "k")
    s.agent.stop = lambda: stops.append(1)
    s.converse("", queue.Queue(), threading.Event(), first_audio=LOUD)
    return s, bool(stops), time.monotonic() - ws.last


def written(text):
    return {"type": "conversation.item.input_audio_transcription.completed", "transcript": text}


SPEAKS, STOPS = {"type": "input_audio_buffer.speech_started"}, {"type": "input_audio_buffer.speech_stopped"}


@pytest.mark.parametrize("text", ["Dur, onu değil ötekini aç", "Teşekkürler, şimdi Spotify'ı aç", "Boşver, müziği aç", "Dur. Onu değil, ötekini aç."])
def test_with_chatgpt_a_request_that_begins_with_stop_is_a_request(text):
    s, stopped, _ = chatgpt(written(text))
    assert not s.hushed and not stopped


@pytest.mark.parametrize("text, stops", [("Dur", True), ("Dur ya, bekle.", True), ("Sus bir dakika", True), ("Tamam, teşekkürler.", False)])
def test_with_chatgpt_stop_alone_stops_at_once(text, stops):
    s, stopped, took = chatgpt(SPEAKS, STOPS, written(text))
    assert s.hushed and stopped is stops and took < 0.5


def test_with_chatgpt_a_breath_after_stop_may_be_followed_by_what_they_want():
    s, stopped, _ = chatgpt(SPEAKS, STOPS, SPEAKS, written("Dur."), 0.3, STOPS, written("Onu değil, ötekini aç."))
    assert not s.hushed and not stopped
    from alice.voice.live_chatgpt import RealtimeSession

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(RealtimeSession, "STOP_LONGEST", 0.4)  # nothing follows: a TV, or they talk to somebody
        s, stopped, _ = chatgpt(SPEAKS, STOPS, SPEAKS, written("Dur."))
    assert s.hushed and stopped


# ------------------------------------------------------------------ the assistant around it
@pytest.fixture
def log(monkeypatch):
    lines: list[str] = []
    monkeypatch.setattr(A, "voice_log", lines.append)
    return lines


class Broken(FakeLive):
    """A conversation that opens and gives no answer."""

    def __init__(self, error):
        super().__init__()
        self.error, self.asked = error, 0

    def converse(self, *a, **kw):
        self.asked += 1
        raise self.error


def test_a_sentence_live_lost_goes_the_other_way_and_live_is_tried_again(log):
    live = Broken(NoAnswer("received 1011"))
    va, agent, _sp = make(live=live, stt=NS(transcribe=lambda audio: "Alice YouTube'u aç"), live_text_min=None)
    va._jobs.put(Audio(LOUD * 50, 16000))
    assert wait_for(lambda: agent.turns) and "YouTube'u aç" in agent.turns[0]
    assert va._live_ready()  # one dropped connection is no reason to leave live for five minutes
    va._jobs.put(Audio(LOUD * 50, 16000))
    assert wait_for(lambda: len(agent.turns) == 2) and not va._live_ready()  # two in a row are


def test_thanks_leaves_her_awake_for_the_result(log, monkeypatch):
    from alice.voice import floor

    told = []
    monkeypatch.setattr(floor, "stop_all", told.append)
    va, agent, sp = make(stt=None)
    va._hush("Tamam, teşekkürler", goodbye=True)
    assert not va.muted and va.armed_until == 0 and told == []
    va._announce("Fatura indirildi.")
    assert "Fatura indirildi." in str(sp.said)
    va._hush("dur")
    assert va.muted and told


class Script:
    """A microphone that plays (loud?, frames) and then stops the assistant. Each frame carries its number."""

    def __init__(self, va, plan, at=None):
        self.va, self.at, self.n = va, at or {}, 0
        self.plan = [loud for loud, n in plan for _ in range(n)]

    def read(self):
        if self.n in self.at:
            self.at[self.n]()
        if self.n >= len(self.plan):
            self.va.stop_event.set()
            return NONE
        self.n += 1
        return bytes([self.n % 256, 0x20 if self.plan[self.n - 1] else 0]) * 480


def test_what_was_being_said_when_live_opens_goes_to_it(monkeypatch, log):
    monkeypatch.setattr(A, "utterances", listen.utterances)
    va, _agent, _sp = make(live=FakeLive(), live_gate=False, stt=None)
    va.vad = NS(boost=1.0, is_speech=lambda frame, rate=16000: frame[1] != 0)
    va.echo = NS(sure=False, heard=lambda frame: True)
    va._utter_q = queue.Queue()
    live_q: queue.Queue = queue.Queue()

    def opens():
        va._live_q_at = time.monotonic()
        va._live_q = live_q

    # 20 frames of "YouTube'u" have been said when the wake check of "Hey Alice" is done
    va._listen(Script(va, [(True, 20), (False, 25), (True, 40)], {65: opens}), None, None)
    first = va._utter_q.get_nowait()[0]
    got = [f for f in live_q.queue if f[1]]
    assert len(got) == 40 and got[0][0] == 46 and va._utter_q.empty() and first.seconds < 1.2


def test_a_whole_sentence_said_during_the_wake_check_goes_to_it_too(log):
    va, _agent, _sp = make(live=FakeLive(), stt=None)
    va._live_q = q = queue.Queue()
    va._utter_q.put((Audio(LOUD * 30, 16000), False, None, False, time.monotonic()))
    assert wait_for(lambda: q.qsize() == 30)


def test_push_to_talk_speaks_into_the_open_conversation(log):
    live = FakeLive()
    waits = []
    live.wait_for_user = waits.append
    va, agent, _sp = make(live=live, stt=None, agent=StopAgent())
    va._live_q = q = queue.Queue()
    va._ptt_in_live(NS(record=lambda mic: Audio(LOUD * 10, 16000)), None)
    assert q.qsize() > 30 and sum(any(f) for f in q.queue) == 10  # the words, and the quiet that ends them
    assert agent.stops == 0  # and no step is refused as stopped
    assert waits[0] > 10 and waits[-1] == va.WAITS


def test_a_tv_stops_her_voice_for_a_moment_and_no_longer(monkeypatch, log):
    from tests.test_voice_cut_in import cutting

    va, live, hear, lines = cutting(monkeypatch)
    hear(True, 300)  # 9 s
    held = [w for w in live.waits if w]
    assert 0 in live.waits and len(held) * 0.03 < 3.5 and any("ALICE does too" in m for m in lines)
    live.playing = False
    hear(True, 1)
    live.playing, live.waits[:] = True, []
    hear(True, 3)
    assert va.WAITS in live.waits  # her next answer: again, a moment


def test_a_noise_gate_is_not_a_muted_microphone(log):
    va, _agent, sp = make(stt=None)
    assert not va._mic_health(LOUD)
    va._mic_silent_since = va._mic_retry = time.monotonic() - 20
    assert va._mic_health(NONE) is False and sp.said == []  # neither told nor opened again
    va._mic_retry = time.monotonic() - va.MIC_REOPEN - 1
    assert va._mic_health(NONE) is True  # headphones that slept and woke give zeros too

    va, _agent, sp = make(stt=None)
    va._mic_health(NONE)
    va._mic_silent_since = time.monotonic() - 20
    va._mic_health(NONE)
    assert "No sound is coming" in str(sp.said)


def test_what_goes_wrong_reaches_the_user(log):
    told, shown = [], []
    va, _agent, _sp = make(stt=None, emit=shown.append, on_trouble=told.append)
    va.emit("heard: merhaba")
    va._trouble("could not open the microphone")
    assert told == ["could not open the microphone"] and len(shown) == 2


# ------------------------------------------------------------------ ChatGPT Realtime
def realtime(events):
    from tests.test_live_chatgpt import FakeWS, make_session

    s = make_session()
    ws = FakeWS(events)
    s._connect = lambda *a, **k: ws
    s._secret = lambda: "k"
    return s


DROP = {"type": "error", "error": {"code": "session_expired", "message": "expired"}}


def test_realtime_does_not_do_the_first_request_again():
    s = realtime([{"type": "session.created"},
                  {"type": "response.output_audio_transcript.done", "transcript": "Alarmı kurdum."},
                  {"type": "conversation.item.input_audio_transcription.completed", "item_id": "2", "transcript": "ışığı kapat"}, DROP])
    told = []
    s.announce = told.append
    s.converse("alarmı 7'ye kur", queue.Queue(), threading.Event())
    assert len(told) == 1


def test_realtime_still_gives_the_first_one_back():
    from alice.voice.live import LiveError

    with pytest.raises(LiveError):
        realtime([{"type": "session.created"}, DROP]).converse("alarmı 7'ye kur", queue.Queue(), threading.Event())


def test_a_proxy_that_says_nothing_is_down():
    from alice.voice.live import ProxyDown

    with pytest.raises(ProxyDown):
        realtime([]).converse("merhaba", queue.Queue(), threading.Event())


def test_realtime_and_a_volume_request():
    from alice.voice.live_chatgpt import RealtimeSession

    assert not RealtimeSession._is_hush("Şarkıyı aç, sesini kıs.") and RealtimeSession._is_hush("Sesini kıs.")
    assert RealtimeSession._is_hush("Sus ya, sus ya.")
