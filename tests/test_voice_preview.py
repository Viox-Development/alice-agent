"""Voice-tab preview sample: language-specific text and cache key (#540)."""

from types import SimpleNamespace

from alice.app.server import AppState


def test_voice_preview_text_follows_language_with_english_fallback():
    assert AppState.preview_text("tr").startswith("Selam, ben Alice.")
    assert AppState.preview_text("en").startswith("Hi, I'm Alice.")
    assert AppState.preview_text("de") == AppState.preview_text("en")
    assert AppState.preview_text("") == AppState.preview_text("en")


def test_voice_preview_cache_is_per_voice_and_language(tmp_path, monkeypatch):
    from alice.app import server

    monkeypatch.setattr(server, "alice_home", lambda: tmp_path)
    en = AppState.preview_path("Kore", "en")
    tr = AppState.preview_path("Kore", "tr")
    other = AppState.preview_path("Aoede", "en")
    assert en.name == "Kore-en.wav" and tr.name == "Kore-tr.wav" and other.name == "Aoede-en.wav"
    assert len({en, tr, other}) == 3


def test_voice_preview_sends_language_sample_and_writes_cache(tmp_path, monkeypatch):
    """Exercise voice_preview itself: the text sent to TTS and the file written per language (#540)."""
    from alice.app import server
    from alice.voice import tts as tts_module

    monkeypatch.setattr(server, "alice_home", lambda: tmp_path)

    sent: list[tuple[str, str]] = []

    class FakeAudio:
        def to_wav(self):
            return b"RIFF-fake-wav"

    class FakeTTS:
        def synth(self, text, style):
            sent.append((text, style))
            return FakeAudio()

    monkeypatch.setattr(tts_module, "make_cloud", lambda cfg, model: FakeTTS())

    state = AppState.__new__(AppState)
    state.cfg = SimpleNamespace(data={"voice": {"language": "en"}})
    assert state.voice_preview("Kore")["ok"] is True
    assert sent[0][0].startswith("Hi, I'm Alice. What are we doing today?")
    assert sent[0][1] == "happy"
    en_path = tmp_path / "voice" / "previews" / "Kore-en.wav"
    assert en_path.is_file() and en_path.read_bytes() == b"RIFF-fake-wav"

    state.cfg = SimpleNamespace(data={"voice": {"language": "tr"}})
    assert state.voice_preview("Kore")["ok"] is True
    assert sent[1][0].startswith("Selam, ben Alice.")
    tr_path = tmp_path / "voice" / "previews" / "Kore-tr.wav"
    assert tr_path.is_file() and tr_path.read_bytes() == b"RIFF-fake-wav"
    assert len(sent) == 2  # a change of speech language generated its own sample
