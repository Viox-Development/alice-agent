"""File name search matches Turkish names whatever the case of İ, and names that macOS keeps decomposed."""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from alice.tools import findfiles as ff


def nfd(text: str) -> str:
    return unicodedata.normalize("NFD", text)


@pytest.mark.parametrize(
    "name, query",
    [
        ("İstanbul staj.pdf", "istanbul"),
        ("istanbul staj.pdf", "İstanbul"),
        ("İZMİR Raporu.docx", "izmir rapor"),
        ("İstanbul.pdf", "İSTANBUL"),
        (nfd("Ödev şablon.docx"), "şablon"),
        ("Ödev şablon.docx", nfd("ödev ŞABLON")),
        (nfd("Çiğdem İş Başvurusu.pdf"), "çiğdem iş başvuru"),
    ],
)
def test_turkish_and_decomposed_names_match(name, query):
    assert ff._match(Path(name), query, "")


@pytest.mark.parametrize(
    "name, query",
    [("İstanbul.pdf", "ankara"), ("staj.pdf", "staj mektup"), (nfd("şablon.docx"), "sablon")],
)
def test_other_words_still_do_not_match(name, query):
    assert not ff._match(Path(name), query, "")


def test_search_finds_a_decomposed_file_name(tmp_path):
    (tmp_path / nfd("Ödev şablon.docx")).write_text("x", encoding="utf-8")
    (tmp_path / "İstanbul staj.pdf").write_text("x", encoding="utf-8")
    assert len(ff.search("şablon", roots=[tmp_path])) == 1
    assert len(ff.search("istanbul", roots=[tmp_path])) == 1


def test_kind_filter_still_applies():
    assert not ff._match(Path("İstanbul.docx"), "istanbul", "pdf")
    assert ff._match(Path("İstanbul.pdf"), "istanbul", "pdf")
