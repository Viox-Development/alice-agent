"""One Gemini Live conversation over several connections (#1604): when the next one is opened, what is kept meanwhile, and
what happens when it can't be. The service is scripted."""

from __future__ import annotations

import base64
import json
import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.tools.base import ToolResult
from alice.voice import renew
from alice.voice.live import LiveSession
from alice.voice.renew import Renewing

LOUD, HUSH = b"\0\x20" * 1600, b"\0\0" * 1600


class Service:
    """`on(msg, self)` answers what is sent, the setup included."""

    def __init__(self, on=lambda m, s: None):
        self.on, self.sent, self.inbox, self.closed = on, [], queue.Queue(), False

    def send(self, raw):
        if self.closed:
            raise ConnectionError("closed")
        m = json.loads(raw)
        self.sent.append(m)
        if "setup" in m:
            self.say({"setupComplete": {}})
        self.on(m, self)

    def say(self, *msgs):
        for m in msgs:
            self.inbox.put(m)

    def recv(self, timeout=None):
        try:
            got = self.inbox.get(timeout=5 if timeout is None else max(0.001, timeout))
        except queue.Empty:
            raise TimeoutError from None
        if isinstance(got, Exception):
            raise got
        return json.dumps(got)

    def close(self):
        self.closed = True


def handle(name="h1", ok=True):
    return {"sessionResumptionUpdate": {"newHandle": name, "resumable": ok}}


def bye(left="30s"):
    return {"goAway": {"timeLeft": left}}


def sound(pcm):
    return json.dumps({"realtimeInput": {"audio": {"data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000"}}})


def until(what, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if what():
            return
        time.sleep(0.01)
    raise AssertionError("it did not happen")


class Clock:
    """`Renewing`'s clock: it stands still until the test moves it, so a runner that wakes late can't pass for quiet."""

    def __init__(self):
        self.t = 100.0

    def monotonic(self):
        return self.t

    def go(self, s):
        self.t += s


@pytest.fixture
def line(monkeypatch):
    monkeypatch.setattr(renew, "CALM", 0.15)
    monkeypatch.setattr(renew, "LOOK", 0.02)
    clock = Clock()
    monkeypatch.setattr(renew, "time", NS(monotonic=clock.monotonic))
    old, new, asked, got = Service(), Service(), [], []

    def reopen(h, leave):
        asked.append(h)
        if isinstance(new.on, OSError):
            raise new.on
        leave()
        assert old.closed, "the service has one connection for a session"
        if isinstance(new.on, Exception):
            raise new.on
        return new

    r = Renewing(old, reopen)
    looks = []
    now = r._now
    r._now = lambda: looks.append(clock.t) or now()  # a look for a quiet moment, made while a goodbye waits

    def looked():
        """Wait until it has looked again, or has nothing left to look for: whatever the test did before is seen by then."""
        n = len(looks)
        until(lambda: len(looks) >= n + 2 or (r._away is None and asked))

    def read():
        try:
            while True:
                try:
                    got.append(json.loads(r.recv(timeout=0.05)))
                except TimeoutError:
                    pass  # nothing came: listen on
        except Exception:  # noqa: BLE001 - the end of the test
            pass

    threading.Thread(target=read, daemon=True).start()
    yield NS(r=r, old=old, new=new, asked=asked, got=got, clock=clock, looked=looked)
    old.say(ConnectionError("end"))
    new.say(ConnectionError("end"))


def test_an_idle_connection_is_renewed_and_nobody_hears_of_it(line):
    line.old.say(handle("h1"), handle("h2"), bye())
    until(lambda: line.r.ws is line.new)
    until(lambda: line.old.closed)
    line.r.send(sound(HUSH))
    assert line.asked == ["h2"] and len(line.new.sent) == 1 and not line.got


def test_nobody_is_cut_off_in_the_middle_of_a_sentence(line):
    line.old.say(handle())
    line.r.send(sound(LOUD))
    line.old.say(bye())
    line.looked()
    for _ in range(10):  # a word every 30 ms, and a look for a quiet moment between every two
        line.clock.go(0.03)
        line.r.send(sound(LOUD))
        line.looked()
    assert not line.asked and len(line.old.sent) == 11
    line.clock.go(renew.CALM - 0.01)
    line.looked()
    assert not line.asked  # a pause shorter than CALM is still the same sentence
    line.clock.go(0.02)
    until(lambda: line.asked)


def test_a_step_and_its_answer_come_first(line):
    line.old.say(handle(), {"toolCall": {"functionCalls": [{"id": "c1", "name": "reflex"}]}}, bye())
    line.looked()
    assert not line.asked
    line.r.send(json.dumps({"toolResponse": {"functionResponses": [{"id": "c1", "name": "reflex", "response": {}}]}}))
    line.looked()
    assert not line.asked and line.old.sent  # answered once, there
    line.old.say({"serverContent": {"turnComplete": True}})
    until(lambda: line.r.ws is line.new)
    assert not line.new.sent and [next(iter(m)) for m in line.got] == ["toolCall", "serverContent"]


def test_what_is_said_while_it_opens_is_sent_afterwards(line):
    started, go = threading.Event(), threading.Event()
    reopen = line.r._reopen
    line.r._reopen = lambda h, leave: (started.set(), go.wait(3), reopen(h, leave))[2]
    line.old.say(handle(), bye())
    assert started.wait(3)
    t = threading.Thread(target=line.r.send, args=(sound(LOUD),))
    t.start()
    time.sleep(0.1)
    assert not line.old.sent and not line.new.sent
    go.set()
    t.join(3)
    assert len(line.new.sent) == 1 and not line.old.sent


def test_when_it_cannot_be_renewed_the_goodbye_is_passed_on(line):
    line.new.on = OSError("no network")
    line.old.say(handle(), bye("1.5s"))  # taken as 2 s
    until(lambda: line.asked)
    line.clock.go(0.9)
    line.looked()
    assert not line.got  # the old connection still works for a moment
    line.clock.go(0.2)
    until(lambda: line.got)
    assert "goAway" in line.got[0] and line.asked == ["h1"] and line.r.ws is line.old


def test_refused_after_the_old_one_is_gone_it_is_told_at_once(line):
    line.new.on = ValueError("no such session")
    line.old.say(handle(), bye("50s"))
    until(lambda: line.got)  # the clock stands still: at once
    assert "goAway" in line.got[0] and line.old.closed and line.asked == ["h1"]


def test_a_session_the_service_has_not_let_go_yet_is_asked_for_again(monkeypatch):
    """A user's log of 23 December 2026: 1008, already connected to an existing client. Every renewal ended there."""
    monkeypatch.setattr(LiveSession, "LET_GO", (0.01, 0.01, 0.01))
    old, made = Service(), []

    def connect(url, **k):
        def on(m, s):
            if "setup" in m and (not old.closed or len(made) < 3):
                s.inbox = queue.Queue()
                s.say(ConnectionError("received 1008 (policy violation) BidiGenerateContent session is already connected to an existing client"))
        made.append(Service(on))
        return made[-1]

    r = Renewing(old, LiveSession._reopener(connect, "wss://x", {"model": "m"}))
    old.say(handle("h7"), bye())
    with pytest.raises(TimeoutError):
        r.recv(timeout=1.5)
    assert r.ws is made[2] and len(made) == 3 and made[2].sent[0]["setup"]["sessionResumption"] == {"handle": "h7"}
    assert old.closed and made[0].closed and made[1].closed and not made[2].closed


def test_without_a_handle_the_goodbye_is_passed_on_at_once(line):
    line.old.say(bye())
    until(lambda: line.got, 1)
    assert not line.asked


def test_a_session_that_never_rests_is_renewed_before_it_is_cut(line, monkeypatch):
    monkeypatch.setattr(renew, "MARGIN", 1.0)
    line.old.say(handle(), {"serverContent": {"inputTranscription": {"text": "x"}}}, bye("2.3s"))
    line.looked()
    line.clock.go(1.25)
    line.looked()
    assert line.r.ws is line.old and not line.asked  # an answer is coming, and there is still time
    line.clock.go(0.1)
    until(lambda: line.r.ws is line.new)
    assert len(line.got) == 1 and "goAway" not in line.got[0]


def test_hey_alice_goes_on_over_the_next_connection(monkeypatch):
    """The ordinary Gemini session, which used to end here."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-0000")
    monkeypatch.setattr(renew, "CALM", 0.1)
    made = []

    def on(m, w):
        first = w is made[0]
        if "setup" in m and first:
            w.say(handle("abc"))
        elif "clientContent" in m and first:
            w.say({"serverContent": {"outputTranscription": {"text": "Merhaba."}, "turnComplete": True}}, bye())
        elif "realtimeInput" in m and not first and len(w.sent) == 2:
            w.say({"serverContent": {"inputTranscription": {"text": "devam"}}},
                  {"serverContent": {"outputTranscription": {"text": "Buradayım."}, "turnComplete": True}})

    def connect(*a, **k):
        made.append(Service(on))
        return made[-1]

    log = []
    agent = NS(messages=[{"role": "system", "content": "s"}], ctx=NS(state={}, config=None), ui=None, tools={},
               tool_specs=lambda: [], _enable_groups_for=lambda **k: None, _execute_calls=lambda c: [ToolResult("x")])
    out = NS(playing=False, dead=None, underruns=0, played=0, put=lambda p: None, clear=lambda: None, close=lambda: None)
    s = LiveSession(NS(data={"voice": {"live_fillers": False}, "providers": {}}), agent, log=log.append, connect=connect, out_factory=lambda: out)
    s.idle = 0.6
    frames: queue.Queue[bytes] = queue.Queue()
    threading.Thread(target=lambda: (until(lambda: len(made) == 2), [frames.put(LOUD) for _ in range(3)]), daemon=True).start()
    s.converse("merhaba", frames, threading.Event())
    assert made[0].sent[0]["setup"]["sessionResumption"] == {} and made[1].sent[0]["setup"]["sessionResumption"] == {"handle": "abc"}
    assert len(made) == 2 and not any("clientContent" in m for m in made[1].sent)  # nothing is said again
    assert [r for _, _, r in s._history] == ["Merhaba.", "Buradayım."] or "Buradayım." in " ".join(log)


def test_a_model_that_refuses_the_field_is_opened_without_it(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-0000")
    monkeypatch.setattr(LiveSession, "_no_resume", set())
    made = []

    class Picky(Service):
        def send(self, raw):
            m = json.loads(raw)
            self.sent.append(m)
            self.say({"error": {"message": "Unknown name sessionResumption"}} if "sessionResumption" in m["setup"] else {"setupComplete": {}})

    agent = NS(messages=[{"role": "system", "content": "s"}], ctx=NS(state={}, config=None), ui=None, tools={}, tool_specs=lambda: [])
    s = LiveSession(NS(data={"voice": {}, "providers": {}}), agent, connect=lambda *a, **k: made.append(Picky()) or made[-1])
    s._open()
    assert len(made) == 2 and made[0].closed and len(s._no_resume) == 1
