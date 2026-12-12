"""Edge paths of ``alice.voice.spoken_numbers``: zero and negative numbers, decimals with leading zeros, number
lists, and codes that start with zero."""

from __future__ import annotations

import pytest

from alice.voice.spoken_numbers import normalize, say_digits, say_int, say_ordinal


def test_zero_and_negative_numbers():
    assert say_int(0) == "sıfır"
    assert say_int(-42) == "eksi kırk iki"
    assert say_ordinal(0) == "sıfırıncı"


def test_decimal_digits_keep_their_leading_zeros():
    assert say_digits("05") == "sıfır beş"
    assert say_digits("25") == "yirmi beş"
    assert normalize("3,05 bar") == "üç virgül sıfır beş bar"


@pytest.mark.parametrize("text, spoken", [
    ("1,2,3", "bir, iki, üç"),
    ("Seçenek 1,2,3 var", "Seçenek bir, iki, üç var"),
    ("3,5,7", "üç, beş, yedi"),
    ("1.2,3", "bir nokta iki, üç"),
])
def test_a_list_of_numbers_is_not_glued_into_one(text, spoken):
    assert normalize(text) == spoken  # "1,2,3" used to be read as "yüz yirmi üç"


@pytest.mark.parametrize("text, spoken", [
    ("Kod 007", "Kod sıfır sıfır yedi"),
    ("0532", "sıfır beş yüz otuz iki"),
    ("000", "sıfır sıfır sıfır"),
    ("-007", "eksi sıfır sıfır yedi"),
    ("0", "sıfır"),
])
def test_codes_that_start_with_zero_keep_their_zeros(text, spoken):
    assert normalize(text) == spoken  # "007" used to be read as "yedi"


@pytest.mark.parametrize("text, spoken", [
    ("1.200 kg", "bin iki yüz kilo"),
    ("12,345,678", "on iki milyon üç yüz kırk beş bin altı yüz yetmiş sekiz"),
    ("1.234,56", "bin iki yüz otuz dört virgül elli altı"),
    ("0,5", "sıfır virgül beş"),
    ("3.12.1", "üç nokta on iki nokta bir"),
    ("15.10.2026", "on beş ekim iki bin yirmi altı"),
    ("05:30", "beş otuz"),
    ("3'te", "üçte"),
])
def test_the_existing_forms_still_read_the_same(text, spoken):
    assert normalize(text) == spoken
