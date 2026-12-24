"""Playing in time (alice/tools/play.py): what is written becomes keys and clicks at the right moments, several at once, and
stops at once. scripts/play_check.py plays a real page's piano on Windows."""

from __future__ import annotations

import math
import threading
import time
from types import SimpleNamespace

import pytest

from alice.modes import drive
from alice.reflex.close_up import Region
from alice.safety.killswitch import global_kill_switch
from alice.tools import computer, going_on, hands, heard, play, stale
from alice.tools.base import ToolContext, ToolError
from alice.voice.live import declarations
from tests.conftest import make_config

SCREEN = Region(0, 0, 1000, 1000)


class Piano:
    """What goes down and up, and when."""

    class FailSafeException(Exception):
        pass

    def __init__(self):
        self.log: list[tuple[float, str, bool]] = []
        self.at = (0, 0)
        self.on_call = lambda what: None
        self.clock = time.perf_counter  # what the moment of a note is read from

    def note(self, what, down):
        self.log.append((self.clock(), what, down))
        self.on_call(what)

    def moveTo(self, x, y, _pause=True):
        self.at = (x, y)

    def mouseDown(self, button="left", _pause=True):
        self.note(self.at, True)

    def mouseUp(self, button="left", _pause=True):
        self.note(self.at, False)

    def starts(self):
        first = self.log[0][0]
        return [(round(t - first, 3), w) for t, w, d in self.log if d]


class Turns:
    """A clock that goes on only while everybody who uses it sleeps, and then jumps to the first of them to wake up. The tune's
    thread and the test take turns on it in the same order on every machine: what is checked is the beat that was meant, not
    how late a busy runner woke up from a sleep (#1798)."""

    STUCK = 10.0  # real s a sleeper waits for somebody who is awake but doesn't use the clock; then time goes on, and the test fails

    def __init__(self):
        self.t = 100.0
        self.stuck = 0
        self._turn = threading.Condition()
        self._users: dict[threading.Thread, float | None] = {}  # when each wakes up, None while it is awake

    def joins(self, thread):
        """Somebody who keeps time with it from now on, even before they start."""
        with self._turn:
            self._users.setdefault(thread, None)

    def now(self):
        with self._turn:
            self._users.setdefault(threading.current_thread(), None)
            return self.t

    def sleep(self, seconds):
        with self._turn:
            me = threading.current_thread()
            self._users[me] = wake = self.t + max(0.0, seconds)
            give_up = time.monotonic() + self.STUCK
            while self.t < wake:
                gone = [th for th in self._users if th.ident is not None and not th.is_alive()]
                for th in gone:
                    del self._users[th]
                if any(w is None for w in self._users.values()):
                    if time.monotonic() < give_up:
                        self._turn.wait(0.002)
                        continue
                    self.stuck += 1
                self.t = max(self.t, min(w for w in self._users.values() if w is not None))
                for th, w in self._users.items():
                    if w is not None and w <= self.t:
                        self._users[th] = None  # awake from here on, before anybody else's turn
                self._turn.notify_all()
                give_up = time.monotonic() + self.STUCK
            self._users[me] = None

    def spin(self, at):
        self.sleep(at - self.now())

    def wait(self, event, seconds):
        if not event.is_set():
            self.sleep(seconds)
        return event.is_set()


@pytest.fixture
def turns(desk, monkeypatch):
    """The tune and the test on one clock of their own."""
    clock = Turns()
    clock.now()  # the test itself
    begin = play.Tune.begin

    def joined(tune):  # from before its thread starts: the test's first sleep doesn't run ahead of it
        clock.joins(tune.thread)
        begin(tune)

    monkeypatch.setattr(play.Tune, "begin", joined)
    monkeypatch.setattr(play, "CLOCK", clock)
    desk.pg.clock = clock.now
    yield clock
    assert not clock.stuck, "somebody waited for something else than the clock: the beat depended on the machine again"


@pytest.fixture(autouse=True)
def keyboard(monkeypatch):
    keys = [*"abcdefghijklmnopqrstuvwxyz0123456789", "shift", "ctrl", "alt", "space", "enter", "escape", "esc"]
    monkeypatch.setattr(computer, "_pyautogui", lambda: SimpleNamespace(KEYBOARD_KEYS=keys))


@pytest.fixture
def desk(monkeypatch, tmp_path):
    pg = Piano()

    def key_down(name):
        pg.note(name, True)
        return lambda: pg.note(name, False)

    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "key_down", key_down)
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: False)
    monkeypatch.setattr(hands, "the_screen", lambda: (SCREEN, 1))
    monkeypatch.setattr(hands, "picture", lambda monitor: None)
    monkeypatch.setattr(hands, "under", lambda x, y: ("", ""))
    monkeypatch.setattr(stale, "front_window", lambda: 7)
    monkeypatch.setattr(drive, "_alices_window", lambda at=None: None)
    monkeypatch.setattr(heard.pc_sound, "speakers", lambda: (_ for _ in ()).throw(heard.pc_sound.NoSound("none")))
    global_kill_switch.reset()
    drive.monitor.reset()
    agent = SimpleNamespace(cancel=threading.Event(), ui=None)
    ctx = ToolContext(cwd=tmp_path, config=make_config({}), state={"agent": agent})
    yield SimpleNamespace(pg=pg, ctx=ctx, agent=agent, do=lambda **kw: play.Play().run(ctx, **kw).text)
    global_kill_switch.reset()
    drive.monitor.reset()


def score(*parts, places=None, keys=None, beat=0.5, times=1):
    known = play.Places(places, keys, SCREEN)
    return play.compose([play.read_part(p, n, known, SCREEN) for n, p in enumerate(parts, 1)], beat, times)


def downs(s):
    return [(round(e.at, 3), e.key or e.spot) for e in s.events if e.down]


def test_lengths_rests_chords_and_two_hands():
    s = score("a:1 s:0.5 -:0.5 d+g:1", "q:3")
    assert downs(s) == [(0, "a"), (0, "q"), (0.5, "s"), (1.0, "d"), (1.0, "g")] and s.seconds == 1.5
    ups = {e.key: round(e.at, 3) for e in s.events if not e.down}
    assert ups["q"] == pytest.approx(1.5 - play.LEGATO, abs=0.001) and ups["s"] < 0.75
    assert downs(score("a:1/2 b", times=2))[2:] == [(0.75, "a"), (1.0, "b")]
    assert downs(score("| a:1, s |"))[1] == (0.5, "s"), "bars and commas are only for the eye"


def test_the_same_key_twice_goes_up_between():
    s = [e for e in score("a:0.5 a:0.5 a:0.5", beat=0.2).events if e.key == "a"]
    assert [e.down for e in s] == [True, False] * 3
    assert all(b.at - a.at >= play.AGAIN - 1e-6 for a, b in zip(s[1::2], s[2::2]))
    crossed = [e for e in score("a:4", "-:1 a:1").events if e.key == "a"]  # two hands on one key: it is struck again
    assert [e.down for e in crossed] == [True, False, True, False]


def test_shift_is_down_only_for_its_own_notes():
    s = score("shift+2:1 3:1 shift+4+5:1")
    held, at = 0, {}
    for e in s.events:
        if e.key == "shift":
            held += 1 if e.down else -1
        elif e.down:
            at[e.key] = held > 0
    assert at == {"2": True, "3": False, "4": True, "5": True} and held == 0


def test_notes_by_name():
    s = score("C4 D4 C#4 Db4 B4 C5", places=["C4 = 700, 100", "C5 = 700, 800", "F#4: 500 450"])
    at = [spot for _t, spot in downs(s)]
    assert at == [(100, 700), (200, 700), (150, 500), (150, 500), (700, 700), (800, 700)]
    assert downs(score("C4 Eb4", keys=["C4 = a", "D#4 = w"])) == [(0, "a"), (0.5, "w")]
    assert downs(score("kick+hat:1", places={"kick": [500, 100], "hat": [500, 300]})) == [(0, (100, 500)), (0.02, (300, 500))]
    s = score("C4+C5", places=["C4 = 700, 100", "C5 = 700, 800"])  # one pointer: up before the next goes down
    assert [e.down for e in s.events] == [True, False, True, False]


@pytest.mark.parametrize("part, more, says", [
    ("a:x", {}, "no length"), ("C4", {}, "is a note"), ("banana", {}, "no key and no place"), ("-:4", {}, "no note"), ("escape", {}, "Esc"),
    ("C#4", {"places": ["C4 = 700, 100", "C5 = 700, 800"]}, "black key"), ("C9", {"places": ["C4 = 700, 100", "C5 = 700, 800"]}, "outside"),
    ("D4", {"keys": ["C4 = a"]}, "where is D4"), ("a:0", {}, "no length"), ("a", {"places": ["C4"]}, "not written as"), ("a:9999", {}, "at most")])
def test_what_can_not_be_played_is_said_before_the_first_note(part, more, says):
    with pytest.raises(ToolError, match=says):
        score(part, **more)


def test_it_keeps_the_beat(desk, turns):
    t = turns.now()
    text = desk.do(parts=["a:1 s:0.5 d:0.5 f+g:1", "q:3"], tempo=300)
    got = desk.pg.starts()
    assert desk.pg.log[0][0] - t == pytest.approx(play.FIRST, abs=0.001), "the first note waits for its moment too"
    want = [0, 0, 0.2, 0.3, 0.4, 0.4]
    assert sorted(w for _t, w in got) == ["a", "d", "f", "g", "q", "s"]
    assert all(abs(t - w) < 0.001 for (t, _), w in zip(got, want)), got
    assert sum(1 if d else -1 for _t, _w, d in desk.pg.log) == 0
    assert text.startswith("done: played 5 notes in 0.6 s, each in time") and "NOT CONFIRMED" in text, "nothing was seen, and there is nothing to hear with"


@pytest.mark.parametrize("how", ["cancel", "words", "taken", "window"])
def test_it_stops_at_once_and_lets_go(desk, monkeypatch, how):
    stopped = []

    def on(what):
        if len(desk.pg.log) != 4:
            return
        stopped.append(time.perf_counter())
        if how == "cancel":
            desk.agent.cancel.set()
        elif how == "words":
            desk.ctx.state["talk_stop"] = lambda: True
        elif how == "taken":
            monkeypatch.setattr(drive.monitor, "taken_at", time.monotonic())
            monkeypatch.setattr(drive, "before_input", lambda *a, **k: None)
        else:
            monkeypatch.setattr(stale, "front_window", lambda: 8)

    desk.pg.on_call = on
    with pytest.raises(ToolError) as e:
        desk.do(parts=["a+s:1 " + "d:0.5 " * 60])
    assert time.perf_counter() - stopped[0] < 0.6 if how != "window" else True
    count = {}
    for _t, w, d in desk.pg.log:
        count[w] = count.get(w, 0) + (1 if d else -1)
    assert not any(count.values()), "every key is up again"
    assert {"cancel": "stopped ALICE", "words": "stopped ALICE", "taken": "user_resumed", "window": "another window"}[how] in str(e.value)
    assert "of 61 notes" in str(e.value)


def test_a_long_song_goes_on_between_two_calls(desk, turns, monkeypatch):
    """The next part is asked for before the last one ends, and follows on the same clock."""
    monkeypatch.setattr(play, "AHEAD", 0.4)
    t = turns.now()
    first = desk.do(parts=["do re mi do"], keys=["do = a", "re = s", "mi = d"], tempo=300, more=True)
    assert "send the next part now" in first and turns.now() - t < 0.75
    turns.sleep(0.2)  # the model writes
    second = desk.do(parts=["mi re do -:1"], more=True)  # the names and the tempo are known
    last = desk.do(parts=["re"])
    got = desk.pg.starts()
    assert [w for _t, w in got] == ["a", "s", "d", "a", "d", "s", "a", "s"]
    assert [t for t, _w in got] == pytest.approx([0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.6], abs=0.001)
    assert "stood still" not in second + last and "played 8 notes" in last and going_on.now(desk.ctx) is None


def test_a_part_that_comes_late_is_played_and_said(desk, monkeypatch):
    monkeypatch.setattr(play, "AHEAD", 0.1)
    desk.do(parts=["a s"], tempo=600, more=True)
    time.sleep(0.5)
    assert sum(1 if d else -1 for _t, _w, d in desk.pg.log) == 0, "nothing is held while it waits"
    text = desk.do(parts=["d"])
    assert "stood still" in text and [w for _t, w in desk.pg.starts()] == ["a", "s", "d"]


def test_nothing_else_is_done_into_a_tune(desk, monkeypatch):
    monkeypatch.setattr(play, "AHEAD", 9)
    desk.do(parts=["a s d f"], tempo=300, more=True)
    drive.before_input(desk.ctx)  # any other input of hers
    assert len(desk.pg.starts()) == 4 and going_on.now(desk.ctx) is None


def test_stop_ends_a_tune_between_two_calls(desk, monkeypatch):
    monkeypatch.setattr(play, "AHEAD", 99)
    desk.do(parts=["a:4 s d f " * 5], tempo=100, more=True)
    time.sleep(0.3)
    desk.agent.cancel.set()
    time.sleep(0.2)
    assert going_on.now(desk.ctx) is None and sum(1 if d else -1 for _t, _w, d in desk.pg.log) == 0


def test_her_hands_do_not_wait_for_a_noise(desk):
    """The piano itself sounds like somebody who begins to speak: that is no reason to stop between two notes."""
    desk.ctx.state["talk_over"] = lambda: None
    desk.do(parts=["a s d f"], tempo=600)
    assert len(desk.pg.log) == 8


def test_everything_is_asked_before_the_first_note(desk, monkeypatch):
    seen = []
    monkeypatch.setattr(hands, "_gate", lambda ctx, step: seen.append(step.keys[0] if step.keys else step.points[0]))
    desk.do(parts=["a s d enter a"], tempo=600)
    assert seen == ["a", "enter"]
    monkeypatch.setattr(hands, "_gate", lambda ctx, step: (_ for _ in ()).throw(ToolError("no")) if step.keys == ["enter"] else None)
    desk.pg.log.clear()
    with pytest.raises(ToolError):
        desk.do(parts=["a s enter"])
    assert not desk.pg.log


def test_catch_presses_when_it_shows(desk, monkeypatch):
    from PIL import Image

    from alice.reflex import close_up

    t0 = time.perf_counter()

    def look(box, *a, **k):
        t = time.perf_counter() - t0
        img = Image.new("RGB", (box.width, box.height), "black")
        if 0.35 < t < 0.45 or 0.6 < t < 0.7:
            img.paste((255, 0, 0), (0, 0, box.width, box.height))
        return img

    monkeypatch.setattr(close_up, "capture", look)
    text = desk.do(catch=[{"at": [500, 500], "press": "d"}], seconds=0.9)
    ds = [t - t0 for t, w, d in desk.pg.log if d]
    assert len(ds) == 2 and 0.35 < ds[0] < 0.42 and 0.6 < ds[1] < 0.67 and "pressed 2 times" in text
    desk.pg.log.clear()
    t0 = time.perf_counter()
    assert "NOT CONFIRMED" in desk.do(catch=[{"at": [500, 500], "press": "d", "colour": "#00ff00"}], seconds=0.5)
    assert not desk.pg.log


class Steps:
    """A clock that moves only when somebody sleeps: one look at the screen is one step, on every machine."""

    def __init__(self):
        self.t = 100.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, seconds)

    def spin(self, at):
        self.t = max(self.t, at)

    def wait(self, event, seconds):
        self.sleep(seconds)
        return event.is_set()


@pytest.mark.parametrize("hold", [False, True])
def test_one_odd_picture_inside_a_lit_lamp_is_not_a_new_lamp(desk, monkeypatch, hold):
    """#1824: five lamps, each with one look in the middle that doesn't show the colour. Five presses, one for each lamp, on the
    first look that shows it; the fifth lamp is reached, not skipped because a lamp was counted twice."""
    from PIL import Image

    from alice.reflex import close_up

    clock = Steps()
    monkeypatch.setattr(play, "CLOCK", clock)
    desk.pg.clock = clock.now
    lamp = ["dark"] * 8 + ["green"] * 4 + ["grey"] + ["green"] * 4  # the odd look is neither dark nor green
    frames = ["dark"] + lamp * 5 + ["dark"] * 400  # the first one is what is there before
    lit, seen = [], []

    def look(box, *a, **k):
        what = frames[min(len(seen), len(frames) - 1)]
        if what == "green" and seen and seen[-1] == "dark":  # a lamp comes on
            lit.append(clock.now())
        seen.append(what)
        colour = {"dark": (0, 0, 0), "green": (0, 255, 0), "grey": (90, 90, 90)}[what]
        return Image.new("RGB", (box.width, box.height), colour)

    monkeypatch.setattr(close_up, "capture", look)
    catch = {"at": [500, 500], "press": "space", "colour": "#00ff00", "hold": hold}
    text = desk.do(catch=[catch], seconds=5, most=5)
    ups = [t for t, w, d in desk.pg.log if w == "space" and not d]
    assert [t for t, w, d in desk.pg.log if w == "space" and d] == lit and len(lit) == 5, desk.pg.log
    assert "pressed 5 times" in text and len(ups) == 5
    if hold:  # let go once a lamp is off, two looks after its last green one, not at the odd look; the fifth when it stops
        assert all(t - p > 0.004 * 9 for p, t in zip(lit[:4], ups))


def test_the_live_service_gets_all_of_it():
    (d,) = declarations([play.Play().spec()])
    assert d["description"] == play.Play.description, "cut at 1000 letters otherwise"

    def look(schema):
        if schema.get("type", "").lower() == "object":
            assert schema.get("properties"), "an object without names is refused"
        for s in [*(schema.get("properties") or {}).values(), *([schema["items"]] if "items" in schema else [])]:
            look(s)

    look(d["parameters"])


# ------------------------------------------------------------------ the ears
np = pytest.importorskip("numpy")


def tone(m, seconds, rate=heard.pc_sound.RATE, loud=6000, falls=2.0):
    t = np.arange(int(seconds * rate)) / rate
    f = 440 * 2 ** ((m - 69) / 12)
    x = sum(a * np.sin(2 * math.pi * f * (h + 1) * t) for h, a in enumerate((1.0, 0.5, 0.3, 0.15)))
    return x * np.exp(-falls * t) * loud


def listened(notes, sounds, late=0.03):
    """A Listener after a tune: `sounds` are the midi numbers that came for the notes."""
    rate, began = heard.pc_sound.RATE, 100.0
    line = np.zeros(int((notes[-1][0] + 2.5) * rate))
    for (start, _long, _what), ms in zip(notes, sounds):
        for m in ms if isinstance(ms, tuple) else (ms,):
            i = int((start + late + 0.5) * rate)
            x = tone(m, 1.2)
            line[i:i + len(x)] += x[:len(line) - i]
    ears = heard.Listener(1)
    ears.ok = True
    pcm = np.clip(line, -32000, 32000).astype("<i2")
    n = rate // 50
    ears.pieces = [(began - 0.5 + (i + n) / rate, pcm[i:i + n].tobytes()) for i in range(0, len(pcm), n)]
    return ears.report(notes, began)


def tune(names, long=0.4):
    return [(i * long, long, (n,)) for i, n in enumerate(names)]


def test_it_hears_the_right_tune_and_a_wrong_one():
    names = ["E4", "E4", "F4", "G4", "G4", "F4", "E4", "D4", "C4", "C5", "A3"]
    right = [play.midi(n) for n in names]
    assert "the ones you wrote" in listened(tune(names), right).text
    assert "one octave" in (t := listened(tune(names), [m + 12 for m in right]).text).replace("1 octave", "one octave") and "higher" in t
    assert "2 semitones lower" in listened(tune(names), [m - 2 for m in right]).text
    wrong = [m + 1 if n == "F4" else m for n, m in zip(names, right)]
    assert "F4 sounded as F#4" in listened(tune(names), wrong).text


def test_it_learns_what_the_keys_are():
    text = listened(tune(["a", "s", "d", "a", "w"]), [60, 62, 64, 60, 61]).text
    assert "a = C4, w = C#4, s = D4, d = E4" in text


def test_silence_is_said_and_music_that_was_on_is_not_judged():
    quiet = listened(tune(["C4", "D4"]), [(), ()])
    assert quiet.listened and not quiet.sounded and not quiet.text
    ears = heard.Listener(1)
    ears.ok = True
    x = np.clip(tone(50, 4.0, falls=0.0), -32000, 32000).astype("<i2").tobytes()
    ears.pieces = [(102.0, x)]
    assert ears.report(tune(["C4"]), 100.0) == heard.Report()


def test_no_sound_at_all_is_a_reason_to_look(desk, monkeypatch):
    class Quiet:
        def read(self):
            time.sleep(0.01)
            return b""

        def close(self):
            pass

    monkeypatch.setattr(heard.pc_sound, "speakers", Quiet)
    text = desk.do(parts=["a s"], tempo=300)
    assert "NOT CONFIRMED: no sound came and nothing on the screen changed" in text


def test_the_microphone_does_not_take_the_tune_for_the_user():
    """What the speakers play comes back 60 ms later and quieter. Once it is known, only somebody else's voice goes through."""
    from alice.voice.echo import Echo

    now = [0.0]
    echo = Echo(clock=lambda: now[0])
    rate, step = heard.pc_sound.RATE, 480
    rng = np.random.default_rng(1)
    out = np.concatenate([tone(m, 0.3) for m in [60, 64, 67, 72, 62, 65] * 4])
    voice = np.convolve(rng.normal(0, 1, len(out)), np.ones(6) / 6, "same") * 5000
    lag = int(0.06 * rate)
    mic = np.concatenate([np.zeros(lag), out])[:len(out)] * 0.3 + rng.normal(0, 3, len(out))
    says = []
    for i in range(0, len(out) - step, step):
        now[0] = i / rate
        echo.played(out[i:i + step].astype("<i2").tobytes(), rate)
        now[0] += 0.03
        x = mic[i:i + step] + (voice[i:i + step] if i / rate > 6 else 0)
        says.append((i / rate, echo.heard(np.clip(x, -32000, 32000).astype("<i2").tobytes())))
    tune_only = [o for t, o in says if 2.5 < t < 6]
    with_voice = [o for t, o in says if t > 6.2]
    assert np.mean(tune_only) < 0.15 and np.mean(with_voice) > 0.7


