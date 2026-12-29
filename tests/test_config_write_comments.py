"""Saving one setting must leave the rest of config.toml as it was."""

from __future__ import annotations

import tomllib

import pytest

from alice import config


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    return tmp_path / "config.toml"


def test_the_comment_on_the_changed_line_stays(cfg):
    cfg.write_text('[voice]\nptt_key = "<f9>"   # push-to-talk\ntag = "a#b"\n', encoding="utf-8")
    config.set_config_value("voice", "ptt_key", "<pause>")
    config.set_config_value("voice", "tag", "c")
    assert cfg.read_text(encoding="utf-8") == '[voice]\nptt_key = "<pause>"   # push-to-talk\ntag = "c"\n'


def test_the_comment_after_a_multiline_value_stays(cfg):
    cfg.write_text('[roles]\nbrain = [\n  "a",  # first\n]  # the order\n', encoding="utf-8")
    config.set_config_value("roles", "brain", ["b"])
    assert cfg.read_text(encoding="utf-8") == '[roles]\nbrain = ["b"]  # the order\n'


INDENTED = '[a]\nx = 1\n\n  [b]\n  y = 2\n'


def test_a_new_key_is_not_written_into_an_indented_next_section(cfg):
    cfg.write_text(INDENTED, encoding="utf-8")
    config.set_config_value("a", "y", 3)
    assert tomllib.loads(cfg.read_text(encoding="utf-8")) == {"a": {"x": 1, "y": 3}, "b": {"y": 2}}


def test_removing_a_section_keeps_the_indented_next_one(cfg):
    cfg.write_text(INDENTED, encoding="utf-8")
    assert config.remove_config_section("a")
    assert tomllib.loads(cfg.read_text(encoding="utf-8")) == {"b": {"y": 2}}


def test_an_array_row_is_not_taken_for_a_section(cfg):
    cfg.write_text('[a]\nm = [\n[1],\n  [2]\n]\nz = 1\n', encoding="utf-8")
    config.set_config_value("a", "z", 2)
    assert tomllib.loads(cfg.read_text(encoding="utf-8")) == {"a": {"m": [[1], [2]], "z": 2}}
