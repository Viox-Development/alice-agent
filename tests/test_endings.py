"""The "ne zaman istersen buradayım" at the end of a live model's answers (alice/voice/endings.py)."""

from __future__ import annotations

import pytest

from alice.voice.endings import joined, shown


@pytest.mark.parametrize("said, left", [  # what real models said, 2026-12-26
    ("Rica ederim. Başka bir şeye ihtiyacın olursa buradayım.", "Rica ederim."),
    ("Lafı bile olmaz, ne zaman istersen buradayım.", "Lafı bile olmaz."),
    ("Rica ederim. Her zaman buradayım, ne zaman istersen.", "Rica ederim."),
    ("Süper. Başka bir şeye ihtiyacın olursa seslen.", "Süper."),
    ("Sure. Let me know if you need anything else.", "Sure."),
])
def test_an_answer_ends_when_it_is_said(said, left):
    assert shown(said) == left


@pytest.mark.parametrize("said", [
    "Buradayım.",  # "orada mısın?"
    "Ayarları açtım, başka bir şeyi seçmek istersen soldaki listeden bak.",
    "Kedi bence. İstersen köpeğe de bakarız, ama önce evin yerini düşün.",
    "Ağrı Dağı, 5137 metre. Nuh'un gemisi hikayesi ona bağlanır.",
    "",
])
def test_what_says_something_stays(said):
    assert shown(said) == said


def test_nothing_is_shown_that_is_taken_back_later():
    for said in ("Lafı bile olmaz, ne zaman istersen buradayım.", "Süper. Başka bir film daha var, onu aç.", "Rica ederim. Ne demek, iyi uykular."):
        whole = shown(said)
        for n in range(1, len(said) + 1):
            assert whole.startswith(shown(said[:n], whole=False)), said[:n]


def test_two_sentences_have_a_space_between_them():
    assert joined("Tekrar deniyorum.", "Oldu.") == "Tekrar deniyorum. Oldu."
    assert joined("Saat 3.", "5 metre") == "Saat 3.5 metre" and joined("Uzun ", "Bir") == "Uzun Bir"
