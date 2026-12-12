"""feeds.toml edits on files a person wrote by hand: quoted names, commented headers, indented keys."""

from __future__ import annotations

import pytest

from alice.config import tomllib
from alice.core import feedfile
from alice.core import feeds as F


@pytest.fixture
def path(tmp_path):
    return tmp_path / "feeds.toml"


def _feeds(path):
    feeds, errors = F.load_feeds(path)
    assert not errors
    return {f.name: f for f in feeds}


BASE = {"connector": "discord", "action": "messages", "args": {"channel_id": "1"}}


# ------------------------------------------------------------------------------ names TOML reads differently
@pytest.mark.parametrize("name", [r"ev\ofis", 'tırnak "var"', "tek 'tırnak'"])
def test_quoted_name_can_be_added_once_toggled_and_removed(path, name):
    feedfile.add_feed({"name": name, **BASE}, path)
    feedfile.add_feed({"name": "other", **BASE}, path)
    assert feedfile.names(path) == [name, "other"]
    with pytest.raises(ValueError, match="already exists"):
        feedfile.add_feed({"name": name, **BASE}, path)
    assert feedfile.set_enabled(name, False, path)
    feeds = _feeds(path)
    assert feeds[name].enabled is False and feeds["other"].enabled is True
    assert feedfile.remove_feed(name, path)
    assert list(_feeds(path)) == ["other"]


def test_literal_name_written_by_hand(path):
    path.write_text("[[feed]]\nname = 'C:\\logs'\nconnector = \"d\"\naction = \"m\"\n", encoding="utf-8")
    assert feedfile.names(path) == ["C:\\logs"]
    assert feedfile.set_enabled("C:\\logs", False, path)
    assert _feeds(path)["C:\\logs"].enabled is False


def test_broken_block_falls_back_to_the_name_line(path):
    path.write_text('[[feed]]\nname = "bozuk"\nconnector = \n', encoding="utf-8")
    assert feedfile.names(path) == ["bozuk"]
    assert feedfile.remove_feed("bozuk", path)
    assert feedfile.names(path) == []


def test_block_without_a_name_has_an_empty_one(path):
    path.write_text('[[feed]]\nconnector = "d"\n', encoding="utf-8")
    assert feedfile.names(path) == [""]


# ------------------------------------------------------------------------------ headers TOML accepts
HAND = """# mine
[[feed]]
name = "first"
connector = "d"
action = "m"

[[feed]]  # morning one
name = "second"
connector = "d"
action = "m"

  [[ feed ]]
  name = "third"
  connector = "d"
  action = "m"
"""


def test_commented_and_spaced_headers_start_their_own_feed(path):
    path.write_text(HAND, encoding="utf-8")
    assert feedfile.names(path) == ["first", "second", "third"]
    assert feedfile.remove_feed("first", path)
    assert list(_feeds(path)) == ["second", "third"]
    assert "# mine" in path.read_text(encoding="utf-8")
    assert feedfile.set_enabled("third", False, path)
    feeds = _feeds(path)
    assert feeds["third"].enabled is False and feeds["second"].enabled is True


def test_indented_enabled_is_replaced_not_duplicated(path):
    path.write_text('[[feed]]\nname = "a"\nconnector = "d"\naction = "m"\n  enabled = true\n', encoding="utf-8")
    assert feedfile.set_enabled("a", False, path)
    text = path.read_text(encoding="utf-8")
    assert text.count("enabled") == 1
    assert tomllib.loads(text)["feed"][0]["enabled"] is False


def test_enabled_goes_in_the_main_table_before_a_spaced_subtable(path):
    path.write_text('[[feed]]\nname = "a"\nconnector = "d"\naction = "m"\n[ feed . when ]\nany = ["x"]\n',
                    encoding="utf-8")
    assert feedfile.set_enabled("a", False, path)
    feed = tomllib.loads(path.read_text(encoding="utf-8"))["feed"][0]
    assert feed["enabled"] is False and feed["when"] == {"any": ["x"]}
    assert "enabled" not in feed["when"]


def test_enabled_inside_a_subtable_is_left_alone(path):
    path.write_text('[[feed]]\nname = "a"\nconnector = "d"\naction = "m"\n[feed.when]\nenabled = "x"\n',
                    encoding="utf-8")
    assert feedfile.set_enabled("a", False, path)
    feed = tomllib.loads(path.read_text(encoding="utf-8"))["feed"][0]
    assert feed["enabled"] is False and feed["when"] == {"enabled": "x"}


# ------------------------------------------------------------------------------ the plain paths
def test_missing_file(path):
    assert feedfile.names(path) == []
    assert feedfile.remove_feed("a", path) is False
    assert feedfile.set_enabled("a", True, path) is False


def test_file_without_feeds_is_only_a_preamble(path):
    path.write_text("# nothing yet\n", encoding="utf-8")
    assert feedfile.names(path) == []
    assert feedfile.remove_feed("a", path) is False
    assert feedfile.set_enabled("a", True, path) is False
    assert path.read_text(encoding="utf-8") == "# nothing yet\n"


def test_set_enabled_skips_other_feeds_and_reports_a_missing_one(path):
    path.write_text(HAND, encoding="utf-8")
    assert feedfile.set_enabled("nope", False, path) is False
    assert path.read_text(encoding="utf-8") == HAND
    assert feedfile.set_enabled("second", False, path)
    assert {n: f.enabled for n, f in _feeds(path).items()} == {"first": True, "second": False, "third": True}


def test_value_that_toml_cannot_hold():
    with pytest.raises(ValueError, match="TOML"):
        feedfile.toml_value(object())
