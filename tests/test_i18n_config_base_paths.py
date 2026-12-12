"""alice/i18n.py, alice/config.py and alice/tools/base.py: broken config shapes, unreadable files and output cuts."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from alice import config as cfg
from alice import i18n
from alice.tools import base


def _home() -> Path:
    home = cfg.alice_home()
    home.mkdir(parents=True, exist_ok=True)
    return home


# ---------------------------------------------------------------------------------------------------- i18n
@pytest.mark.parametrize("toml", ['ui = "tr"\nvoice = "en"\n', "ui = [1]\nvoice = 3\n", "[ui]\nlanguage = 'tr'\n"])
def test_language_survives_odd_config_shapes(toml):
    (_home() / "config.toml").write_text(toml, encoding="utf-8")
    i18n.set_language(None)
    assert i18n.language() == ("tr" if toml.startswith("[ui]") else "en")
    assert i18n._voice_from_config() == "auto"


def test_broken_config_falls_back(monkeypatch):
    (_home() / "config.toml").write_text("[ui\n", encoding="utf-8")
    i18n.set_language(None)
    assert i18n.language() == "en" and i18n._voice_from_config() == "auto"


def test_catalog_missing_or_broken_file(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LOCALES", tmp_path)
    i18n.catalog.cache_clear()
    try:
        assert i18n.catalog("tr") == {}
        (tmp_path / "tr.json").write_text("{yarım", encoding="utf-8")
        i18n.catalog.cache_clear()
        assert i18n.catalog("tr") == {}
        (tmp_path / "tr.json").write_text("[1]", encoding="utf-8")
        i18n.catalog.cache_clear()
        assert i18n.catalog("tr") == {}
    finally:
        i18n.catalog.cache_clear()


def test_spoken_broken_translation_falls_back(monkeypatch):
    monkeypatch.setattr(i18n, "catalog", lambda lang: {"{n} knots": "{m} knot"})
    assert i18n.spoken("{n} knots", n=5) == "5 knots"
    assert i18n.spoken("{n} knots") == "{m} knot"


# ---------------------------------------------------------------------------------------------------- config
def test_old_personality_kept_when_unwritable(monkeypatch):
    pers = _home() / "personality.md"
    pers.write_text(cfg.OLD_PERSONALITY_TEMPLATE, encoding="utf-8")

    def deny(self, *a, **k):
        raise OSError("read-only")

    with monkeypatch.context() as m:
        m.setattr(Path, "write_text", deny)
        assert cfg.personality_text() == cfg.PERSONALITY_TEMPLATE.strip()
    assert pers.read_text(encoding="utf-8") == cfg.OLD_PERSONALITY_TEMPLATE


def _unreadable(monkeypatch, name):
    real = Path.read_text

    def read(self, *a, **k):
        if self.name == name:
            raise OSError("denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read)


def test_unreadable_env_and_key_files(monkeypatch):
    env = _home() / ".env"
    env.write_text("ICB_TEST_KEY=1\n", encoding="utf-8")
    keys = _home() / "cliproxy" / "keys.txt"
    keys.parent.mkdir()
    keys.write_text("api_key=abc\n", encoding="utf-8")
    monkeypatch.setattr(cfg, "_cliproxy_cache", {"path": "", "mtime": 0.0, "key": ""})
    monkeypatch.delenv("ICB_TEST_KEY", raising=False)
    _unreadable(monkeypatch, ".env")
    cfg.load_env_file(env)
    assert "ICB_TEST_KEY" not in os.environ
    assert cfg._add_missing_env_keys(env) == []
    _unreadable(monkeypatch, "keys.txt")
    assert cfg.cliproxy_local_key() == ""


def test_add_missing_env_keys_write_fails(monkeypatch):
    env = _home() / ".env"
    env.write_text("# old\n", encoding="utf-8")

    def deny(self, *a, **k):
        raise OSError("full")

    monkeypatch.setattr(Path, "write_text", deny)
    assert cfg._add_missing_env_keys(env) == []


def test_value_end_unclosed_value_without_newline():
    assert cfg._value_end("k = [1,\n2", 0) == 7
    assert cfg._value_end("k = 1\nj = 2", 0) == 5


def test_remove_config_section_missing_file_or_section():
    assert cfg.remove_config_section("kairos") is False
    (_home() / "config.toml").write_text("[ui]\nlanguage = 'en'\n", encoding="utf-8")
    assert cfg.remove_config_section("kairos") is False


def test_refresh_home_init_fails(monkeypatch):
    def boom(force=False):
        raise OSError("disk")

    monkeypatch.setattr(cfg, "init_home", boom)
    assert cfg.refresh_home() == []


def test_env_catalog_skips_lines_without_a_key(monkeypatch):
    monkeypatch.setattr(cfg, "ENV_TEMPLATE", "# Example -> https://example.com\nstray line\nEXAMPLE_API_KEY=\n")
    rows = cfg.env_catalog()
    assert [r["key"] for r in rows] == ["EXAMPLE_API_KEY"]


def test_make_private_ignores_chmod_error(tmp_path, monkeypatch):
    p = tmp_path / "s"
    p.write_text("x", encoding="utf-8")

    def deny(*a, **k):
        raise OSError("no modes")

    monkeypatch.setattr(cfg.sys, "platform", "linux")
    monkeypatch.setattr(cfg.os, "chmod", deny)
    cfg.make_private(p)
    assert p.exists()


# ---------------------------------------------------------------------------------------------------- tools/base
def test_make_diff_caps_lines():
    before = "\n".join(str(i) for i in range(50))
    out = base.make_diff("a.txt", before, "", max_lines=10)
    assert out.splitlines()[-1].endswith("more lines)") and len(out.splitlines()) == 11


def test_smart_truncate_tiny_limits():
    text = "x" * 50
    assert base.smart_truncate(text, 0) == "... [50 characters cut] ..."
    out = base.smart_truncate(text, 2)
    assert "x" not in out  # the tail used to be squeezed[-0:], the whole text


def test_smart_truncate_dedups_signal_lines():
    word = lambda i: "".join(chr(97 + (i // 26 ** k) % 26) for k in range(3))  # noqa: E731 - lines that don't collapse
    lines = [f"step {word(i)} done {'.' * 40}" for i in range(300)]
    lines[140], lines[160] = "ERROR 1 disk", "ERROR 2 disk"
    out = base.smart_truncate("\n".join(lines), 2000)
    assert "141| ERROR 1 disk" in out and "ERROR 2 disk" not in out  # same line after digits: shown once
