"""Adding the new key lines to .env at start waits its turn like every other write to it."""

from __future__ import annotations

from alice import config


def test_missing_env_keys_are_added_under_the_config_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    (tmp_path / ".env").write_text("MY_KEY=1\n", encoding="utf-8")
    held = []
    real = config._add_missing_env_keys

    def spy(env):
        held.append(config._WRITE_LOCK._is_owned())
        return real(env)

    monkeypatch.setattr(config, "_add_missing_env_keys", spy)
    config.init_home()
    config.set_config_value("agent", "max_steps", 7)  # takes the lock once, not inside itself
    assert held == [True, True]
