"""ALICE Live tells the time and the date from this computer's clock, with no model and no tool (#1586)."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from alice.app import live_voice
from alice.voice import clock
from tests.test_live_direct_voice import Server, ask

NOW = datetime(2026, 12, 21, 14, 5)  # a Monday


@pytest.mark.parametrize("words, told", [
    ("Saat kaç?", "Saat 14:05."), ("saat kaç oldu ya", "Saat 14:05."), ("Alice şu an saat kaç acaba?", "Saat 14:05."),
    ("saati söyler misin", "Saat 14:05."), ("SAAT KAÇ", "Saat 14:05."),
    ("what time is it?", "It's 14:05."), ("What's the time right now", "It's 14:05."),
    ("can you tell me what time it is", "It's 14:05."),
    ("bugün günlerden ne?", "Bugün 21 Aralık 2026, Pazartesi."), ("bugün hangi gün", "Bugün 21 Aralık 2026, Pazartesi."),
    ("bugün ayın kaçı", "Bugün 21 Aralık 2026, Pazartesi."), ("hangi gündeyiz", "Bugün 21 Aralık 2026, Pazartesi."),
    ("yarın günlerden ne", "Yarın 22 Aralık 2026, Salı."), ("dün günlerden neydi", "Dün 20 Aralık 2026, Pazar."),
    ("what day is it today?", "Today is Monday, December 21, 2026."),
    ("what's the date tomorrow?", "Tomorrow is Tuesday, December 22, 2026."),
    ("what's tomorrow's date", "Tomorrow is Tuesday, December 22, 2026."),
    ("what is today's date", "Today is Monday, December 21, 2026."),
])
def test_a_plain_question_is_answered(words, told):
    assert clock.answer(words, NOW) == told


@pytest.mark.parametrize("words", [
    "", "saat", "Tokyo'da saat kaç", "saat kaçta kalkıyor", "maç saat kaçta", "saat kaç oldu da gelmedi", "saat 5'te uyandır",
    "yarın günlerden ne ve hava nasıl", "what time is it in Tokyo", "what time is the match", "what's the date of Easter",
    "what day is Christmas", "bugün ne günü kutlanıyor", "saat kaç, bir de müzik aç", "bugün hava nasıl", "cuma ayın kaçı",
    "saat kaça kadar açık", "doğum günüm hangi gün",
])
def test_anything_more_is_for_the_model(words):
    assert clock.answer(words, NOW) == ""


def test_the_turn_ends_with_the_time_in_every_mode():
    from alice.modes.policy import set_mode

    chat = NS(agent=NS(tools={"reflex": 1}), ctx=NS(state={}, config=None))
    for mode in ("drive", "guide", "dry_run", "background"):
        set_mode(chat.ctx, mode)
        first = live_voice.first_step(chat, "saat kaç?")
        assert first["content"].startswith("Saat ") and not first.get("tool_calls"), mode


def test_a_spoken_question_does_not_wait_for_the_model():
    d = ask(Server(words="Saat kaç?"))  # the model never answers
    assert d.text.startswith("Saat ") and d.call is None and d.words == "Saat kaç?"
