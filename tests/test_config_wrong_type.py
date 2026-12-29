"""A value where config.toml should have a table must not take ALICE down."""

from __future__ import annotations

from alice import config, features


def test_a_value_in_place_of_a_section_keeps_the_default_section(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('voice = "off"\nphone = false\n[agent]\nmax_steps = 7\n', encoding="utf-8")
    cfg = config.load_config(cwd=tmp_path)
    assert isinstance(cfg.data["voice"], dict) and isinstance(cfg.data["phone"], dict)
    assert cfg.data["agent"]["max_steps"] == 7
    features.voice_models(cfg, gpu=False, groq_key=False)
    assert "voice" in capsys.readouterr().err  # said, not silently dropped


def test_a_wrong_section_is_remembered_for_the_core_to_tell(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('voice = "off"\n', encoding="utf-8")
    config.load_config(cwd=tmp_path)
    assert config.wrong_sections == ["voice"]
    (tmp_path / "config.toml").write_text("[agent]\n", encoding="utf-8")
    config.load_config(cwd=tmp_path)
    assert config.wrong_sections == []
