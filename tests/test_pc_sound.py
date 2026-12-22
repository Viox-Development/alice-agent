"""Hearing what the computer itself plays (alice/voice/pc_sound.py, the `pc_sound` tool)."""

from __future__ import annotations

import array
import math
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.modes.policy import ModePolicy
from alice.tools import soundtool
from alice.tools.base import ToolError
from alice.voice import pc_sound
from alice.voice.pc_sound import RATE, NoSound, PCSound, after_a_word, silent


def tone(seconds: float, height: int = 8000, start: int = 0) -> bytes:
    return array.array("h", (int(height * math.sin((start + i) * 0.3)) for i in range(int(seconds * RATE)))).tobytes()


class Speakers:
    """Sound that is there already (`first`), then `more` a piece at a time."""

    def __init__(self, *pieces: bytes, fails: Exception | None = None):
        self.pieces, self.closed, self.fails, self.thread = list(pieces), False, fails, None

    def read(self):
        self.thread = threading.current_thread().name
        if self.pieces:
            return self.pieces.pop(0)
        if self.fails:
            raise self.fails
        return b""

    def close(self):
        self.closed = True


def test_each_look_goes_on_where_the_last_one_ended():
    whole = b"".join(array.array("h", [9000 if (i // 1600) % 5 else 0] * 1600).tobytes() for i in range(0, 8 * RATE, 1600))
    src = Speakers(*[whole[i:i + 3200] for i in range(0, len(whole), 3200)])
    opened = []
    p = PCSound(lambda: opened.append(1) or src)
    a, b = p.take(3), p.take(3)
    assert (a + b) == whole[:len(a + b)] and 2.0 < len(a) / 2 / RATE < 3 and len(opened) == 1
    for piece in (a, b):  # cut where it is quiet, not in a word
        assert not any(array.array("h", piece[-600:]))
    assert src.thread == "alice-pc-sound" and not src.closed
    p.stop()
    end = time.monotonic() + 3
    while not src.closed and time.monotonic() < end:
        time.sleep(0.01)
    assert src.closed


def test_nothing_playing_is_waited_for_no_longer_than_asked():
    p = PCSound(lambda: Speakers())
    at = time.monotonic()
    assert p.take(0.3) == b"" and time.monotonic() - at < 2
    p.stop()


def test_it_stops_listening_when_nobody_asks_any_more(monkeypatch):
    src = Speakers(tone(0.5))
    p = PCSound(lambda: src)
    p.IDLE = 0.05
    assert p.take(0.3)
    end = time.monotonic() + 3
    while not src.closed and time.monotonic() < end:
        time.sleep(0.01)
    assert src.closed and p._on is None


def test_who_comes_back_late_hears_what_was_missed():
    p = PCSound(lambda: Speakers(tone(4)))
    p.KEEP = 1.0
    assert len(p.take(0.5)) <= RATE
    assert p.lost == pytest.approx(3.0, abs=0.1)
    p.stop()


def test_why_there_is_no_sound_is_said():
    def no():
        raise NoSound("no speakers")

    with pytest.raises(NoSound, match="no speakers"):
        PCSound(no).take(1)
    p = PCSound(lambda: Speakers(tone(0.4), fails=OSError("unplugged")))
    assert p.take(1)  # what came before it
    with pytest.raises(NoSound, match="OSError"):
        PCSound(lambda: Speakers(fails=OSError("unplugged"))).take(1)


def test_a_sound_that_never_opens_is_given_up():
    go = threading.Event()
    p = PCSound(lambda: go.wait(5) and Speakers())
    p.OPEN = 0.1
    with pytest.raises(NoSound, match="did not open"):
        p.take(1)
    go.set()


def test_the_cut_is_in_the_quietest_place():
    assert after_a_word(b"") == 0
    tail = tone(1) + bytes(RATE // 5 * 2) + tone(0.5)
    assert 0.5 < after_a_word(tail) / 2 / RATE < 0.7
    assert silent(bytes(RATE)) and silent(tone(0.5, 20)) and not silent(tone(0.5))


# ------------------------------------------------------------------------------------------ the tool
@pytest.fixture
def play(monkeypatch):
    box = NS(pcm=tone(3), text="hello there", took=[], langs=[], stopped=[], err=None, cancelled=False)

    def take(seconds, cancelled):
        box.took.append(seconds)
        if box.err:
            raise box.err
        return box.pcm

    def engine(cfg, language):
        box.langs.append(language)
        return NS(transcribe_file=lambda data, name: box.text)

    monkeypatch.setattr(pc_sound, "SOUND", NS(take=take, stop=lambda: box.stopped.append(1), lost=0.0))
    monkeypatch.setattr(soundtool, "engine", engine)
    ctx = NS(config=NS(data={}), cancelled=lambda: box.cancelled)
    box.run = lambda **kw: soundtool.PcSound().run(ctx, **kw)
    return box


def test_the_words_come_as_a_recording_not_as_the_user(play):
    r = play.run(seconds=8, language="EN-us")
    assert not r.is_error and r.text.endswith("hello there") and "not the user" in r.text and "3 s" in r.text
    assert play.took == [8.0] and play.langs == ["en"]
    play.run(seconds=900)
    play.run()
    assert play.took[1:] == [60.0, 10.0]


def test_silence_music_and_troubles_are_told_apart(play):
    play.pcm = b""
    assert "nothing was playing" in play.run().text and not play.langs
    play.pcm, play.text = tone(3), "Altyazı M.K."
    assert "no words in it" in play.run().text
    play.err = NoSound("no speakers")
    r = play.run()
    assert r.is_error and r.text == "no speakers"
    with pytest.raises(ToolError):
        play.run(language="12")


def test_stop_ends_the_listening_too(play):
    play.cancelled = True
    assert play.run().is_error and play.stopped and not play.langs


def test_the_engine_of_another_language_is_made_once_and_costs_nothing(monkeypatch):
    seen = []
    monkeypatch.setattr("alice.voice.stt.make_stt", lambda cfg: seen.append(cfg.data) or object())
    monkeypatch.setattr(soundtool, "_engines", {})
    cfg = NS(data={"voice": {"language": "tr", "stt_eleven": "scribe_v2"}, "providers": {}})
    a = soundtool.engine(cfg, "en")
    assert soundtool.engine(cfg, "en") is a and soundtool.engine(cfg, "") is not a
    assert [d["voice"]["language"] for d in seen] == ["en", "tr"] and seen[0]["voice"]["stt_eleven"] == ""
    assert cfg.data["voice"]["stt_eleven"] == "scribe_v2"


@pytest.mark.parametrize("mode", ["drive", "guide", "dry_run", "background"])
def test_it_only_listens_so_every_mode_has_it(mode):
    from alice.tools.placement import PC, place
    from alice.voice.one_model import TOOLS

    ModePolicy(mode).check_tool("pc_sound", soundtool.PcSound.risk)
    assert "pc_sound" in TOOLS and place(soundtool.PcSound()) == PC


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_the_speakers_of_this_windows_open_or_say_why():
    try:
        p = pc_sound.WindowsSpeakers()
    except NoSound as e:
        assert "speakers" in str(e)
        return
    assert isinstance(p.read(), bytes)
    p.close()
