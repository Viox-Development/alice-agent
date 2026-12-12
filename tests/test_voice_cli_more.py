"""alice/voice/cli.py: replay, corpus labelling, latency and voice enrollment, with hardware and models faked."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

from alice.config import Config, default_config_dict
from alice.voice import cli as vcli
from alice.voice import corpus as corpus_mod


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(vcli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


@pytest.fixture
def corpus_home(tmp_path, monkeypatch):
    base = tmp_path / "corpus"
    base.mkdir()
    monkeypatch.setenv("ALICE_CORPUS", str(base))
    return base


def _cfg() -> Config:
    return Config(default_config_dict())


def _write(base, rows):
    (base / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _row(cid, label="uyanmaliydi", confidence="kesin", bucket="", dur=2.0):
    return {"id": cid, "path": f"audio/{cid}.wav", "dur": dur, "label": label, "bucket": bucket,
            "confidence": confidence, "labeled_by": "auto", "ts": 0.0, "state": {}, "orig": {"head": "alice saat kaç"},
            "note": ""}


# --------------------------------------------------------------------- replay
def test_replay_with_an_empty_corpus_points_to_import(corpus_home, out):
    assert vcli._replay(_cfg(), []) == 1
    assert "the corpus is empty" in out() and "alice voice corpus import" in out()


def _fake_replay(monkeypatch, rep):
    seen = {}

    def build(threshold=None):
        seen["threshold"] = threshold
        return SimpleNamespace(speaker_gate=SimpleNamespace(threshold=0.42))

    def evaluate(cases, va, runs=1):
        seen["cases"] = [c.id for c in cases]
        seen["runs"] = runs
        return rep

    monkeypatch.setattr(corpus_mod, "build_replay_assistant", build)
    monkeypatch.setattr(corpus_mod, "evaluate", evaluate)
    monkeypatch.setattr(corpus_mod, "format_report", lambda r, thr: f"report thr={thr} [not markup]")
    return seen


def test_replay_filters_cases_saves_results_and_passes_without_strong_false_wakes(corpus_home, monkeypatch, out):
    _write(corpus_home, [_row("a"), _row("b", label="uyanmamaliydi"), _row("c", confidence="zayif")])
    seen = _fake_replay(monkeypatch, {"false_wakes_strong": 0, "total": 2})
    assert vcli._replay(_cfg(), ["--label", "uyanmaliydi", "--strong", "--runs", "3", "--threshold", "0.5"]) == 0
    assert seen == {"threshold": 0.5, "cases": ["a"], "runs": 3}
    text = out()
    assert "replaying 1 recordings" in text
    assert "report thr=0.42 [not markup]" in text
    results = list((corpus_home / "results").glob("*.json"))
    assert len(results) == 1
    assert json.loads(results[0].read_text(encoding="utf-8")) == {"false_wakes_strong": 0, "total": 2}
    assert "details:" in text


def test_replay_fails_when_a_strong_case_wakes_by_mistake(corpus_home, monkeypatch, out):
    _write(corpus_home, [_row("a"), _row("b", label="uyanmamaliydi")])
    seen = _fake_replay(monkeypatch, {"false_wakes_strong": 1})
    assert vcli._replay(_cfg(), []) == 1
    assert seen["cases"] == ["a", "b"] and seen["threshold"] is None and seen["runs"] == 1


def test_replay_with_a_label_that_matches_nothing(corpus_home, out):
    _write(corpus_home, [_row("a")])
    assert vcli._replay(_cfg(), ["--label", "belirsiz"]) == 1
    assert "the corpus is empty" in out()


# -------------------------------------------------------------- corpus label
def test_corpus_label_plays_each_recording_and_saves_the_answers(corpus_home, monkeypatch, out):
    _write(corpus_home, [
        _row("pos", confidence="zayif"),
        _row("other", label="uyanmaliydi", confidence="zayif", bucket="baska-konusmaci"),
        _row("speech", label="uyanmaliydi", confidence="zayif", bucket="pozitif"),
        _row("misheard", label="uyanmamaliydi", confidence="zayif"),
        _row("skipped", confidence="zayif"),
        _row("never", confidence="zayif"),
    ])
    monkeypatch.setattr(corpus_mod, "to_label", lambda cases: list(cases))
    played = []
    monkeypatch.setattr(corpus_mod, "play", lambda path: played.append(path.name))
    # "t" plays the first one again; then e, h, h, m, s; "q" stops before the last one.
    answers = iter(["T", "eh", "h", "h", "m", "s", "q"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert vcli._corpus(_cfg(), ["label"]) == 0
    assert played == ["pos.wav", "pos.wav", "other.wav", "speech.wav", "misheard.wav", "skipped.wav", "never.wav"]
    by_id = {c.id: c for c in corpus_mod.load_manifest()}
    assert (by_id["pos"].label, by_id["pos"].bucket, by_id["pos"].confidence) == ("uyanmaliydi", "pozitif", "kesin")
    assert by_id["pos"].labeled_by == "kullanıcı"
    # A recording that was not meant for ALICE keeps a "someone else" or "no speech" bucket, otherwise it becomes
    # negative speech.
    assert (by_id["other"].label, by_id["other"].bucket) == ("uyanmamaliydi", "baska-konusmaci")
    assert (by_id["speech"].label, by_id["speech"].bucket) == ("uyanmamaliydi", "negatif-konusma")
    assert (by_id["misheard"].label, by_id["misheard"].bucket) == ("yanlis_dokum", "pozitif")
    assert by_id["skipped"].confidence == "zayif" and by_id["never"].confidence == "zayif"
    text = out()
    assert "pos  2.0 s  current label: uyanmaliydi (zayif)  heard: alice saat kaç" in text


# -------------------------------------------------------------------- latency
def test_latency_prints_the_summary(monkeypatch, out):
    from alice.voice import latency

    days = []
    monkeypatch.setattr(latency, "summary", lambda d: days.append(d) or "direct: 12 turns, median 0.9 s [x]")
    assert vcli._latency(_cfg(), ["--days", "2.5"]) == 0
    assert days == [2.5]
    text = out()
    assert "Voice mode latency (last 2.5 days" in text
    assert "direct: 12 turns, median 0.9 s [x]" in text


def test_latency_without_records(monkeypatch, out):
    from alice.voice import latency

    monkeypatch.setattr(latency, "summary", lambda d: "")
    assert vcli._latency(_cfg(), []) == 0
    assert "last 7 days" in out() and "no records yet" in out()


# ----------------------------------------------------------------- mic test
def test_mic_test_without_sounddevice_explains_the_install(monkeypatch, out):
    from alice.voice import audio

    def missing():
        raise ModuleNotFoundError("No module named 'sounddevice'", name="sounddevice")

    monkeypatch.setattr(audio, "Microphone", missing)
    assert vcli._test(_cfg(), []) == 1
    assert "sounddevice is not installed" in out() and 'pip install "alice-harness[voice]"' in out()


# --------------------------------------------------------------- record one
class _Audio:
    def __init__(self, seconds, pcm=b"\x01\x02", rate=16000):
        self.seconds = seconds
        self.pcm = pcm
        self.rate = rate


def test_record_one_skips_short_sounds_and_returns_the_first_full_utterance(monkeypatch):
    from alice.voice import listen

    seen = {}

    def utterances(frames, vad, end_silence, max_seconds, stop):
        seen.update(end_silence=end_silence, max_seconds=max_seconds, stopped=stop())
        assert next(frames) == b"frame"
        yield _Audio(0.4)
        yield _Audio(1.5, pcm=b"long")
        yield _Audio(3.0)

    monkeypatch.setattr(listen, "utterances", utterances)
    mic = SimpleNamespace(read=lambda: b"frame")
    got = vcli._record_one(mic, vad=object())
    assert got is not None and got.pcm == b"long"
    assert seen == {"end_silence": 0.8, "max_seconds": 12, "stopped": False}


def test_record_one_returns_none_when_nothing_long_enough_is_heard(monkeypatch):
    from alice.voice import listen

    monkeypatch.setattr(listen, "utterances", lambda frames, vad, **kw: iter([_Audio(0.2), _Audio(0.9)]))
    assert vcli._record_one(SimpleNamespace(read=lambda: b""), vad=object(), seconds=0.0) is None


# -------------------------------------------------------------------- enroll
def test_enroll_off_removes_the_voiceprint(out):
    from alice.voice import speaker_id as sid

    path = sid.profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    assert vcli._enroll(_cfg(), ["--off"]) == 0
    assert not path.exists()
    assert "voice recognition off" in out()
    assert vcli._enroll(_cfg(), ["--off"]) == 0
    assert "already off: no voiceprint saved." in out()


def test_enroll_without_sherpa_onnx(monkeypatch, out):
    from alice.voice import speaker_id as sid

    monkeypatch.setattr(sid, "available", lambda: False)
    assert vcli._enroll(_cfg(), []) == 1
    assert "sherpa-onnx is not installed" in out()


def test_enroll_when_the_model_cannot_be_prepared(monkeypatch, out):
    from alice.voice import speaker_id as sid

    monkeypatch.setattr(sid, "available", lambda: True)

    def download(emit):
        emit("downloading [the model]")
        raise OSError("ağ yok")

    monkeypatch.setattr(sid, "download_model", download)
    assert vcli._enroll(_cfg(), []) == 1
    text = out()
    assert "downloading [the model]" in text
    assert "could not prepare the voice recognition model: ağ yok" in text


class _Mic:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _enroll_fakes(monkeypatch, recordings, *, consistency=0.8, recognized=True, mic: Any = _Mic):
    from alice.voice import audio, listen
    from alice.voice import speaker_id as sid

    monkeypatch.setattr(sid, "available", lambda: True)
    monkeypatch.setattr(sid, "download_model", lambda emit: None)
    monkeypatch.setattr(sid, "Embedder", lambda: SimpleNamespace(embed=lambda pcm, rate: [float(len(pcm)), float(rate)]))
    monkeypatch.setattr(sid, "enroll_sentences", lambda: ["bir", "iki", "üç"])
    monkeypatch.setattr(sid, "ENROLL_SENTENCES", ["bir", "iki", "üç"])
    monkeypatch.setattr(audio, "Microphone", mic)
    monkeypatch.setattr(listen, "VAD", lambda: "vad")
    saved = []

    def save_profile(embeddings):
        saved.append(list(embeddings))
        return {"threshold": 0.61, "consistency": consistency}

    monkeypatch.setattr(sid, "save_profile", save_profile)

    class Gate:
        def __init__(self, prof, emb):
            self.threshold = prof["threshold"]
            self.last_score = 0.0

        def check(self, pcm, rate):
            self.last_score = 0.77 if recognized else 0.30
            return recognized

    monkeypatch.setattr(sid, "SpeakerGate", Gate)
    it = iter(recordings)
    monkeypatch.setattr(vcli, "_record_one", lambda mic, vad: next(it))
    return saved


def test_enroll_when_the_microphone_does_not_open(monkeypatch, out):
    def broken():
        raise OSError("aygıt meşgul")

    _enroll_fakes(monkeypatch, [], mic=broken)
    assert vcli._enroll(_cfg(), []) == 1
    assert "could not open the microphone: aygıt meşgul" in out()


def test_enroll_asks_again_once_and_stops_without_enough_recordings(monkeypatch, out):
    # Sentence 1: heard on the second try. Sentence 2: missed twice. Sentence 3: missed twice.
    saved = _enroll_fakes(monkeypatch, [None, _Audio(2.0), None, None, None, None])
    assert vcli._enroll(_cfg(), []) == 1
    text = out()
    assert text.count("didn't hear it, read it again") == 5
    assert "got it (2.0 s)" in text
    assert "not enough recordings" in text
    assert saved == []


def test_enroll_saves_the_voiceprint_and_tries_it(monkeypatch, out):
    saved = _enroll_fakes(monkeypatch, [_Audio(2.0, pcm=b"aa"), _Audio(3.0, pcm=b"bbb"), _Audio(1.5, pcm=b"c"),
                                        _Audio(2.0)])
    assert vcli._enroll(_cfg(), []) == 0
    assert saved == [[[2.0, 16000.0], [3.0, 16000.0], [1.0, 16000.0]]]
    text = out()
    assert "1/3" in text and "3/3" in text
    assert "your voice is saved (3 sentences, threshold 0.61, consistency 0.80)" in text
    assert "don't sound much alike" not in text
    assert "similarity 0.77 (threshold 0.61): recognized you" in text
    assert "alice voice enroll --off" in text


def test_enroll_warns_about_inconsistent_recordings_and_a_failed_try(monkeypatch, out):
    _enroll_fakes(monkeypatch, [_Audio(2.0), _Audio(2.0), _Audio(2.0), _Audio(2.0)], consistency=0.4, recognized=False)
    assert vcli._enroll(_cfg(), []) == 0
    text = out()
    assert "don't sound much alike" in text
    assert "similarity 0.30 (threshold 0.61): didn't recognize you" in text


def test_enroll_skips_the_try_when_nothing_is_heard(monkeypatch, out):
    _enroll_fakes(monkeypatch, [_Audio(2.0), _Audio(2.0), _Audio(2.0), None])
    assert vcli._enroll(_cfg(), []) == 0
    text = out()
    assert "your voice is saved" in text and "similarity" not in text
    assert "A running ALICE uses the new voiceprint right away" in text
