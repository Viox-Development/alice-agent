"""A reroll with no model picks its fallback name from the new seed, not the same user name every time."""

from __future__ import annotations

import hashlib
import random
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice import buddy, config

USER = "someone@pc"


def t(h: int) -> float:
    return datetime(2026, 11, 13, h, 0).timestamp()


def list_name(seed: str) -> str:
    return random.Random(hashlib.sha256((seed + "|ad").encode()).digest()).choice(buddy.NAMES)


SEEDS = [f"{i:012x}" for i in range(40)]
OTHER = [s for s in SEEDS if list_name(s) != list_name(USER)]


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(buddy, "_seed_override", None, raising=False)
    monkeypatch.setattr(buddy, "user_seed", lambda: USER)
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(data={"buddy": {}}))
    monkeypatch.setattr(config, "set_config_value", lambda *a: None)
    return tmp_path / "buddy.json"


def reroll_with(monkeypatch, path, seed):
    monkeypatch.setattr(uuid, "uuid4", lambda: SimpleNamespace(hex=seed + "0" * 20))
    return buddy.act("reroll", path=path, now=t(12))


def test_reroll_name_comes_from_the_new_seed(home, monkeypatch):
    assert len(OTHER) >= 2  # enough seeds whose list name differs from the user's
    first = buddy.view(path=home, now=t(12))["name"]
    assert first == list_name(USER)
    out = reroll_with(monkeypatch, home, OTHER[0])
    assert buddy._load(home)["name"] == list_name(OTHER[0]) != first
    assert f"name: {list_name(OTHER[0])}." in out


def test_two_rerolls_can_bring_two_names(home, monkeypatch):
    a, b = next((x, y) for x in OTHER for y in OTHER if list_name(x) != list_name(y))
    reroll_with(monkeypatch, home, a)
    first = buddy._load(home)["name"]
    reroll_with(monkeypatch, home, b)
    assert {first, buddy._load(home)["name"]} == {list_name(a), list_name(b)}


def test_first_name_still_comes_from_the_user(home):
    assert buddy.view(path=home, now=t(12))["name"] == list_name(USER)


def test_model_name_still_wins(home):
    st: dict = {}
    router = SimpleNamespace(chat=lambda *a, **kw: SimpleNamespace(text='{"name": "Biscuit", "persona": "x"}'))
    buddy._soul(st, buddy.roll("abc"), router, seed="abc")
    assert st["name"] == "Biscuit"
