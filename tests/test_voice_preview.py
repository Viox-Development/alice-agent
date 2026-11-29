"""Voice-tab preview sample: language-specific text and cache key (#540)."""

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
