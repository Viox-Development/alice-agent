"""The settings the guide names are in the default config."""

from __future__ import annotations

import tomllib

from alice.config import DEFAULT_CONFIG_TOML


def test_the_settings_the_guide_names_have_their_defaults():
    data = tomllib.loads(DEFAULT_CONFIG_TOML)
    assert data["agent"]["tool_groups"] == "auto" and data["app"]["in_core"] is True and data["notify"]["ntfy"] == ""
    assert "speaker_threshold" not in data["voice"]  # unset: the voiceprint's own
    assert "# speaker_threshold = " in DEFAULT_CONFIG_TOML
