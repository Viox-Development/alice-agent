"""alice config: read and change settings from the command line (#572)."""

from __future__ import annotations

import io
import pytest
from rich.console import Console

from alice import cli
from alice.config import alice_home, tomllib

TEMP_CONFIG = """\
[agent]
permission_mode = "auto"
max_steps = 40
confirm_outward = true
hidden_models = ["a", "b"]
auth_header = "Bearer sk-test-2222"

[roles]
brain = ["auto", "ollama:qwen3:8b"]

[samsung_tv]
token = "sk-test-0000"
api_key = "sk-test-1111"

[providers.gemini]
api_key_env = "GEMINI_API_KEY"

[mcp.servers.github]
headers = { Authorization = "Bearer sk-test-0000" }
env = { GITHUB_TOKEN = "ghp_test0000" }
"""


@pytest.fixture
def out(monkeypatch):
    """Output printed since the last call (each call consumes what it returns)."""
    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    pos = [0]

    def take():
        text = buf.getvalue()[pos[0] :]
        pos[0] = len(buf.getvalue())
        return text

    return take


def _write_config(home, text=TEMP_CONFIG):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(text, encoding="utf-8")
    return home / "config.toml"


def _read_config():
    return tomllib.loads(alice_home().joinpath("config.toml").read_text(encoding="utf-8"))


# --------------------------------------------------------------------- get
def test_get_each_value_type(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "get", "agent.permission_mode"]) == 0
    assert out().strip() == '"auto"'
    assert cli.main(["config", "get", "agent.max_steps"]) == 0
    assert out().strip() == "40"
    assert cli.main(["config", "get", "agent.confirm_outward"]) == 0
    assert out().strip() == "true"
    assert cli.main(["config", "get", "agent.hidden_models"]) == 0
    assert out().strip() == '["a", "b"]'
    assert cli.main(["config", "get", "providers.gemini.api_key_env"]) == 0
    assert out().strip() == '"GEMINI_API_KEY"'


def test_get_unknown_section_and_key(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "get", "nope.max_steps"]) == 2
    assert "No such section: nope" in out()
    assert cli.main(["config", "get", "agent.nope"]) == 2
    assert "No such setting: agent.nope" in out()
    assert cli.main(["config", "get", "max_steps"]) == 2
    assert "section.key" in out()


def test_get_masks_secret_keys(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "get", "samsung_tv.token"]) == 0
    assert out().strip() == "***"
    assert cli.main(["config", "get", "samsung_tv.api_key"]) == 0
    assert out().strip() == "***"


def test_get_does_not_mask_other_uses_of_the_words(isolated_home, out):
    # Only the key's last word counts: an env-var name and a token budget are not secrets.
    _write_config(isolated_home)
    assert cli.main(["config", "get", "providers.gemini.api_key_env"]) == 0
    assert out().strip() == '"GEMINI_API_KEY"'
    assert cli.main(["config", "get", "agent.max_steps"]) == 0
    assert out().strip() == "40"


def test_get_masks_secrets_inside_tables_and_bearer_values(isolated_home, out):
    # masking walks tables: a secret under a non-secret key, or a whole table, never prints in clear.
    _write_config(isolated_home)
    assert cli.main(["config", "get", "mcp.servers.github.headers"]) == 0
    text = out()
    assert "***" in text and "sk-test-0000" not in text
    assert cli.main(["config", "get", "mcp.servers.github.env"]) == 0
    text = out()
    assert "***" in text and "ghp_test0000" not in text
    assert cli.main(["config", "get", "mcp.servers.github"]) == 0
    text = out()
    assert "***" in text and "sk-test-0000" not in text and "ghp_test0000" not in text
    # a Bearer value under a non-secret key is masked too
    assert cli.main(["config", "get", "agent.auth_header"]) == 0
    assert out().strip() == "***"


def test_get_with_no_config_file(isolated_home, out):
    assert cli.main(["config", "get", "agent.max_steps"]) == 2
    assert "No config file yet" in out()
    assert cli.main(["config", "list"]) == 2
    assert "No config file yet" in out()


# --------------------------------------------------------------------- set
def test_set_each_value_type(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "set", "agent.max_steps", "3"]) == 0
    out()  # consume the "set ..." confirmation
    assert cli.main(["config", "set", "agent.confirm_outward", "false"]) == 0
    out()
    assert cli.main(["config", "set", "agent.permission_mode", '"plan"']) == 0
    out()
    assert cli.main(["config", "set", "agent.hidden_models", '["x", "y"]']) == 0
    out()
    data = _read_config()
    assert data["agent"]["max_steps"] == 3
    assert data["agent"]["confirm_outward"] is False
    assert data["agent"]["permission_mode"] == "plan"
    assert data["agent"]["hidden_models"] == ["x", "y"]
    assert cli.main(["config", "get", "agent.max_steps"]) == 0
    assert out().strip() == "3"


def test_set_creates_a_missing_section_and_file(isolated_home, out):
    assert cli.main(["config", "set", "new_section.new_setting", '"hi"']) == 0
    assert out().strip() == 'set new_section.new_setting = "hi"'
    data = _read_config()
    assert data["new_section"]["new_setting"] == "hi"


def test_set_unquoted_text_fails_and_leaves_the_file_alone(isolated_home, out):
    path = _write_config(isolated_home)
    before = path.read_text(encoding="utf-8")
    assert cli.main(["config", "set", "agent.permission_mode", "hello"]) == 2
    assert "Could not parse" in out()
    assert path.read_text(encoding="utf-8") == before


def test_set_table_value_is_refused(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "set", "agent.x", "{a = 1}"]) == 2
    assert "Cannot set a whole table" in out()


def test_set_nan_inf_and_date_are_refused(isolated_home, out):
    # nan/inf write as NaN/Infinity, which is not valid TOML, and a date crashes json.dumps. Setting
    # one used to corrupt config.toml so every later read failed.
    path = _write_config(isolated_home)
    before = path.read_text(encoding="utf-8")
    for bad in ("nan", "inf", "-inf", "1979-05-27", "1979-05-27T07:32:00Z", "[nan]", "[1, inf]"):
        assert cli.main(["config", "set", "agent.x", bad]) == 2
        assert "Cannot set" in out()
        assert path.read_text(encoding="utf-8") == before
    assert _read_config()["agent"]["max_steps"] == 40


def test_set_cannot_replace_a_table_or_a_value(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "set", "providers.gemini", '"x"']) == 2
    assert "Cannot replace a table" in out()
    assert cli.main(["config", "set", "agent.max_steps.x", "1"]) == 2
    assert "is a value, not a section" in out()
    # the file still parses and the old values are intact
    assert _read_config()["agent"]["max_steps"] == 40


# -------------------------------------------------------------------- list
def test_list_prints_the_file_and_masks_secrets(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "list"]) == 0
    text = out()
    assert "[agent]" in text and 'permission_mode = "auto"' in text
    assert "[roles]" in text and 'brain = ["auto", "ollama:qwen3:8b"]' in text
    assert "[samsung_tv]" in text and "token = ***" in text and "api_key = ***" in text
    assert "sk-test-0000" not in text and "sk-test-1111" not in text


def test_list_section(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "list", "agent"]) == 0
    text = out()
    assert "[agent]" in text and "max_steps = 40" in text
    assert "[roles]" not in text
    assert cli.main(["config", "list", "providers.gemini"]) == 0
    assert "[providers.gemini]" in out()
    assert cli.main(["config", "list", "nope"]) == 2
    assert "No such section: nope" in out()
    assert cli.main(["config", "list", "agent.max_steps"]) == 2
    assert "Not a section" in out()


def test_list_masks_secrets_inside_tables(isolated_home, out):
    _write_config(isolated_home)
    assert cli.main(["config", "list", "mcp.servers.github"]) == 0
    text = out()
    assert "Authorization = ***" in text and "GITHUB_TOKEN = ***" in text
    assert "sk-test-0000" not in text and "ghp_test0000" not in text


# ------------------------------------------------------------------ usage
def test_config_usage_and_help(out):
    assert cli.main(["config"]) == 2
    assert "alice config get" in out()
    assert cli.main(["config", "--help"]) == 0
    assert "alice config get" in out()
    assert cli.main(["config", "zzz"]) == 2
    assert "Unknown action: zzz" in out()
    assert "config" in cli.SUBCOMMANDS
    assert "alice config get|set|list" in (cli.__doc__ or "")
