"""The core picks up config.toml changes the Settings window saves without a restart (#1158, #1154): the sections it
reads at the moment of use are read again when the file changes, and the quiet hours and desktop toasts follow."""

from alice.config import Config, alice_home, default_config_dict, set_config_value
from alice.core.notify import Notifier
from alice.core.rules import RuleSet
from alice.core.service import Core
from alice.core.store import Store
from alice.core.schedule import TaskStore


def _core(tmp_path):
    cfg = Config(default_config_dict())
    st = Store(":memory:")
    core = Core(cfg, store=st, monitors=[], rules=RuleSet(tmp_path / "rules.json"), tasks=TaskStore(tmp_path / "t.json"),
                notifier=Notifier(st, lambda: None))
    return core, cfg


def test_a_saved_kairos_limit_reaches_the_running_core(tmp_path):
    core, cfg = _core(tmp_path)
    core._reload_config_if_changed()  # the first look only notes the file
    set_config_value("kairos", "daily_wakes", 24)
    core._config_seen = -1.0  # the same second as the first look on a coarse clock
    core._reload_config_if_changed()
    assert cfg.data["kairos"]["daily_wakes"] == 24


def test_quiet_hours_and_desktop_toasts_follow_the_file(tmp_path):
    core, cfg = _core(tmp_path)
    core._reload_config_if_changed()
    set_config_value("core", "quiet_hours", "23:00-06:30")
    set_config_value("core", "desktop_notifications", False)
    core._config_seen = -1.0
    core._reload_config_if_changed()
    assert str(core.modes.quiet_hours[0]) == "23:00:00"
    assert core.notifier._desktop not in core.notifier.channels
    set_config_value("core", "desktop_notifications", True)
    core._config_seen = -1.0
    core._reload_config_if_changed()
    assert core.notifier.channels.count(core.notifier._desktop) == 1


def test_sections_read_at_start_are_left_alone(tmp_path):
    core, cfg = _core(tmp_path)
    core._reload_config_if_changed()
    cfg.data["voice"]["ptt_key"] = "<f13>"  # the running voice module still uses this one
    set_config_value("voice", "ptt_key", "<pause>")
    core._config_seen = -1.0
    core._reload_config_if_changed()
    assert cfg.data["voice"]["ptt_key"] == "<f13>"


def test_a_broken_file_changes_nothing(tmp_path):
    core, cfg = _core(tmp_path)
    core._reload_config_if_changed()
    set_config_value("kairos", "daily_wakes", 24)
    core._config_seen = -1.0
    core._reload_config_if_changed()
    (alice_home() / "config.toml").write_text("[kairos\nbroken", encoding="utf-8")
    core._config_seen = -1.0
    core._reload_config_if_changed()
    assert cfg.data["kairos"]["daily_wakes"] == 24  # not the default load_config falls back to
    assert core._config_seen == -1.0  # read again on the next tick, once the file parses
