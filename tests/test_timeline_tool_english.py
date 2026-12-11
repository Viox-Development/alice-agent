"""The timeline tool's parameter descriptions are written in English, like the rest of its schema."""

from __future__ import annotations

import re

from alice.tools.timelinetool import TimelineSearch

TURKISH = re.compile(r"[çğıöşüÇĞİÖŞÜ]|\b(ara|sil|hepsini)\b")


def test_action_description_is_english():
    desc = TimelineSearch.parameters["properties"]["action"]["description"]
    assert desc.startswith("search: ") and " wipe: " in desc
    assert not TURKISH.search(desc), desc


def test_every_parameter_description_is_english():
    for name, spec in TimelineSearch.parameters["properties"].items():
        assert not TURKISH.search(spec["description"]), name
    assert not TURKISH.search(TimelineSearch.description)
