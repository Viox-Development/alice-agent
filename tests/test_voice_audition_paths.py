"""Edge paths of ``alice.voice.audition``: the default folder, model notes, errors with no message, a broken
results.json and the page in the interface language."""

from __future__ import annotations

import json

import pytest

from alice import i18n
from alice.config import alice_home
from alice.voice import audition
from alice.voice.audio import Audio
from alice.voice.audition import render, run_audition


class Eng:
    """A voice engine whose synth answers from a list: an Audio, or an exception to raise."""

    def __init__(self, name, *answers, model=""):
        self.name, self.answers, self.calls = name, list(answers), []
        if model:
            self.last_model, self.last_format = model, "director"

    def synth(self, text, emotion="calm"):
        self.calls.append(emotion)
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


def _audio():
    return Audio(b"\0" * 32, 16000)


@pytest.fixture
def tr():
    i18n.set_language("tr")
    yield
    i18n.set_language(None)


def test_audition_dir_is_under_alice_home():
    assert audition.audition_dir() == alice_home() / "voice" / "audition"


def test_runs_in_the_default_folder_and_notes_the_model():
    page = run_audition([Eng("gemini:Kore", _audio(), model="gemini-tts")], ["calm"])
    assert page == audition.audition_dir() / "index.html"
    row = json.loads((page.parent / "results.json").read_text(encoding="utf-8"))["gemini:Kore"]
    assert row == {"calm": "gemini_Kore_calm.wav", "calm@": "gemini-tts · director"}
    assert "<code>gemini-tts · director</code>" in page.read_text(encoding="utf-8")


@pytest.mark.parametrize("error", [TimeoutError(), RuntimeError("  "), RuntimeError("\n")])
def test_an_error_with_no_message_is_named_by_its_type(tmp_path, error):
    emitted = []
    eng = Eng("chatterbox", error)
    run_audition([eng, Eng("edge", _audio())], ["calm"], out=tmp_path, emit=emitted.append)
    # It used to raise IndexError and stop the run, so the next engine was never tried.
    row = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert row["chatterbox"] == {"calm": "!" + type(error).__name__} and row["edge"] == {"calm": "edge_calm.wav"}
    assert f"  skipped: {type(error).__name__}" in emitted


def test_a_long_error_keeps_its_first_line(tmp_path):
    eng = Eng("chatterbox", RuntimeError("first " + "x" * 300 + "\nsecond"))
    run_audition([eng], ["calm"], out=tmp_path)
    err = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))["chatterbox"]["calm"]
    assert err.startswith("!first ") and len(err) == 161 and "second" not in err


@pytest.mark.parametrize("old", ["[1, 2]", '"text"', '{"chatterbox": ["calm"]}', '{"chatterbox": {"calm": 5, "happy": null}}'])
def test_a_broken_results_file_is_skipped(tmp_path, old):
    (tmp_path / "results.json").write_text(old, encoding="utf-8")
    page = run_audition([Eng("edge", _audio())], ["calm"], out=tmp_path)  # used to raise AttributeError
    results = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert results["edge"] == {"calm": "edge_calm.wav"} and page.is_file()
    assert all(isinstance(f, str) for row in results.values() for f in row.values())


def test_good_rows_of_an_old_results_file_still_merge(tmp_path):
    old = {"chatterbox": {"calm": "chatterbox_calm.wav"}, "edge": {"calm": "!timeout"}, "bad": 3}
    (tmp_path / "results.json").write_text(json.dumps(old), encoding="utf-8")
    run_audition([Eng("edge", _audio())], ["calm"], out=tmp_path)
    results = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert results == {"edge": {"calm": "edge_calm.wav"}, "chatterbox": {"calm": "chatterbox_calm.wav"}}


def test_minute_quota_wait_is_said_in_the_interface_language(tmp_path, tr):
    from alice.voice.tts import QuotaError

    emitted, waits = [], []
    eng = Eng("gemini:Kore", QuotaError("per-minute quota", 5, False), _audio())
    run_audition([eng], ["calm"], out=tmp_path, emit=emitted.append, sleep=waits.append)
    assert waits == [6] and "  per-minute quota; bekleniyor" in emitted


def test_the_page_is_in_the_interface_language(tr):
    page = render({"edge": {"calm": "edge_calm.wav"}}, ["calm"])
    assert '<html lang="tr">' in page and "<title>ALICE ses seçimi</title>" in page
    assert "<h1>ALICE için ses seç</h1>" in page and "<th>aday</th>" in page


def test_the_page_in_english_escapes_names():
    page = render({"<b>x</b>": {"calm": "!a <script>"}}, ["calm"])
    assert '<html lang="en">' in page and "<title>ALICE voice selection</title>" in page
    assert "<th>candidate</th>" in page and "<script>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page
