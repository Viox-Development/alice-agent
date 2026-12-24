"""Small, model-free tests for the voice corpus report helpers (#442).

Everything here is data in, data out: no microphone, no Whisper, no model and
nothing under the real ~/.alice. Paths come from pytest's tmp_path.
"""

import pytest

from alice.voice import corpus


def _row(id, expect, woke, *, confidence="guclu", bucket="", spk=None, dur=60.0, ms=900):
    return {
        "id": id, "label": "uyanmaliydi" if expect else "uyanmamaliydi",
        "bucket": bucket, "confidence": confidence, "expect": expect, "woke": woke,
        "reason": "test", "spk": spk, "unstable": False, "ms": ms, "dur": dur,
    }


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("uyanmaliydi", True),
        ("yanlis_dokum", True),
        ("uyanmamaliydi", False),
        ("belirsiz", None),
    ],
)
def test_expected_covers_every_label(label, expected):
    assert corpus.expected(corpus.Case("id", "audio/DAY/id.wav", 1.0, label)) is expected


def test_metrics_on_an_empty_corpus():
    rep = corpus.metrics([])
    assert rep["n"] == 0
    assert rep["false_wakes"] == [] and rep["false_wakes_strong"] == []
    assert rep["missed"] == [] and rep["neg"] == 0 and rep["pos"] == 0
    assert rep["p50_ms"] == 0 and rep["p95_ms"] == 0


def test_metrics_on_a_mixed_corpus():
    rows = [
        _row("miss", True, False),
        _row("hit", True, True),
        _row("false", False, True),
        _row("other", False, True, bucket="baska-konusmaci", spk=0.1),
        _row("good", False, False, confidence="kesin", spk=0.7),
        _row("unsure", None, True),
    ]
    rep = corpus.metrics(rows)
    assert rep["n"] == 6
    assert rep["pos"] == 2 and rep["neg"] == 3
    assert rep["missed"] == ["miss"]
    assert rep["false_wakes"] == ["false", "other"]
    assert rep["false_wakes_strong"] == ["false", "other"]
    assert rep["user_min"] == 0.7 and rep["other_max"] == 0.1
    assert rep["neg_hours"] == pytest.approx(3 * 60 / 3600)


def test_format_report_without_a_threshold():
    rows = [_row("hit", True, True)]
    text = corpus.format_report({**corpus.metrics(rows), "rows": rows})
    assert text.startswith("Corpus: 1 recording")
    assert "voice print threshold" not in text
    assert "Missed wakes   : 0/1" in text


def test_format_report_with_a_threshold():
    rows = [_row("hit", True, True), _row("false", False, True)]
    text = corpus.format_report({**corpus.metrics(rows), "rows": rows}, threshold=0.31)
    assert "voice print threshold" in text and "0.31" in text
    assert "False wakes    : 1/1" in text


def test_remove_an_existing_case_and_a_missing_one(tmp_path):
    audio = tmp_path / "audio" / "DAY"
    audio.mkdir(parents=True)
    (audio / "one.wav").write_bytes(b"wav")
    (audio / "two.wav").write_bytes(b"wav")
    cases = [
        corpus.Case("one", "audio/DAY/one.wav", 1.0, "uyanmaliydi"),
        corpus.Case("two", "audio/DAY/two.wav", 1.0, "uyanmamaliydi"),
    ]
    corpus.save_manifest(cases, tmp_path)

    got = corpus.remove("two", tmp_path)
    assert got is True
    assert [c.id for c in corpus.load_manifest(tmp_path)] == ["one"]
    assert not (audio / "two.wav").exists()
    assert (audio / "one.wav").exists()

    got = corpus.remove("two", tmp_path)
    assert got is False
    assert [c.id for c in corpus.load_manifest(tmp_path)] == ["one"]
