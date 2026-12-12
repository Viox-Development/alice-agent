"""A long new name cut at 20 characters doesn't keep a space at its end."""

from __future__ import annotations

from datetime import datetime

import pytest

from alice import buddy


def t(h: int) -> float:
    return datetime(2026, 11, 13, h, 0).timestamp()


@pytest.mark.parametrize(("value", "want"), [
    ("Kocaman Bir Isim Ki Uzun Oldu", "Kocaman Bir Isim Ki"),  # the 20th character is a space
    ("abcdefghijklmnopqrs tuv", "abcdefghijklmnopqrs"),
    ("  Pamuk  ", "Pamuk"),
    ("Kocamanbir   Isim  Ki Uzun", "Kocamanbir Isim Ki U"),
])
def test_rename_has_no_trailing_space(tmp_path, value, want):
    p = tmp_path / "buddy.json"
    assert buddy.act("rename", value, path=p, now=t(12)) == f"Its name is now {want}."
    assert buddy._load(p)["name"] == want


def test_model_name_has_no_trailing_space():
    from types import SimpleNamespace

    st: dict = {}
    reply = SimpleNamespace(text='{"name": "Kocaman Bir Isim Ki Uzun", "persona": "x"}')
    buddy._soul(st, buddy.roll("abc"), SimpleNamespace(chat=lambda *a, **kw: reply))
    assert st["name"] == "Kocaman Bir Isim Ki"
