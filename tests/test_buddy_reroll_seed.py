"""A reroll keeps its new buddy for the rest of the process, even when config.toml can't be written."""

from __future__ import annotations

import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice import buddy, config


def t(h: int) -> float:
    return datetime(2026, 11, 13, h, 0).timestamp()


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(buddy, "_seed_override", None, raising=False)
    monkeypatch.setattr(uuid, "uuid4", lambda: SimpleNamespace(hex="feedc0ffee12" + "0" * 20))
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(data={"buddy": {}}))
    return tmp_path / "buddy.json"


def different_species_seed() -> str:
    """The fixed reroll seed must give a buddy other than the user's own, or the test proves nothing."""
    assert buddy.roll("feedc0ffee12") != buddy.roll(buddy.user_seed())
    return "feedc0ffee12"


def test_unsaved_reroll_still_shows_the_new_buddy(fresh, monkeypatch):
    seed = different_species_seed()

    def boom(*a):
        raise OSError("read-only")

    monkeypatch.setattr(config, "set_config_value", boom)
    out = buddy.act("reroll", path=fresh, now=t(12))
    new = buddy.roll(seed)
    assert buddy.roll() == new
    v = buddy.view(path=fresh, now=t(12))
    assert v["species"] == buddy.label(buddy.SPECIES_EN, new.species) and v["stats"] == new.stats
    assert v["species"] in out


def test_saved_reroll_matches_what_was_saved(fresh, monkeypatch):
    saved = []
    monkeypatch.setattr(config, "set_config_value", lambda *a: saved.append(a))
    buddy.act("reroll", path=fresh, now=t(12))
    assert saved == [("buddy", "seed", "feedc0ffee12")]
    assert buddy.roll() == buddy.roll("feedc0ffee12")


def test_explicit_seed_still_wins(fresh, monkeypatch):
    monkeypatch.setattr(config, "set_config_value", lambda *a: None)
    buddy.act("reroll", path=fresh, now=t(12))
    assert buddy.roll("other") == buddy.roll("other") != buddy.roll()


def test_no_reroll_reads_config(fresh, monkeypatch):
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(data={"buddy": {"seed": "abc"}}))
    assert buddy.roll() == buddy.roll("abc")
