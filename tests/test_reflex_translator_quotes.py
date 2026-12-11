"""The goal translator keeps quoted text at the edges of its answer intact."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.reflex.agent import make_translator


class FakeRouter:
    def __init__(self, text):
        self.text = text

    def chat(self, model, messages, **kwargs):
        return SimpleNamespace(text=self.text)


def translated(answer: str) -> str:
    return make_translator(FakeRouter(answer))("İndirilenler klasörünü aç")


@pytest.mark.parametrize("answer, expected", [
    ('Click "Kaydet"', 'Click "Kaydet"'),
    ('Click "Kaydet"\n', 'Click "Kaydet"'),
    ('"Kaydet" button, then close', '"Kaydet" button, then close'),
    ('"Kaydet" and "İptal"', '"Kaydet" and "İptal"'),
    ('Type "merhaba dünya" in "Notlar"', 'Type "merhaba dünya" in "Notlar"'),
])
def test_quoted_text_at_the_edges_keeps_both_quotes(answer, expected):
    assert translated(answer) == expected


@pytest.mark.parametrize("answer, expected", [
    ('"Open the Downloads folder"', "Open the Downloads folder"),
    ('  "Open the Downloads folder"  \n', "Open the Downloads folder"),
    ('" Open the Downloads folder "', "Open the Downloads folder"),
])
def test_quotes_wrapping_the_whole_answer_are_removed(answer, expected):
    assert translated(answer) == expected


@pytest.mark.parametrize("answer, expected", [
    ("  Open the folder ", "Open the folder"),
    ("Open 'hedef'", "Open 'hedef'"),
    ('"', '"'),
    ('""', ""),
])
def test_other_answers_only_lose_surrounding_space(answer, expected):
    assert translated(answer) == expected
