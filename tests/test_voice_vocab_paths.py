"""Edge paths of ``alice.voice.vocab``: unreadable Start Menu folders and bookmark files, the name limit, an odd
[voice] config, a failing name source, and Whisper's prompt length.

Every source reads a tmp_path or a fake; no real Start Menu, browser profile or memory is touched.
"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from alice.voice import vocab


@pytest.fixture
def quiet(monkeypatch):
    """known_names() with every automatic source empty and no cached list."""
    monkeypatch.setattr(vocab, "_cache", None)
    for name in ("memory_names", "bookmark_names", "start_menu_apps"):
        monkeypatch.setattr(vocab, name, lambda *a, **kw: [])
    monkeypatch.setattr(vocab, "project_names", lambda cfg=None: [])


def _cfg(voice):
    return types.SimpleNamespace(data={"voice": voice})


def test_start_menu_skips_a_folder_it_cannot_list(tmp_path, monkeypatch):
    good = tmp_path / "Programs"
    (good / "Games").mkdir(parents=True)
    (good / "Games" / "War Thunder.lnk").write_bytes(b"")
    bad = tmp_path / "Locked"
    bad.mkdir()
    real = Path.rglob

    def rglob(self, pattern):
        if self == bad:
            raise PermissionError(13, "denied")
        return real(self, pattern)

    monkeypatch.setattr(Path, "rglob", rglob)
    assert vocab.start_menu_apps([bad, good]) == ["War Thunder"]


def test_bookmark_files_that_are_missing_broken_or_odd_are_skipped(tmp_path):
    good = tmp_path / "good"
    good.write_text(json.dumps({"roots": {"bar": {"children": [{"type": "url", "name": "GitHub - Home"}]}}}),
                    encoding="utf-8")
    broken = tmp_path / "broken"
    broken.write_text("{not json", encoding="utf-8")
    odd_roots = tmp_path / "odd"
    odd_roots.write_text(json.dumps({"roots": [], "children": [{"type": "url", "name": "Steam"}]}), encoding="utf-8")
    names = vocab.bookmark_names([tmp_path / "missing", broken, odd_roots, good])
    assert names == ["Steam", "GitHub"]  # "roots": [] used to throw away every file read after it


def test_merge_stops_at_the_limit():
    assert vocab.merge([["Alpha", "Beta"], ["Gamma"]], limit=2) == ["Alpha", "Beta"]


def test_a_failing_source_does_not_drop_the_other_names(monkeypatch, quiet):
    def broken():
        raise RuntimeError("memory locked")

    monkeypatch.setattr(vocab, "memory_names", broken)
    monkeypatch.setattr(vocab, "bookmark_names", lambda: ["Komoot"])
    names = vocab.known_names(_cfg({}), refresh=True)
    assert "Komoot" in names and "YouTube" in names


def test_known_names_is_cached_until_refreshed(monkeypatch, quiet):
    first = vocab.known_names(_cfg({"vocab": ["Arma"], "vocab_auto": False}), refresh=True)
    assert vocab.known_names(_cfg({"vocab": ["Other"]})) is first
    assert "Other" in vocab.known_names(_cfg({"vocab": ["Other"], "vocab_auto": False}), refresh=True)


def test_vocab_given_as_one_string_is_one_name(quiet):
    names = vocab.known_names(_cfg({"vocab": "Star Citizen", "vocab_auto": False}), refresh=True)
    assert names[0] == "Star Citizen"  # used to be split into letters, all dropped as too short


@pytest.mark.parametrize("limit, size", [("lots", 22), (None, 22), (0, 1), (3, 3)])
def test_an_odd_vocab_limit_falls_back(limit, size, quiet):
    names = vocab.known_names(_cfg({"vocab_limit": limit, "vocab_auto": False}), refresh=True)
    assert len(names) == size and names[0] == "YouTube"


@pytest.mark.parametrize("cfg", [
    None,
    types.SimpleNamespace(data={"voice": None}),
    types.SimpleNamespace(data={"voice": "off"}),
    types.SimpleNamespace(data=None),
    _cfg({"vocab": 7}),
    object(),
])
def test_an_odd_config_gives_the_common_names(cfg, quiet):
    assert vocab.known_names(cfg, refresh=True)[:2] == ["YouTube", "YouTube Music"]


def test_whisper_prompt_keeps_the_first_names_that_fit():
    assert vocab.whisper_prompt(["GitHub", "Steam"]) == "Hey Alice. GitHub, Steam."
    text = vocab.whisper_prompt(["A" * 20] * 50, max_chars=80)
    assert len(text) <= 81 and text.endswith(".") and text.count("A" * 20) == 3
