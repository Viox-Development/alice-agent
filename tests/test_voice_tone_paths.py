"""Edge paths of ``alice.voice.tone``: Turkish suffixes in tone picking, and a stream that starts with a period."""

from __future__ import annotations

import pytest

from alice.voice.tone import SentenceSplitter, pick


@pytest.mark.parametrize("text", ["bingo bingo", "Yakıtın azaldı", "Yakıtsız kaldık", "Tehlikeli irtifa",
                                  "Acilen in", "DİKKAT çok sıcak"])
def test_flight_words_with_suffixes_are_urgent(text):
    assert pick(text, topic="flight") == "urgent"  # the suffixed forms used to be read calmly


def test_flight_words_outside_a_flight_are_not_urgent():
    assert pick("Yakıt iyi") == "calm"
    assert pick("Yakıtın azaldı", topic="game") == "calm"


@pytest.mark.parametrize("text", ["Derleme hatası var", "Hatalar düzeltilmedi", "Bir sorunu var", "Sorunlu dosya",
                                  "Uyarılar var", "BAŞARISIZ oldu", "Başarısızlık yaşandı"])
def test_trouble_words_with_suffixes_are_serious(text):
    assert pick(text) == "serious"


@pytest.mark.parametrize("text", ["Hatasız tamamlandı", "HATASIZ geçti", "Sorunsuz bitti"])
def test_the_less_suffix_is_good_news(text):
    assert pick(text) == "happy"  # "error-free" must not sound like an error


def test_bare_punctuation_is_not_spoken_as_a_sentence():
    s = SentenceSplitter(min_chars=1)
    # A period with no word before it ends the piece; the lone "." used to go to the voice engine.
    assert s.feed(". Merhaba dünya, nasılsın. ") == ["Merhaba dünya, nasılsın."]
    assert s.feed("...") == [] and s.flush() == []
    assert SentenceSplitter().feed("Bitti.\n...\nTamam, gidelim. ") == ["Bitti.", "Tamam, gidelim."]
