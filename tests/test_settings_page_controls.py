"""Settings window controls that replaced a hand edit or a terminal command (#1158): a filter over the voice list, an
Install button for a missing optional package on Core, and an on/off switch for each feed."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


def draw(file: str, page: str) -> str:
    """The body of SX_DRAW.<page> in one settings-*.js file."""
    text = (STATIC / file).read_text(encoding="utf-8")
    start = text.index(f"SX_DRAW.{page} = ")
    nxt = re.compile(r"^SX_DRAW\.\w+ = |^function ", re.M).search(text, start + 1)
    return text[start : nxt.start() if nxt else len(text)]


def test_voice_list_has_a_filter_that_hides_rows_and_says_when_none_match():
    body = draw("settings-alice.js", "voice")
    assert '_("Search voices")' in body and 'type: "search"' in body
    assert "it.hidden = " in body and '_("No matching voices.")' in body
    assert "voices.length < 6" in body  # a short list gets no search box


def test_core_offers_install_for_each_missing_package():
    text = (STATIC / "settings-system.js").read_text(encoding="utf-8")
    assert 'act("install", { name: p.name }' in text
    assert '_("{name} installed. Restart the core to use it."' in text
    assert "pip install" not in text  # no command for the user to copy


def test_each_feed_has_its_own_switch():
    text = (STATIC / "settings-auto.js").read_text(encoding="utf-8")
    assert 'call("feed_enable", { name: f.name, on' in text
    assert '_("{name} on or off", { name: f.name })' in text
