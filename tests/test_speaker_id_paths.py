"""Edge paths in alice/voice/speaker_id.py: the model download, the sherpa-onnx embedder (faked through sys.modules),
broken profile files and the learning bank's write errors. Nothing here downloads a model or opens a microphone."""
from __future__ import annotations

import io
import json
import sys
import types
from pathlib import Path

import pytest

from alice.voice import speaker_id as sid


@pytest.fixture(autouse=True)
def voice_home(tmp_path, monkeypatch):
    monkeypatch.setattr(sid, "voice_dir", lambda: tmp_path)
    return tmp_path


class _Embedder:
    def embed(self, pcm, rate=16000):
        return [1.0, 0.0, 0.0]


# ------------------------------------------------------------------ the package and the model
def test_available_is_false_without_sherpa_onnx(monkeypatch):
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    assert sid.available() is False
    monkeypatch.setitem(sys.modules, "sherpa_onnx", types.ModuleType("sherpa_onnx"))
    assert sid.available() is True


class _Download(io.BytesIO):
    def __init__(self, data: bytes, length: str | None):
        super().__init__(data)
        self.headers = {"Content-Length": length} if length is not None else {}


def test_download_model_writes_through_a_part_file_and_reports_progress(monkeypatch):
    data = b"m" * 600_000
    seen: list = []
    monkeypatch.setattr(sid.urllib.request, "urlopen", lambda url, timeout: _Download(data, str(len(data))))
    lines: list[str] = []
    path = sid.download_model(emit=lines.append, progress=lambda done, total: seen.append((done, total)))
    assert path == sid.model_path() and path.read_bytes() == data
    assert not path.with_suffix(".part").exists()
    assert seen[-1] == (len(data), len(data)) and len(seen) == 3
    assert lines == [f"downloading the voice recognition model (~40 MB): {sid.MODEL_NAME}"]


def test_download_model_keeps_a_model_that_is_already_there(monkeypatch):
    sid.model_path().parent.mkdir(parents=True)
    sid.model_path().write_bytes(b"x" * 1_000_001)
    monkeypatch.setattr(sid.urllib.request, "urlopen", lambda *a, **k: pytest.fail("no download expected"))
    assert sid.download_model() == sid.model_path()


def test_download_model_with_an_unknown_length_and_a_broken_one_left_behind(monkeypatch):
    sid.model_path().parent.mkdir(parents=True)
    sid.model_path().write_bytes(b"half")  # an earlier copy too small to be a model
    seen: list = []
    monkeypatch.setattr(sid.urllib.request, "urlopen", lambda url, timeout: _Download(b"abc", None))
    sid.download_model(progress=lambda done, total: seen.append((done, total)))
    assert sid.model_path().read_bytes() == b"abc" and seen == [(3, 0)]


class _Stream:
    def __init__(self):
        self.got: list = []
        self.finished = False

    def accept_waveform(self, rate, floats):
        self.got.append((rate, floats))

    def input_finished(self):
        self.finished = True


class _Extractor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.streams: list[_Stream] = []

    def create_stream(self):
        st = _Stream()
        self.streams.append(st)
        return st

    def compute(self, st):
        assert st.finished
        return (0.5, 0.25)


def test_embedder_loads_the_model_and_turns_pcm_into_a_vector(monkeypatch):
    so = types.ModuleType("sherpa_onnx")
    so.SpeakerEmbeddingExtractorConfig = lambda model, num_threads: {"model": model, "threads": num_threads}
    so.SpeakerEmbeddingExtractor = _Extractor
    monkeypatch.setitem(sys.modules, "sherpa_onnx", so)
    e = sid.Embedder()
    assert e._ex.cfg == {"model": str(sid.model_path()), "threads": 1}
    assert sid.Embedder(Path("own.onnx"))._ex.cfg["model"] == "own.onnx"
    assert e.embed(b"\x00\x40\x00\xc0", 8000) == [0.5, 0.25]
    rate, floats = e._ex.streams[0].got[0]
    assert rate == 8000 and floats == [0.5, -0.5]


# ------------------------------------------------------------------ broken profiles
@pytest.mark.parametrize("vector", ["abc", {"a": 1}, [], [1.0, "x"], [True, False], None])
def test_a_profile_whose_vector_is_not_numbers_counts_as_missing(vector):
    sid.profile_path().write_text(json.dumps({"vector": vector, "threshold": 0.5}), encoding="utf-8")
    assert sid.load_profile() is None
    g = sid.SpeakerGate(path=sid.profile_path(), make_embedder=_Embedder)
    assert not g.active and g.check(b"\1\0" * 16000)


@pytest.mark.parametrize("threshold", ["high", [0.5], {"v": 1}])
def test_a_threshold_that_is_not_a_number_falls_back_to_the_lowest(threshold):
    sid.profile_path().write_text(json.dumps({"vector": [1.0, 0.0], "threshold": threshold}), encoding="utf-8")
    g = sid.SpeakerGate(path=sid.profile_path(), make_embedder=_Embedder)
    assert g.active and g.threshold == sid.THRESHOLD_RANGE[0]


def test_ensure_embedder_without_a_way_to_make_one():
    logs: list[str] = []
    g = sid.SpeakerGate({"vector": [1.0, 0.0, 0.0]}, log=logs.append)
    assert g._ensure_embedder() is False and not g.usable()
    assert g.last_note == "the model can't be loaded, not checked"
    assert logs == ["voice recognition: the model can't be loaded"]  # said once


def test_ensure_embedder_reports_a_model_that_cannot_start(monkeypatch):
    monkeypatch.setattr(sid, "available", lambda: True)
    sid.model_path().parent.mkdir(parents=True)
    sid.model_path().write_bytes(b"x")

    def broken():
        raise RuntimeError("bad onnx file")

    logs: list[str] = []
    g = sid.SpeakerGate({"vector": [1.0, 0.0, 0.0]}, make_embedder=broken, log=logs.append)
    assert g.check(b"\1\0" * 16000) is True
    assert g.last_note == "could not start voice recognition: bad onnx file, not checked"
    assert logs == ["voice recognition: could not start voice recognition: bad onnx file"]


# ------------------------------------------------------------------ learning bank
def _learning_gate(path: Path) -> sid.SpeakerGate:
    sid.save_profile([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]], path)
    return sid.SpeakerGate(path=path, embedder=_Embedder())


def test_learn_needs_a_profile_file_and_an_embedding():
    g = sid.SpeakerGate({"vector": [1.0, 0.0, 0.0]}, embedder=_Embedder())
    assert g.learn([1.0, 0.0, 0.0], 1.0, sure=True) is False  # no file to write to
    g = _learning_gate(sid.profile_path())
    assert g.learn(None, 1.0, sure=True) is False


def test_learn_reports_a_profile_that_cannot_be_written(monkeypatch):
    logs: list[str] = []
    g = _learning_gate(sid.profile_path())
    g.log = logs.append

    def read_only(data, path):
        raise PermissionError("read-only")

    monkeypatch.setattr(sid, "_write_profile", read_only)
    assert g.learn([1.0, 0.0, 0.0], 1.0, sure=True) is False
    assert logs == ["voice recognition profile could not be updated: read-only"]


def test_forget_last_gives_up_when_the_profile_cannot_be_written(monkeypatch):
    g = _learning_gate(sid.profile_path())
    assert g.learn([1.0, 0.05, 0.0], 1.0, sure=True) is True

    def read_only(data, path):
        raise PermissionError("read-only")

    monkeypatch.setattr(sid, "_write_profile", read_only)
    assert g.forget_last() is False
    assert len(g._profile["learned"]) == 1  # still there


def test_a_profile_that_is_not_an_object_counts_as_missing():
    sid.profile_path().write_text("[1, 2]", encoding="utf-8")
    assert sid.load_profile() is None
