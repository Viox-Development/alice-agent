"""The user speaks while ALICE does (#1635): she is quiet at once, goes on if it was nothing, and doesn't take her own voice
from the speakers for the user's."""

from __future__ import annotations

import queue
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS

import pytest

from alice.voice import assistant as A
from alice.voice.audio import Audio, Player
from alice.voice.listen import SpeechGate
from alice.voice.live import AudioOut
from alice.voice.one_model_bar import Ear
from tests.test_live import FakeWS
from tests.test_voice import wait_for
from tests.test_voice_assistant_paths import FakeLive, make

VOICE = Path(__file__).parent / "fixtures" / "voice"
LOUD, NONE = b"\x05\x00" * 480, b"\0\0" * 480


# ------------------------------------------------------------------ whose voice it is
def _clip(np, name):
    return np.frombuffer(Audio.load(VOICE / f"{name}.wav").pcm, dtype="<i2").astype("float32") / 32768


def _listen(np, echo_db, user_at=None, seed=0):
    """ALICE speaks for 13 s over speakers `echo_db` louder or quieter than the user (None: headphones), in a room. Which
    frames have somebody else in them, as (time, said so)."""
    from alice.voice.echo import Echo

    her = np.concatenate([_clip(np, n) for n in ("aksam-mac", "alisveris", "otur-cabuk", "hey-alice-oyun", "alice-e-soyle", "ispanyolca")])
    rng = np.random.default_rng(seed)
    room = rng.normal(size=4800) * 10 ** (-3 * np.arange(4800) / 4800)
    room[0] = 3
    mic = rng.normal(size=len(her) + 16000) * 1e-3
    if echo_db is not None:
        back = np.convolve(her, room / np.sqrt((room ** 2).sum())) * 10 ** (echo_db / 20)
        mic[3200:3200 + len(her)] += back[:len(her)]
    if user_at is not None:
        word = _clip(np, "alice-sus")[4800:]
        mic[int(user_at * 16000):][:len(word)] += word
    now = [0.0]
    echo = Echo(clock=lambda: 100 + now[0])
    out, played = [], 0
    her_pcm, mic_pcm = ((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes() for x in (her, mic))
    for f in range(len(mic_pcm) // 960):
        now[0] = f * 0.03
        while played * 1600 < len(her_pcm) and played * 0.05 <= now[0] + 0.15:  # the device is given 0.15 s ahead
            echo.played(her_pcm[played * 1600:(played + 1) * 1600], 16000)
            played += 1
        now[0] += 0.03
        frame = mic_pcm[f * 960:(f + 1) * 960]
        loud = max(abs(x) for x in np.frombuffer(frame, dtype="<i2").tolist()) > 600
        said = echo.heard(frame)
        out.append((now[0], echo.sure and said and loud))
    return out, echo


def _runs(rows, need=5):
    """When somebody had been speaking for `need` frames in a row."""
    n, out = 0, []
    for t, yes in rows:
        n = n + 1 if yes else 0
        if n == need:
            out.append(round(t, 2))
    return out


@pytest.mark.parametrize("echo_db", [-3, -10, -18, -28])
def test_her_own_voice_from_the_speakers_is_not_the_users(echo_db):
    np = pytest.importorskip("numpy")
    rows, echo = _listen(np, echo_db)
    assert echo.sure and echo.present and _runs([r for r in rows if r[0] < 13]) == []


@pytest.mark.parametrize("echo_db", [None, -10, -18, -28])
def test_the_user_is_heard_over_her_voice_within_a_quarter_of_a_second(echo_db):
    np = pytest.importorskip("numpy")
    rows, echo = _listen(np, echo_db, user_at=6.0)
    runs = [t for t in _runs(rows) if t < 7.5]
    assert runs and 6.0 < runs[0] <= 6.25, runs
    assert echo.present is (echo_db is not None)


def test_nothing_is_said_about_the_voice_before_enough_was_heard():
    np = pytest.importorskip("numpy")
    from alice.voice.echo import Echo

    echo = Echo()
    assert echo.heard(LOUD) and not echo.sure and not echo.playing
    echo.played(b"\x10\x27" * 2400, 24000)
    assert echo.playing and echo.heard(LOUD) and not echo.sure
    echo.cut()  # the player dropped it: nothing of it will be heard
    assert not (echo._ref_k > int(time.monotonic() / 0.01) + 1).any() and np


# ------------------------------------------------------------------ the players
class Device:
    """A sound device with a buffer of `latency` seconds that plays as fast as it is given."""

    def __init__(self, latency=0.0):
        self.latency, self.data, self.dropped, self.started = latency, bytearray(), 0, 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def write(self, data):
        self.data += data
        time.sleep(0.002)
        return False

    def abort(self):
        self.dropped += 1

    def start(self):
        self.started += 1


def device(monkeypatch, **kw):
    dev, sd = Device(**kw), ModuleType("sounddevice")
    sd.RawOutputStream, sd.stop = lambda **k: dev, lambda: None
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    return dev


SOUND = b"".join(i.to_bytes(2, "little") for i in range(1, 24000))  # every sample its own


def test_the_live_player_waits_and_goes_on_where_it_stopped(monkeypatch):
    dev, tapped, cut = device(monkeypatch), [], []
    out = AudioOut()
    out.tap, out.on_cut = lambda pcm, rate: tapped.append((len(pcm), rate)), lambda: cut.append(1)
    assert out.hold(5) is False  # she says nothing: the next answer must not wait
    out.put(SOUND)
    assert wait_for(lambda: len(dev.data) > 4000) and out.hold(5) is True
    assert wait_for(lambda: dev.dropped == 1)  # silent now, not when its buffer has run out
    n = len(dev.data)
    time.sleep(0.05)
    assert len(dev.data) == n < len(SOUND) and out.playing and out.held
    out.hold(0)
    assert wait_for(lambda: not out.held and bytes(dev.data) == SOUND)
    assert cut == [1] and dev.started == 1 and tapped[0] == (2400, 24000) and sum(t[0] for t in tapped) == len(SOUND)
    out.close()


def test_what_the_device_had_not_played_is_said_again(monkeypatch):
    dev = device(monkeypatch, latency=0.1)
    out = AudioOut()
    out.put(SOUND)
    assert wait_for(lambda: len(dev.data) > 14400) and out.hold(0.05)
    assert wait_for(lambda: len(dev.data) >= len(SOUND) + 4000)
    out.close()
    assert dev.data.endswith(SOUND[-2000:]) and len(dev.data) <= len(SOUND) + 4800  # 0.1 s of it twice, no more


def test_an_interruption_drops_what_the_device_has(monkeypatch):
    dev = device(monkeypatch)
    out = AudioOut()
    out.put(SOUND)
    assert wait_for(lambda: len(dev.data) > 4000) and out.hold(5)
    out.clear()
    assert wait_for(lambda: not out.playing) and not out.held and dev.dropped >= 1 and len(dev.data) < len(SOUND)
    out.put(SOUND[:9600])  # the next answer is not held
    n = len(dev.data)
    assert wait_for(lambda: len(dev.data) == n + 9600)
    out.close()


def test_the_classic_player_waits_too(monkeypatch):
    dev = device(monkeypatch)
    p, done = Player(), []
    t = threading.Thread(target=lambda: done.append(p.play(Audio(SOUND, 24000))))
    t.start()
    assert wait_for(lambda: len(dev.data) > 4000) and p.hold(5)
    assert wait_for(lambda: dev.dropped == 1)
    n = len(dev.data)
    time.sleep(0.05)
    assert len(dev.data) == n and not done
    p.hold(0)
    t.join(5)
    assert done == [True] and bytes(dev.data) == SOUND
    p.backend = "winsound"
    assert p.hold(1) is False


# ------------------------------------------------------------------ the filter in front of a live conversation
class Says:
    """A speech detector and an echo detector that follow a script."""

    def __init__(self):
        self.speech, self.other, self.sure, self.boost = False, True, True, 1.0

    def is_speech(self, frame, rate=16000):
        return self.speech

    def heard(self, frame):
        return self.other


def gate(**kw):
    says = Says()
    g = SpeechGate(says)
    g.echo, g.over = says, True
    for k, v in kw.items():
        setattr(g, k, v)
    return g, says


def feed(g, n, frame=LOUD):
    return [f for _ in range(n) for f in g.feed(frame)]


def test_her_own_voice_never_opens_the_filter():
    g, says = gate()
    says.speech, says.other = True, False
    assert not any(any(f) for f in feed(g, 40)) and not g.starting
    says.other = True
    feed(g, 4)
    assert not g.starting
    feed(g, 1)
    assert g.starting and not g.confirmed  # 0.15 s: she waits; what it is comes later
    feed(g, 3)
    assert g.confirmed


def test_a_voice_heard_before_the_echo_was_known_does_not_count():
    g, says = gate()
    says.speech, says.sure = True, False
    feed(g, 20)
    assert g.open_left and not g.starting and not g.confirmed  # as before: anything that sounds like speech
    says.sure = True
    feed(g, 4)
    assert not g.starting and not g.open_left


def test_a_word_too_short_for_a_voiceprint_goes_through_and_a_sentence_is_checked():
    asked = []
    g, says = gate(short_ok=True, verify=lambda pcm: asked.append(pcm) or False)
    says.speech = True
    assert not any(any(f) for f in feed(g, 10))
    says.speech = False
    assert any(any(f) for f in feed(g, 6)) and g.confirmed and not asked  # "dur": 0.3 s, there 0.2 s after it
    assert g.word() is not None and g.word() is None
    feed(g, 40, NONE)
    says.speech = True
    assert not any(any(f) for f in feed(g, 40)) and asked and g.refused  # somebody else's sentence


def test_a_sentence_is_no_word():
    g, says = gate()
    says.speech = True
    feed(g, 60)
    says.speech = False
    feed(g, 8)
    assert g.word() is None


# ------------------------------------------------------------------ "Hey Alice"
class Talking(FakeLive):
    barge_ok = None

    def __init__(self):
        super().__init__()
        self.playing, self.waits, self.hushed = True, [], False

    def wait_for_user(self, seconds):
        self.waits.append(seconds)
        return self.playing

    def hush(self, words=""):
        self.hushed = True


def cutting(monkeypatch, stt=None, **kw):
    log = []
    monkeypatch.setattr(A, "voice_log", log.append)
    live = Talking()
    va, _agent, _sp = make(live=live, stt=stt, **kw)
    says = Says()
    va.echo = va.live_gate.echo = says
    va.live_gate.vad = says
    va._live_q = queue.Queue()

    def hear(speech, n):
        says.speech = speech
        for _ in range(n):
            va._tune_live_gate()
            va.live_gate.feed(LOUD if speech else NONE)
            va._cut_in()

    return va, live, hear, log


def test_she_waits_after_the_first_syllable_and_says_so_once(monkeypatch):
    va, live, hear, log = cutting(monkeypatch)
    hear(True, 4)
    assert live.waits == []
    hear(True, 20)
    assert set(live.waits) == {va.WAITS} and [m for m in log if "quiet 150 ms after it began" in m] and len(log) == 1
    assert live.barge_ok() is True  # ChatGPT's session takes the voice without an enrolled voiceprint


def test_she_goes_on_when_it_was_somebody_else(monkeypatch):
    voiceprint = NS(active=True, usable=lambda: True, check=lambda pcm, rate: False)
    va, live, hear, log = cutting(monkeypatch, speaker_gate=voiceprint)
    hear(True, 40)
    assert 0 in live.waits and any("goes on" in m for m in log)


def test_friends_on_discord_do_not_make_her_stutter(monkeypatch):
    va, live, hear, _ = cutting(monkeypatch, social=lambda: "discord")
    hear(True, 20)
    assert live.waits == []


def test_barge_in_can_be_turned_off(monkeypatch):
    va, live, hear, _ = cutting(monkeypatch, barge_in=False)
    hear(True, 20)
    assert live.waits == []


@pytest.mark.parametrize("text, hushed", [("Dur.", True), ("Alice sus", True), ("Hı hı.", False), ("", False)])
def test_dur_is_understood_here_without_the_service(monkeypatch, text, hushed):
    asked = []
    ear = NS(transcribe=lambda audio: asked.append(audio.seconds) or (text, -0.3))
    va, live, hear, _ = cutting(monkeypatch, stt=NS(wake_gate=ear))
    hear(True, 10)
    hear(False, 8)
    assert wait_for(lambda: asked) and asked[0] < 1.2
    assert wait_for(lambda: live.hushed, 0.4) is hushed  # as long as "Dur, onu değil ötekini aç" needs to go on


def test_a_dur_that_goes_on_is_left_to_the_service(monkeypatch):
    ear = NS(transcribe=lambda audio: ("Dur", -0.3))
    va, live, hear, _ = cutting(monkeypatch, stt=NS(wake_gate=ear))
    hear(True, 10)
    hear(False, 8)
    time.sleep(0.02)
    hear(True, 10)  # ", onu değil ötekini aç"
    assert not wait_for(lambda: live.hushed, 0.4)


def test_the_classic_path_goes_on_after_somebody_elses_sentence(monkeypatch):
    class Gate:
        active, last_score, last_note, last_embedding, threshold = True, 0.1, "", None, 0.5

        def usable(self):
            return True

        def check(self, pcm, rate):
            return False

    va, _agent, sp = make(speaker_gate=Gate(), stt=NS(transcribe=lambda audio: "tamam"))
    va.echo, held = Says(), []
    sp.hold = lambda s: held.append(s) or True
    sp.speaking = True
    va._on_speech_start()
    assert held == [va.JUDGED] and sp.said == []  # quiet at once, nothing lost
    va.handle_audio(Audio(LOUD * 40, 16000), direct=False)
    assert held == [va.JUDGED, 0] and "<stop>" not in sp.said
    Gate.last_score = 0.9
    va._on_speech_start()
    va.handle_audio(Audio(LOUD * 41, 16000), direct=False)
    assert "<stop>" in sp.said


# ------------------------------------------------------------------ the live sessions
def test_a_hush_ends_the_conversation_and_the_next_one_can_work_again(monkeypatch):
    from alice.voice.live import LiveSession

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    cancel, stopped = threading.Event(), []
    agent = NS(messages=[{"role": "system", "content": "s"}], ctx=NS(state={}), ui=None, cancel=cancel,
               stop=lambda: (stopped.append(1), cancel.set()), tool_specs=lambda: [])
    seen = []

    class Out:
        cleared = 0
        playing = False
        tap = on_cut = None

        def put(self, pcm):
            seen.append(pcm)

        def clear(self):
            self.cleared += 1

        def close(self):
            pass

    out = Out()
    s = LiveSession(NS(data={"voice": {"live_idle": 5, "live_models": ["m"]}}), agent, connect=lambda url, **k: FakeWS([]),
                    out_factory=lambda: out)
    s.names, s.screen, s.fillers_on = (lambda: []), "off", False
    s.echo = NS(played=lambda pcm, rate: None, cut=lambda: None)
    t = threading.Thread(target=lambda: s.converse("", queue.Queue(), threading.Event()), daemon=True)
    t.start()
    assert wait_for(lambda: s._out is out) and out.tap is s.echo.played
    began = time.monotonic()
    s.hush()
    t.join(3)
    assert not t.is_alive() and time.monotonic() - began < 2 and s.hushed and out.cleared and stopped == [1]
    # The flag of that stop stayed up, and every tool of the next conversations was refused as stopped.
    assert cancel.is_set()
    s._sound(Out())
    assert not cancel.is_set()


def test_a_running_step_waits_and_the_next_one_does_not():
    from alice.modes.interject import Interjection
    from alice.voice.live_chatgpt import RealtimeSession

    s = RealtimeSession.__new__(RealtimeSession)
    s.agent, s._out = NS(interjection=Interjection(lambda: [])), None
    assert s.wait_for_user(5) is False and s.agent.interjection.speaking
    s.wait_for_user(0)
    assert not s.agent.interjection.speaking
    s.wait_for_user(5)
    s._handle_calls([], lambda obj: None)  # what they said led to this one
    assert not s.agent.interjection.speaking


def test_dur_is_long_enough_for_the_service_when_the_filter_is_there():
    from alice.voice.live import LiveSession

    s = LiveSession.__new__(LiveSession)
    s.cfg, s.agent, s._history, s.history_minutes = NS(data={}), NS(messages=[{"content": "s"}], ctx=NS(state={}), tools={}), [], 1
    s.think, s.allowed_tools, s.voice, s.silence_ms, s.affective, s.proactive = False, None, "Kore", 500, False, False
    s.names, s.current_voice = (lambda: []), lambda: "Kore"
    for gated, ms in ((True, 200), (False, 400)):
        s.gated = gated
        hearing = s._setup("m")["setup"]["realtimeInputConfig"]["automaticActivityDetection"]
        assert hearing["prefixPaddingMs"] == ms


# ------------------------------------------------------------------ the bar's open microphone
def test_her_hands_wait_before_the_words_are_sent(monkeypatch):
    holds = []
    sess = NS(in_turn=True, usable=True, asleep=False, lost="", killed=False, leaving=False, sound=bytearray(),
              pause_hands=holds.append, hear=lambda pcm, speech=True: None, close=lambda: None)
    g, says = gate(over=False)
    sess.connect = lambda: None
    e = Ear(lambda: sess, lambda why: None, g)
    e.session = sess
    says.speech = True
    e.feed(b"\x05\x00" * 480 * 5)  # 0.15 s
    assert wait_for(lambda: holds == [e.BEGAN])
    says.speech = False
    e.feed(b"\x05\x00" * 480 * 40)
    assert wait_for(e._q.empty) and holds == [e.BEGAN]  # it runs out by itself when nothing more is said
    e.close()
