"""alice config get|set|list (#572): alice/config_cli.py on a temporary ALICE_HOME."""

from __future__ import annotations

import pytest

from alice import cli
from alice.config import alice_home, init_home, load_config, set_config_value
from alice.config_cli import config_cmd, is_secret_key, mask, parse_value


@pytest.fixture
def home():
    init_home()
    set_config_value("samsung_tv", "token", "tv-secret-0000")
    set_config_value("samsung_tv", "host", "10.0.0.5")
    return alice_home() / "config.toml"


def run(capsys, *argv):
    code = cli.main(["config", *argv])
    out = capsys.readouterr()
    return code, out.out.strip(), out.err.strip()


def test_get_prints_one_value_and_a_section(home, capsys):
    assert run(capsys, "get", "agent.permission_mode") == (0, "auto", "")
    code, out, _ = run(capsys, "get", "core.interval")
    assert (code, out) == (0, "15")
    code, out, _ = run(capsys, "get", "core.modes.flight")
    assert code == 0 and out.splitlines()[0] == "[core.modes.flight]" and '"dcs.exe"' in out


@pytest.mark.parametrize("raw,expected", [
    ("false", False), ("7", 7), ("2.5", 2.5), ('"plain text"', "plain text"), ("[1, 2]", [1, 2]),
    ("dark", "dark"), ("gemini:gemini-flash", "gemini:gemini-flash"),
])
def test_parse_value_reads_toml_and_takes_bare_words_as_text(raw, expected):
    assert parse_value(raw) == expected


@pytest.mark.parametrize("raw,error", [("[1, 2", "not a valid TOML value"), ("2026-01-01", "dates and times"),
                                       ("{a = 1}", "tables can't be set")])
def test_parse_value_errors(raw, error):
    from alice.config_cli import ConfigError

    with pytest.raises(ConfigError, match=error):
        parse_value(raw)


def test_set_writes_each_value_type(home, capsys):
    assert run(capsys, "set", "core.desktop_notifications", "false")[:2] == (0, "core.desktop_notifications = false")
    assert run(capsys, "set", "core.interval", "30")[0] == 0
    assert run(capsys, "set", "agent.permission_mode", '"plan"')[0] == 0
    assert run(capsys, "set", "core.muted_summary_modes", '["flight", "quiet"]')[0] == 0
    data = load_config().data
    assert data["core"]["desktop_notifications"] is False and data["core"]["interval"] == 30
    assert data["agent"]["permission_mode"] == "plan"
    assert data["core"]["muted_summary_modes"] == ["flight", "quiet"]


def test_set_refuses_unknown_keys_and_wrong_types_unless_asked(home, capsys):
    code, _, err = run(capsys, "set", "core.intervall", "30")
    assert code == 1 and "unknown setting: core.intervall" in err and "Traceback" not in err
    assert run(capsys, "set", "core.interval", "yes")[0] == 1
    code, _, err = run(capsys, "set", "core", "1")
    assert code == 1 and "<section>.<key>" in err
    code, _, err = run(capsys, "set", "core.modes", "1")
    assert code == 1 and "is a section" in err
    code, _, err = run(capsys, "set", "core.interval.x", "1")
    assert code == 1 and "not a section" in err
    assert run(capsys, "set", "--new", "core.extra_thing", "3")[0] == 0
    assert load_config().data["core"]["extra_thing"] == 3


def test_unknown_section_or_key_is_a_clear_error(home, capsys):
    code, out, err = run(capsys, "get", "nosuch.key")
    assert code == 1 and out == "" and "unknown setting: nosuch.key" in err
    code, _, err = run(capsys, "list", "agent.permission_mode")
    assert code == 1 and "is a setting, not a section" in err
    code, _, err = run(capsys, "list", "nosuch")
    assert code == 1


def test_secrets_are_masked_in_get_list_and_set(home, capsys):
    assert run(capsys, "get", "samsung_tv.token")[1] == "***"
    code, out, _ = run(capsys, "get", "samsung_tv")
    assert code == 0 and "tv-secret-0000" not in out and 'token = "***"' in out and '"10.0.0.5"' in out
    code, out, _ = run(capsys, "list")
    assert code == 0 and "tv-secret-0000" not in out and "[samsung_tv]" in out and "[agent]" in out
    code, out, _ = run(capsys, "list", "samsung_tv")
    assert "tv-secret-0000" not in out and out.startswith("[samsung_tv]")
    code, out, _ = run(capsys, "set", "samsung_tv.token", "tv-new-1111")
    assert code == 0 and out == 'samsung_tv.token = "***"'
    assert load_config().data["samsung_tv"]["token"] == "tv-new-1111"


def test_mask_rules():
    assert is_secret_key("api_key") and is_secret_key("GITHUB_TOKEN") and is_secret_key("Authorization")
    assert not is_secret_key("api_key_env") and not is_secret_key("max_tokens") and not is_secret_key("hotkey")
    masked = mask({"ptt_key": "<scroll_lock>", "mute_key": "ctrl+shift+m", "budget_token": 0, "empty_token": "",
                   "x": "ghp_" + "a" * 20, "env": {"OPENAI_API_KEY": "sk-test-0000"}, "lst": ["a"]})
    assert masked == {"ptt_key": "<scroll_lock>", "mute_key": "ctrl+shift+m", "budget_token": 0, "empty_token": "",
                      "x": "***", "env": {"OPENAI_API_KEY": "***"}, "lst": ["a"]}


@pytest.mark.parametrize("argv", [[], ["get"], ["set", "a.b"], ["list", "a", "b"], ["remove", "a.b"]])
def test_usage(home, capsys, argv):
    assert config_cmd(argv) == 2
    assert "usage: alice config" in capsys.readouterr().err


def test_help_prints_the_module_text(capsys):
    assert cli.main(["config", "--help"]) == 0
    assert "alice config get <section>.<key>" in capsys.readouterr().out
