"""A feed's on/off switch in Settings → Rules and tasks (#1158): set_feed_enabled edits only that feed's line of the
user's feeds.toml, and the panel's feed_enable action says when a feed stays off."""

from __future__ import annotations

import tomllib

import pytest

from alice.app.automations import Automations
from alice.core import feeds as F

TOML = """# my feeds
[[feed]]
name = "mail"  # the inbox
connector = "gmail"
action = "unread"
enabled = false
[feed.when]
title_contains = "invoice"

[[feed]]
name = "steam"
connector = "steam"
action = "recent"
"""


def names(p):
    return {r["name"]: r.get("enabled", True) for r in tomllib.loads(p.read_text(encoding="utf-8"))["feed"]}


@pytest.fixture
def path(tmp_path, monkeypatch):
    p = tmp_path / "feeds.toml"
    p.write_text(TOML, encoding="utf-8")
    monkeypatch.setattr(F, "feeds_path", lambda: p)
    return p


def test_replaces_the_feeds_own_enabled_line_and_keeps_the_rest(path):
    F.set_feed_enabled("mail", True)
    text = path.read_text(encoding="utf-8")
    assert names(path) == {"mail": True, "steam": True}
    assert text == TOML.replace("enabled = false", "enabled = true")  # comments and the [feed.when] table stay


def test_adds_an_enabled_line_under_the_name_when_there_is_none(path):
    F.set_feed_enabled("steam", False)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[lines.index('name = "steam"') + 1] == "enabled = false"
    assert names(path) == {"mail": False, "steam": False}


def test_keeps_windows_line_ends(path):
    path.write_bytes(TOML.replace("\n", "\r\n").encode())
    F.set_feed_enabled("steam", False)
    raw = path.read_bytes()
    assert b"enabled = false\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


def test_a_name_line_with_no_line_end_gets_one(tmp_path):
    p = tmp_path / "feeds.toml"
    p.write_text('[[feed]]\nname = "last"', encoding="utf-8")
    F.set_feed_enabled("last", False, p)
    assert p.read_text(encoding="utf-8") == '[[feed]]\nname = "last"\nenabled = false\n'


def test_an_unknown_feed_changes_nothing(path):
    with pytest.raises(ValueError, match="no such feed"):
        F.set_feed_enabled("nope", True)
    assert path.read_text(encoding="utf-8") == TOML


def test_a_name_only_in_a_sub_table_is_not_a_feed(tmp_path):
    p = tmp_path / "feeds.toml"
    text = '[[feed]]\nname = "a"\n[feed.args]\nname = "b"\n'
    p.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        F.set_feed_enabled("b", False, p)
    assert p.read_text(encoding="utf-8") == text


def test_two_feeds_with_the_same_name_are_refused(tmp_path):
    p = tmp_path / "feeds.toml"
    text = '[[feed]]\nname = "a"\n[[feed]]\nname = "a"\n'
    p.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="could not change"):
        F.set_feed_enabled("a", False, p)
    assert p.read_text(encoding="utf-8") == text


def test_a_broken_file_is_not_written(tmp_path):
    p = tmp_path / "feeds.toml"
    text = '[[feed]]\nname = "a"\nbroken = \n'
    p.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="could not change"):
        F.set_feed_enabled("a", False, p)
    assert p.read_text(encoding="utf-8") == text and not (tmp_path / "feeds.toml.tmp").exists()


def panel(tmp_path):
    return Automations(None, None, rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")


def test_panel_turns_a_feed_on(path, tmp_path):
    assert panel(tmp_path).action("feed_enable", {"name": "mail", "on": True}) == {"ok": True}
    assert names(path)["mail"] is True


def test_panel_says_why_a_feed_with_a_sample_value_stays_off(tmp_path, monkeypatch):
    p = tmp_path / "feeds.toml"
    p.write_text('[[feed]]\nname = "ornek"\nconnector = "discord"\naction = "messages"\nenabled = false\n'
                 'args = { channel_id = "KANAL_ID" }\n', encoding="utf-8")
    monkeypatch.setattr(F, "feeds_path", lambda: p)
    r = panel(tmp_path).action("feed_enable", {"name": "ornek", "on": True})
    assert not r["ok"] and "not filled in" in r["error"] and "channel_id" in r["error"]


def test_panel_reports_an_unknown_feed(path, tmp_path):
    r = panel(tmp_path).action("feed_enable", {"name": "nope", "on": False})
    assert r == {"ok": False, "error": "no such feed"}
