"""Edge paths of ``alice.voice.fillers``: the in-memory cache, corrupt and empty filler files, and background
generation that gets an empty answer or cannot write to disk.

The synthesizer is a fake and the filler folder is a tmp_path; nothing reaches Gemini.
"""

from __future__ import annotations

import array
import math
import threading
from pathlib import Path

from alice.voice import fillers
from alice.voice.audio import Audio
from alice.voice.fillers import Fillers


def tone(seconds: float = 0.3, rate: int = fillers.RATE) -> Audio:
    n = int(seconds * rate)
    return Audio(array.array("h", (int(6000 * math.sin(i / 6)) for i in range(n))).tobytes(), rate)


class Synth:
    def __init__(self, make=lambda text, tone_: tone()):
        self.make = make
        self.calls: list[tuple[str, str]] = []
        self.done = threading.Event()

    def __call__(self, text, tone="calm"):
        self.calls.append((text, tone))
        return self.make(text, tone)


sp = fillers.spoken  # the phrases are spoken (and saved) in the speech language


def wait_warm(f: Fillers) -> None:
    for t in threading.enumerate():
        if t.name == "alice-live-fillers":
            t.join(5)
    assert not f._warming


def test_a_loaded_phrase_is_served_from_memory(tmp_path):
    f = Fillers("Kore", None, path=tmp_path)
    tone().save(f._file("One second."))
    first = f._load("One second.")
    f._file("One second.").unlink()
    assert first and f._load("One second.") == first


def test_a_corrupt_filler_file_is_deleted(tmp_path):
    f = Fillers("Kore", None, path=tmp_path)
    tmp_path.mkdir(exist_ok=True)
    f._file("One second.").write_bytes(b"not a wav")
    assert f._load("One second.") is None
    assert not f._file("One second.").exists()


def test_an_empty_filler_file_is_deleted_so_it_is_made_again(tmp_path):
    f = Fillers("Kore", None, path=tmp_path)
    Audio(b"", fillers.RATE).save(f._file("One second."))
    assert f._load("One second.") is None
    assert not f._file("One second.").exists()


def test_warm_does_nothing_when_every_phrase_is_on_disk(tmp_path):
    synth = Synth()
    f = Fillers("Kore", synth, path=tmp_path)
    for text in fillers.TOOL + fillers.THINK:
        tone().save(f._file(sp(text)))
    f.warm("calm")
    assert not f._warming and synth.calls == []


def test_an_empty_answer_is_not_saved_and_the_rest_still_are(tmp_path):
    synth = Synth(lambda text, tone_: Audio(b"", fillers.RATE) if text == sp("One second.") else tone())
    f = Fillers("Kore", synth, path=tmp_path)
    f.warm("calm")
    wait_warm(f)
    assert not f._file(sp("One second.")).exists()  # used to be saved empty and stay silent for good
    assert f._file(sp("Checking now.")).exists() and f._file(sp("Let me think.")).exists()
    assert len(synth.calls) == len(fillers.TOOL + fillers.THINK)


def test_a_none_answer_is_skipped(tmp_path):
    f = Fillers("Kore", Synth(lambda text, tone_: None), path=tmp_path)
    f.warm("calm")
    wait_warm(f)
    assert list(tmp_path.iterdir()) == []


def test_a_disk_error_while_saving_leaves_no_tmp_file(tmp_path, monkeypatch):
    def full(self, path):
        Path(path).write_bytes(b"RIFF")  # half written
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Audio, "save", full)
    f = Fillers("Kore", Synth(), path=tmp_path)
    f.warm("calm")
    wait_warm(f)
    assert list(tmp_path.iterdir()) == []


def test_a_folder_that_cannot_be_made_stops_quietly(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    synth = Synth()
    f = Fillers("Kore", synth, path=blocker / "fillers")
    f.warm("calm")
    wait_warm(f)
    assert synth.calls == []


def test_a_synth_error_stops_this_round_and_retries_later(tmp_path):
    def quota(text, tone_):
        raise RuntimeError("429 quota")

    synth = Synth(quota)
    f = Fillers("Kore", synth, path=tmp_path)
    f.warm("calm")
    wait_warm(f)
    assert len(synth.calls) == 1 and list(tmp_path.iterdir()) == []
    synth.make = lambda text, tone_: tone()
    f.warm("calm")
    wait_warm(f)
    assert len(list(tmp_path.glob("*.wav"))) == len(fillers.TOOL + fillers.THINK)
