"""`alice vision region` refuses a region the watcher would ignore, and the help shows English argument names."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from alice.sims import vision


@pytest.fixture
def saved(monkeypatch):
    import alice.config

    calls: dict[str, list[Any]] = {"set": [], "marked": []}
    monkeypatch.setattr(alice.config, "load_config", lambda: SimpleNamespace(data={"sims": {}}))
    monkeypatch.setattr(alice.config, "set_config_value", lambda *a: calls["set"].append(a))
    monkeypatch.setattr(vision, "save_marked", lambda region, out: calls["marked"].append(region) or out)
    return calls


@pytest.mark.parametrize("w, h", [("7", "200"), ("300", "0"), ("-5", "100")])
def test_a_region_too_small_to_use_is_not_saved(saved, capsys, w, h):
    assert vision.vision_cmd(["region", "10", "20", w, h]) == 2
    assert saved == {"set": [], "marked": []}
    assert "usage: alice vision region X Y WIDTH HEIGHT" in capsys.readouterr().out


def test_the_smallest_usable_region_is_saved(saved):
    assert vision.vision_cmd(["region", "0", "0", "8", "8"]) == 0
    assert saved["set"] == [("sims", "vision_region", [0, 0, 8, 8])] and saved["marked"] == [(0, 0, 8, 8)]


def test_help_names_the_arguments_in_english(saved, capsys):
    assert vision.vision_cmd([]) == 2
    out = capsys.readouterr().out
    assert "alice vision region X Y WIDTH HEIGHT" in out and "alice vision test FILE..." in out
    assert "DOSYA" not in out and "X Y G Y" not in out
