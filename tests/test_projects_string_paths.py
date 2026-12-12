"""`[projects] paths = "D:/Oyunlar"` (a string, not a list) must mean that one folder. Iterating the string gave one
root per character, so "/" made the scan start at the file system root."""

from __future__ import annotations

import types

import pytest

from alice import projects as pj


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(pj.Path, "home", classmethod(lambda cls: h))
    monkeypatch.chdir(tmp_path)
    return h


def cfg(paths):
    return types.SimpleNamespace(data={"projects": {"paths": paths, "other_drives": False}})


def test_a_string_path_is_one_root(home, tmp_path):
    games = tmp_path / "games"
    games.mkdir()
    (tmp_path / "g").mkdir()  # a folder named like one of the string's characters
    assert pj.roots(cfg(str(games))) == [(games, 3)]


def test_a_string_path_never_scans_the_file_system_root(home, tmp_path):
    roots = [p for p, _depth in pj.roots(cfg(str(tmp_path / "missing")))]
    assert pj.Path("/") not in roots and roots == []


def test_a_list_still_works(home, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert pj.roots(cfg([str(a), str(b)])) == [(a, 3), (b, 3)]


def test_an_empty_string_adds_nothing(home):
    assert pj.roots(cfg("")) == []
