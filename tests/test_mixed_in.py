"""A microphone that also carries what the computer plays (alice/voice/mixed_in.py): the computer's sound is taken out and
the user's words stay whole. The PC here is made up: outputs with clocks of their own, a mixer, and the sound in pieces."""

from __future__ import annotations

import sys
import wave
from collections import deque
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from alice.voice import mixed_in, pc_sound  # noqa: E402
from alice.voice.mixed_in import RATE, Line, MixedIn, Outputs  # noqa: E402

VOICES = Path(__file__).parent / "fixtures" / "voice"


@pytest.fixture(autouse=True)
def _nothing_known():
    for known in (mixed_in._free, mixed_in._there, mixed_in._own, mixed_in._doubt, mixed_in._maybe, mixed_in._mine):
        known.clear()


def db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.asarray(x) ** 2)) + 1e-9)


def talk(names, starts, seconds, level=0.1):
    out = np.zeros(int(seconds * RATE))
    for name, start in zip(names, starts):
        with wave.open(str(VOICES / f"{name}.wav")) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
        i = int(start * RATE)
        x = x[:len(out) - i]
        out[i:i + len(x)] += x * level / np.sqrt(np.mean(x ** 2))
    return out


def user(seconds=9.0):
    return talk(["alice-saat", "otur-cabuk"], [4.0, 6.4], seconds)


def friends(seconds=9.0):
    return talk(["aksam-mac", "ispanyolca", "alice-e-soyle", "hey-alice-oyun"], [0.1, 2.0, 4.2, 6.2], seconds)


def piano(seconds=9.0, seed=1, level=0.1):
    r = np.random.default_rng(seed)
    out, t = np.zeros(int(seconds * RATE)), 0.1
    while t < seconds - 0.3:
        f = 440 * 2 ** ((int(r.choice([60, 62, 64, 65, 67, 69, 71, 72])) - 69) / 12)
        k = int(min(1.2, seconds - t) * RATE)
        s = np.arange(k) / RATE
        i = int(t * RATE)
        out[i:i + k] += sum(np.exp(-s * (2 + h)) * np.sin(2 * np.pi * f * h * s) / h for h in range(1, 12) if f * h < 7000)
        t += 0.22
    out += np.convolve(r.normal(size=len(out)), np.ones(4) / 4, "same") * 0.05  # something of a band behind it
    return out * level / np.sqrt(np.mean(out ** 2))


def later(x, seconds, ppm=0.0):
    """...as another device with a clock of its own hears it."""
    n = np.arange(len(x))
    at = n * (1 + ppm * 1e-6) - seconds * RATE
    i = np.floor(at).astype(int)
    out = np.zeros(len(x))
    for k in range(-15, 17):
        d = k - (at - i)
        ok = (i + k >= 0) & (i + k < len(x))
        out[ok] += x[(i + k)[ok]] * (np.sinc(d) * np.cos(np.pi * d / 34) ** 2)[ok]
    return out


class PC:
    """What `Outputs` would give, on a clock the test moves."""

    def __init__(self, outputs, levels=None, jitter=0.0):
        self.now = 1000.0
        self.outputs = {name: (x * 32767).astype("<i2") for name, x in outputs.items()}
        self.at = dict.fromkeys(outputs, 0)
        self.all = {name: Line(name) for name in outputs}
        self.others, self.levels = levels or {}, deque(maxlen=200)
        self.random, self.jitter, self.off, self.gap = np.random.default_rng(3), jitter, 0.0, True
        self.users = set()

    def clock(self):
        return self.now

    def use(self, who):
        self.users.add(who)

    def leave(self, who):
        self.users.discard(who)

    def lines(self):
        return list(self.all.values())

    def play(self, to):
        """All that was played until then has come. Nothing comes while nothing plays, as on Windows."""
        self.now = 1000.0 + to
        for name, x in self.outputs.items():
            pieces = []
            while self.at[name] + 160 <= min(len(x), int((to - 0.02) * RATE)):
                a = self.at[name]
                if x[a:a + 160].any():
                    if self.gap:
                        self.off = self.random.uniform(-self.jitter, self.jitter)
                    pieces.append((1000.0 + a / RATE + self.off, x[a:a + 160].tobytes()))
                self.gap = not x[a:a + 160].any()
                self.at[name] += 160
            self.all[name].put(pieces, self.now)
        i = int(to * RATE)
        self.levels.append((self.now, {n: float(np.abs(x[max(0, i - 800):i]).max(initial=0)) for n, x in self.others.items()}))

    def through(self, mic, sound, piece=1024):
        sound = (np.clip(sound, -1, 1) * 32767).astype("<i2")
        out, self.waited = [], []
        for i in range(0, len(sound) - piece + 1, piece):
            self.play((i + piece) / RATE + 0.08)
            out.append(mic.clean(sound[i:i + piece].tobytes()))
            self.waited.append((i + piece) - sum(map(len, out)) // 2)
        out.append(mic.clean(b"", last=True))
        got = np.frombuffer(b"".join(out), "<i2") / 32768
        assert len(got) == len(sound) // piece * piece  # not a sample more or less
        return got


NOISE = np.random.default_rng(9).normal(size=9 * RATE) * 0.0004
ALONE, SPEAKS = slice(int(2.8 * RATE), int(3.9 * RATE)), slice(int(6.45 * RATE), int(8.7 * RATE))


def run(outputs, sound, levels=None, plain=True, **kw):
    pc, told = PC(outputs, levels, **kw), []
    mic = MixedIn("Mix (Virtual)", plain, told.append, outputs=pc)
    return pc.through(mic, sound), told, pc, mic


def test_the_arithmetic_is_numpys_own():
    a, b = np.random.default_rng(1).normal(size=(2, 200 + mixed_in.TAPS - 1))
    rows = np.lib.stride_tricks.sliding_window_view
    assert np.allclose(mixed_in._products(a, b, 200), rows(a, mixed_in.TAPS).T @ rows(b, mixed_in.TAPS))
    for outputs in (1, 2, 3):
        a = np.random.default_rng(2).normal(size=(outputs * mixed_in.TAPS,) * 2)
        a = a @ a.T + np.eye(len(a))
        assert np.allclose(mixed_in._solve(a, a[0] + 1), np.linalg.solve(a, a[0] + 1))


@pytest.mark.parametrize("plays, ppm", [(piano, 0), (piano, 80), (friends, -40)])
def test_what_the_computer_plays_goes_and_the_user_stays_whole(plays, ppm):
    """A mixer: a program plays to an output of its own, the mix has that and the user, and goes to the headphones as well."""
    said, music = user(), plays()
    copy = later(music, 0.07, ppm) * 0.7
    outputs = {"program": music, "headphones": later(music, 0.03) * 0.7 + said}
    got, told, pc, _mic = run(outputs, copy + said + NOISE, {"Headset": said + NOISE * 3})
    mixed = copy + said + NOISE
    assert db(mixed[ALONE]) > -35 and db(got[ALONE]) < db(mixed[ALONE]) - 30  # the computer alone
    assert db(copy[SPEAKS]) > db(said[SPEAKS]) - 8 and db(got[SPEAKS] - said[SPEAKS]) < db(said[SPEAKS]) - 15  # both at once
    assert told == ["mixed"]
    assert mixed_in._free == {("Mix (Virtual)", "program"): True, ("Mix (Virtual)", "headphones"): False}
    # The second time it is known: hardly anything comes through, and hardly anything waits
    got, _told, pc, mic = run(outputs, mixed)
    assert db(got[RATE // 2:ALONE.stop]) < db(mixed[RATE // 2:ALONE.stop]) - 20
    assert max(pc.waited) <= 0.3 * RATE and np.mean(pc.waited) < 0.01 * RATE and mic.took > 2


def test_an_output_with_the_users_own_voice_in_it_is_never_taken_out():
    """The mix goes to the headphones, and nothing else plays: it looks as if the computer said the user's words."""
    said = talk(["alice-saat", "otur-cabuk", "alice-ses", "alisveris"], [0.3, 2.2, 4.7, 6.6], 9.0)
    outputs = {"headphones": later(said, 0.01)}
    got, told, *_ = run(outputs, said + NOISE)
    assert db(got - (said + NOISE)[:len(got)]) < -85  # as it came
    assert told == ["unsure"]
    got, told, *_ = run(outputs, said + NOISE, {"Headset": said + NOISE * 3})
    assert db(got - (said + NOISE)[:len(got)]) < -85 and told == []
    assert mixed_in._free == {}
    # Two outputs that get the mix, with nothing else in it: the one that has it first isn't where it came from
    outputs["stream"] = later(said, 0.03) * 0.5
    got, told, *_ = run(outputs, said + NOISE, {"Headset": said + NOISE * 3, "Webcam": NOISE * 9})
    assert db(got - (said + NOISE)[:len(got)]) < -85 and mixed_in._free == {("Mix (Virtual)", "stream"): False}


@pytest.mark.parametrize("voice", [0.0, -0.04])  # by another way than the music, and by the same
def test_an_output_that_was_quiet_while_the_user_was_and_then_has_their_voice(voice):
    """The music comes from something that is no output of the computer: only the headphones have it, and later the voice too."""
    long = 9.0 if voice == 0 else 18.0  # exactly as the music comes: then it takes music that goes on after the user
    said, music, noise = user(long), piano(long, level=0.04), np.tile(NOISE, 2)[:int(long * RATE)]
    outputs = {"headphones": later(music, 0.03) + later(said, voice) * 1.5}
    got, told, *_ = run(outputs, later(music, 0.07) + said + noise, {"Headset": said + noise * 3})
    assert told == ["mixed", "unsure"] and ("Mix (Virtual)", "headphones") not in mixed_in._free
    assert db(got[SPEAKS] - said[SPEAKS]) < db(music) + 3  # from the second sentence on it is all there, with the music
    first = slice(int(4.8 * RATE), int(5.7 * RATE))
    assert db(got[first]) > db(said[first]) - 3  # and of the first one but its beginning


@pytest.mark.parametrize("webcam", [False, True])
def test_a_mixer_that_plays_the_users_own_microphone_is_nothing_to_warn_of(webcam):
    """Wave Link plays the microphone's mix to an output that nobody hears. A keyboard before the first word was taken for something
    the computer plays, and then the user was told that their microphone also carries the computer's sound. It didn't."""
    r, keys = np.random.default_rng(7), np.zeros(9 * RATE)
    for t in np.arange(0.3, 3.7, 0.17):
        i, k = int(t * RATE), int(0.09 * RATE)
        keys[i:i + k] += r.normal(size=k) * np.exp(-np.arange(k) / k * 4) * 0.05
    said = user()
    mix = said + keys + NOISE
    got, told, *_ = run({"monitor": later(mix, 0.01)}, mix, {"Headset": said + NOISE * 3, **({"Webcam": NOISE * 9} if webcam else {})})
    assert "unsure" not in told and ("Mix (Virtual)", "monitor") in mixed_in._mine
    assert ("Mix (Virtual)", "monitor") not in mixed_in._free  # nothing is taken out of the user's words, nor will be
    assert db(got[SPEAKS] - mix[SPEAKS]) < -85
    got, told, *_ = run({"monitor": later(mix, 0.01)}, mix, {"Headset": said + NOISE * 3})
    assert told == [] and db(got - mix[:len(got)]) < -85  # and the next time it is known from the first moment on


@pytest.mark.parametrize("voice", [-0.03, 0.1, 0.2])
def test_headphones_that_get_the_voice_by_another_way_than_the_music(voice):
    said, music = user(), piano()
    mixed = later(music, 0.07) * 0.7 + said + NOISE
    outputs = {"headphones": later(music, 0.03) * 0.7 + later(said, voice), "program": music}
    got, _told, *_ = run(outputs, mixed)
    assert mixed_in._free.get(("Mix (Virtual)", "headphones")) is not True
    assert db(got[SPEAKS] - said[SPEAKS]) < db(said[SPEAKS]) - 15


def test_a_microphone_that_is_quiet_while_an_output_plays_tells_that_it_is_the_computer():
    said, call = user(), friends()
    copy = later(call, 0.07) * 0.7
    got, told, *_ = run({"calls": call}, copy + said + NOISE, {"Headset": said + NOISE * 3})
    assert db(got[ALONE]) < db((copy + NOISE)[ALONE]) - 20 and told == ["mixed"]


def test_without_anything_to_tell_by_the_users_first_words_do():
    said, music = user(), piano()
    copy = later(music, 0.07) * 0.7
    got, told, *_ = run({"program": music}, copy + said + NOISE)
    assert np.allclose(got[ALONE], (copy + NOISE)[ALONE], atol=1e-4)  # nobody knows yet whose sound it is, so it isn't touched
    assert db(got[SPEAKS] - said[SPEAKS]) < db(said[SPEAKS]) - 15 and "mixed" in told


def test_an_ordinary_microphone_goes_on_as_it_is_and_is_left_alone():
    said, music = user(), piano()
    sound = said + NOISE * 3
    got, told, pc, _mic = run({"speakers": music}, sound)
    assert db(got - sound[:len(got)]) < -85 and told == [] and max(pc.waited) == 0
    mixed_in._own["Mix (Virtual)"] = 2000.0
    got, _told, pc, _mic = run({"speakers": music}, sound)
    assert not pc.users  # nobody listens to what the computer plays for it


def test_a_room_is_not_a_copy():
    """An ordinary microphone that hears the speakers: the browser's own cleaning is better there."""
    r = np.random.default_rng(3)
    n = int(0.3 * RATE)
    walls = r.normal(size=n) * np.exp(-np.arange(n) / n * 6.9)
    walls /= np.sqrt((walls ** 2).sum())
    music = piano(9.0)
    _got, told, *_ = run({"speakers": music}, np.convolve(later(music, 0.06), walls)[:len(music)] * 0.6 + NOISE * 3)
    assert "mixed" not in told


def test_a_noisy_microphone_in_the_mixer_is_not_a_room():
    said, music = user(12.0), piano(12.0)
    me = ("Mix (Virtual)", "program")
    mixed_in._free[me] = True
    mixed_in._there.add(me)
    noise = np.random.default_rng(5).normal(size=len(said)) * 0.004
    copy = later(music, 0.06) * 0.1
    got, told, *_ = run({"program": music}, copy + said + noise)
    assert told == [] and me in mixed_in._there
    assert db((got - said[:len(got)] - noise[:len(got)])[RATE:]) < db(copy) - 15
    r = np.random.default_rng(3)
    n = int(0.3 * RATE)
    walls = r.normal(size=n) * np.exp(-np.arange(n) / n * 6.9)
    walls[0] = 2 * np.sqrt((walls ** 2).sum())
    _got, told, *_ = run({"program": music}, np.convolve(later(music, 0.06), walls / walls[0])[:len(music)] * 0.6 + noise)
    assert told == ["room"] and me not in mixed_in._there


def test_behind_the_browsers_cleaning_it_only_says_so():
    music = piano()
    r = np.random.default_rng(1)
    bend = np.repeat(r.uniform(0.7, 1.0, 9 * 25 + 1), RATE // 25)[:len(music)]
    sound = later(music, 0.07) * bend + NOISE
    got, told, *_ = run({"program": music}, sound, plain=False)
    assert told == ["plain"] and db(got - sound[:len(got)]) < -85


def test_a_gap_a_slider_and_a_lost_moment_are_followed():
    said, call = user(), friends()
    me = "Mix (Virtual)"
    mixed_in._free[me, "calls"] = True
    mixed_in._there.add((me, "calls"))
    turned = np.where(np.arange(len(call)) < 2.2 * RATE, 0.7, 0.3)
    mixed = later(call, 0.07) * turned + said + NOISE
    mixed = np.concatenate([mixed[:RATE], mixed[RATE + 160:], np.zeros(160)])  # the microphone skipped 10 ms
    got, _told, *_ = run({"calls": call}, mixed, jitter=0.002)
    said = np.concatenate([said[:RATE], said[RATE + 160:], np.zeros(160)])
    assert db(got[SPEAKS] - said[SPEAKS]) < db(said[SPEAKS]) - 7
    assert db(got[ALONE]) < db(mixed[ALONE]) - 10


def test_only_the_computer_comes_through():
    """ "Stereo Mix": the user speaks into another microphone."""
    call = friends(9.0)
    said = talk(["alice-saat", "otur-cabuk", "alice-ses", "alisveris"], [0.5, 2.6, 4.8, 6.7], 9.0)
    _got, told, _pc, mic = run({"speakers": call}, call * 0.9, {"Headset": said + NOISE})
    assert told == ["mixed", "unsure"] and mic.better() == "Headset"


def test_a_fault_leaves_the_sound_as_it_was(monkeypatch):
    lines = []
    pc = PC({"program": piano(2.0)})
    mic = MixedIn("Mix", True, log=lines.append, outputs=pc)
    monkeypatch.setattr(mic, "_look", lambda *a: 1 / 0)
    pc.play(1.0)
    assert mic.clean(b"\x01\x00\x02\x00") == b"\x01\x00\x02\x00" == mic.clean(b"\x01\x00\x02\x00")
    assert len(lines) == 1 and "ZeroDivisionError" in lines[0] and not pc.users


def test_a_line_keeps_the_time_over_gaps():
    line = Line("x")
    one = np.full(160, 1000, dtype="<i2").tobytes()
    line.put([(10.0, one), (10.01, one)], 10.05)
    a = line.end
    assert line.count(10.02) == a and line.known() == a
    line.put([], 11.0)
    assert abs(line.known() - a - (11.0 - Line.LATE - 10.02) * RATE) <= 1  # nothing came: nothing was played
    line.put([(12.0201, one)], 12.05)
    assert line.end == a + 2 * RATE + 2 + 160
    assert not line.get(a, 2 * RATE).any() and line.get(line.end - 160, 160).all() and line.get(a - 320, 320).all()
    line.put([(100.0, one * 1000)], 111.0)
    assert line.get(line.end - Line.KEEP, Line.KEEP).all() and len(line.get(line.end - 10, 30)) == 30


def test_outputs_are_listened_to_only_while_somebody_needs_it():
    import time

    seen = []

    class Source:
        def look(self):
            return ["a"]

        def pieces(self, key):
            return []

        def levels(self):
            return {"Headset": 0.1}

        def close(self):
            seen.append("closed")

    outputs = Outputs(Source)
    outputs.use(1)
    end = time.monotonic() + 5
    while not (outputs.lines() and outputs.levels) and time.monotonic() < end:
        time.sleep(0.01)
    assert [x.key for x in outputs.lines()] == ["a"] and not seen
    outputs.leave(1)
    while (not seen or outputs.lines()) and time.monotonic() < end:
        time.sleep(0.01)
    assert seen == ["closed"] and outputs.lines() == []

    def none():
        raise pc_sound.NoSound("macOS")

    outputs = Outputs(none)
    outputs.use(1)
    while not outputs._nothing and time.monotonic() < end:
        time.sleep(0.01)
    outputs.use(2)
    assert outputs._nothing and outputs.lines() == []


# ------------------------------------------------------------------ the systems' own ways
@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_the_outputs_and_microphones_of_this_windows():
    got = pc_sound.WindowsOutputs()
    try:
        for _ in range(3):  # looked at again and again while ALICE listens
            keys = got.look()
        assert isinstance(keys, list)
        assert all(isinstance(got.pieces(k), list) for k in keys) and got.pieces("unplugged") == []
        assert all(name and 0 <= v <= 1 for name, v in got.levels().items())
    finally:
        got.close()


def test_the_outputs_of_linux_that_play(monkeypatch):
    import shutil
    from types import SimpleNamespace as NS

    asked, sound = [], [b"\x01\x00\x02", b"\x00\x03\x00", b""]
    listing = "1\tgame\tm\ts16le 2ch 48000Hz\tRUNNING\n2\tcalls\tm\ts16le 2ch 48000Hz\tSUSPENDED\n"

    class Parec:
        over = False

        def __init__(self, monitor):
            asked.append(monitor)
            self._odd, self._p = b"", NS(stdout=NS(fileno=lambda: 5), poll=lambda: None)

        there = pc_sound.PulseMonitor.there

        def close(self):
            asked.append("closed")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(pc_sound.subprocess, "run", lambda *a, **k: NS(stdout=listing))
    monkeypatch.setattr(pc_sound, "PulseMonitor", Parec)
    monkeypatch.setattr("os.set_blocking", lambda fd, on: None, raising=False)
    monkeypatch.setattr("os.read", lambda fd, n: sound.pop(0))
    got = pc_sound.PulseOutputs()
    assert got.look() == ["game"] and asked == ["game.monitor"] and got.levels() == {}
    assert [pcm for _, pcm in got.pieces("game")] == [b"\x01\x00"] and got.pieces("calls") == []
    assert [pcm for _, pcm in got.pieces("game")] == [b"\x02\x00\x03\x00"] and got.pieces("game") == []
    listing = ""
    assert got.look() == [] and asked[-1] == "closed"
    got.close()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(pc_sound.NoSound, match="pactl"):
        pc_sound.PulseOutputs()


@pytest.mark.parametrize("where", ["_take", "_judge"])
def test_when_it_fails_not_a_sample_is_lost(monkeypatch, where):
    """...of the pieces that waited, and of those that were done just before it failed."""
    music = piano()
    me = ("Mix (Virtual)", "program")
    mixed_in._free[me] = True
    mixed_in._there.add(me)
    sound, calls, as_it_was = later(music, 0.07) * 0.7 + NOISE, [], getattr(MixedIn, where)

    def fails(self, *a):
        calls.append(self._out)
        if self._out > RATE and len(calls) > 2 and (where == "_judge" or calls[-2] < calls[-1]):
            raise ValueError("no")
        return as_it_was(self, *a)

    monkeypatch.setattr(MixedIn, where, fails)
    got, _told, *_ = run({"program": music}, sound)
    assert db((got - sound[:len(got)])[int(1.2 * RATE):]) < -85
