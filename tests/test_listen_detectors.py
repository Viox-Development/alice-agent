"""Tests for the model-backed speech and wake-word detectors.

The real detectors need ONNX models and microphones. These tests build the objects
without __init__ and inject fake sessions/models so the buffering, threshold and
reset logic is covered on every platform.
"""

import pytest

np = pytest.importorskip("numpy")  # comes with the voice extras; not installed in CI

import alice.voice.listen as listen
from alice.voice.listen import SileroVAD, WakeWord, make_vad


def _frame(samples: int) -> bytes:
    """A 16 kHz int16 PCM frame with the given number of samples."""
    return np.zeros(samples, dtype="<i2").tobytes()


def _fake_silero(prob: float):
    v = SileroVAD.__new__(SileroVAD)
    v._np = np
    v.threshold = 0.5
    v.boost = 1.0
    v.noise = 0.0
    v.prob = 0.0
    v._h = np.zeros((1, 1, 128), dtype="float32")
    v._c = np.zeros((1, 1, 128), dtype="float32")
    v._ctx = np.zeros(SileroVAD.CONTEXT, dtype="float32")
    v._buf = np.zeros(0, dtype="float32")
    calls = []

    class FakeSession:
        def run(self, _output_names, feed):
            calls.append({k: np.array(v) for k, v in feed.items()})
            return [[[prob]], v._h, v._c]

    v._s = FakeSession()
    return v, calls


class TestSileroVAD:
    def test_short_frame_does_not_call_model(self):
        v, calls = _fake_silero(0.9)
        assert v.is_speech(_frame(SileroVAD.CHUNK - 1)) is False
        assert calls == []
        assert v.prob == 0.0

    def test_full_chunk_calls_model_once(self):
        v, calls = _fake_silero(0.9)
        assert v.is_speech(_frame(SileroVAD.CHUNK)) is True
        assert len(calls) == 1
        assert calls[0]["input"].shape == (1, SileroVAD.CHUNK + SileroVAD.CONTEXT)

    def test_probability_passes_at_default_boost_but_not_while_speaking(self):
        v, _ = _fake_silero(0.6)
        v.boost = 1.0
        assert v.is_speech(_frame(SileroVAD.CHUNK)) is True
        v.boost = 2.5
        assert v.is_speech(_frame(SileroVAD.CHUNK)) is False

    def test_model_state_and_context_are_kept_between_calls(self):
        v, calls = _fake_silero(0.2)
        first = np.arange(SileroVAD.CHUNK, dtype="<i2")
        assert v.is_speech(first.tobytes()) is False
        ctx_after_first = v._ctx.copy()
        assert np.array_equal(ctx_after_first, first[-SileroVAD.CONTEXT:].astype("float32") / 32768.0)
        v.is_speech(_frame(SileroVAD.CHUNK))
        assert len(calls) == 2
        assert np.array_equal(calls[1]["input"][0, : SileroVAD.CONTEXT], ctx_after_first)
        assert np.array_equal(v._ctx, np.zeros(SileroVAD.CONTEXT, dtype="float32"))

    def test_two_chunks_in_one_frame_are_both_evaluated(self):
        v, calls = _fake_silero(0.9)
        v.is_speech(_frame(SileroVAD.CHUNK * 2))
        assert len(calls) == 2


class TestMakeVad:
    def test_falls_back_to_vad_when_silero_fails(self, monkeypatch):
        class FakeSilero:
            def __init__(self):
                raise RuntimeError("no onnx model")

        class FakeVAD:
            def __init__(self, aggressiveness=2):
                self.aggressiveness = aggressiveness

        monkeypatch.setattr(listen, "SileroVAD", FakeSilero)
        monkeypatch.setattr(listen, "VAD", FakeVAD)
        vad = make_vad(3)
        assert isinstance(vad, FakeVAD)
        assert vad.aggressiveness == 3

    def test_prefers_silero_when_it_loads(self, monkeypatch):
        sentinel = object()

        class FakeSilero:
            def __new__(cls):
                return sentinel

        class FakeVAD:
            def __init__(self, aggressiveness=2):
                raise AssertionError("VAD should not be constructed")

        monkeypatch.setattr(listen, "SileroVAD", FakeSilero)
        monkeypatch.setattr(listen, "VAD", FakeVAD)
        assert make_vad() is sentinel


def _fake_wakeword(scores_by_call):
    w = WakeWord.__new__(WakeWord)
    w.threshold = 0.5
    w._buf = b""
    calls = []
    resets = []

    class FakeModel:
        def predict(self, _samples):
            scores = scores_by_call[min(len(calls), len(scores_by_call) - 1)]
            calls.append(list(scores))
            return scores

        def reset(self):
            resets.append(True)

    w.model = FakeModel()
    return w, calls, resets


class TestWakeWord:
    def test_short_frame_does_not_call_model(self):
        w, calls, resets = _fake_wakeword([{"hey_alice": 0.9}])
        assert w.detect(_frame(1280 - 1)) is False
        assert calls == []
        assert resets == []

    def test_hit_above_threshold_resets_model(self):
        w, calls, resets = _fake_wakeword([{"hey_alice": 0.7}])
        assert w.detect(_frame(1280)) is True
        assert len(calls) == 1
        assert len(resets) == 1

    def test_miss_below_threshold_does_not_reset(self):
        w, calls, resets = _fake_wakeword([{"hey_alice": 0.1}])
        assert w.detect(_frame(1280)) is False
        assert len(calls) == 1
        assert resets == []

    def test_remainder_is_combined_with_next_frame(self):
        w, calls, resets = _fake_wakeword([{"hey_alice": 0.1}, {"hey_alice": 0.9}])
        assert w.detect(_frame(1280 + 64)) is False
        assert len(calls) == 1
        assert w.detect(_frame(1280 - 64)) is True
        assert len(calls) == 2
        assert w._buf == b""
        assert len(resets) == 1

    @pytest.mark.parametrize("score,expected", [(0.49, False), (0.5, True)])
    def test_threshold_is_inclusive(self, score, expected):
        w, _, _ = _fake_wakeword([{"hey_alice": score}])
        assert w.detect(_frame(1280)) is expected
