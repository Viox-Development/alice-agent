"""A projects.json that isn't the expected object (a list, or a list of non-objects) must read as an empty cache,
not crash get() and the system prompt brief that calls it."""

from __future__ import annotations

import json
import threading

import pytest

from alice import projects as pj


@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    return tmp_path / "projects.json"


@pytest.mark.parametrize("data", [[], [1, 2], "text", 3, None, {"scanned": 5, "projects": ["x"]},
                                  {"scanned": 5, "projects": [None]}])
def test_odd_cache_reads_as_empty(cache, data):
    cache.write_text(json.dumps(data), encoding="utf-8")
    assert pj.load() == (0.0, [])


def test_brief_survives_an_odd_cache(cache, monkeypatch):
    cache.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(pj, "enabled", lambda cfg=None: True)
    monkeypatch.setattr(pj, "_refreshing", threading.Event())  # own flag, so the unstarted refresh can't leak
    monkeypatch.setattr(pj.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    assert pj.brief() == ""


def test_good_cache_still_loads(cache):
    cache.write_text(json.dumps({"scanned": 5, "projects": [{"name": "a", "path": "/a", "extra": 1}]}),
                     encoding="utf-8")
    assert pj.load() == (5.0, [pj.Project("a", "/a")])
