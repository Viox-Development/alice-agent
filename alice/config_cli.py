"""alice config: read and change settings in ~/.alice/config.toml from the command line.

  alice config get <section>.<key>            print one setting (or a whole section)
  alice config set <section>.<key> <value>    the value is read as TOML: true, 3, 1.5, "text", [1, 2]; a bare word
                                              is taken as text. --new adds a key the section doesn't have yet.
  alice config list [section]                 print the settings (defaults merged with yours)

Values whose key looks secret (token, key, secret, password...) are shown as ***.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

from alice.config import load_config, set_config_value, tomllib
from alice.i18n import _

ACTIONS = ("get", "set", "list")

# A key with one of these words (split on _ - . and the like) holds a secret: its value is never printed.
_SECRET_PARTS = {"token", "key", "apikey", "secret", "password", "passwd", "pass", "pat",
                 "credential", "credentials", "cookie", "cookies", "authorization", "bearer", "pin"}
# Values that look like a key whatever their name says.
_SECRET_VALUE = re.compile(r"^(gh[pousr]_|github_pat_|sk-|xox[abprs]-|AIza|glpat-|hf_)")
# A key combination (ptt_key = "<scroll_lock>", game_mute_key = "ctrl+shift+m") is no secret, though its name ends in
# "key".
_HOTKEY = re.compile(r"^(<\w+>|\w+(\s*\+\s*\w+)+|\w)$")
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


class ConfigError(Exception):
    pass


def is_secret_key(name: str) -> bool:
    low = str(name).lower()
    if low.endswith("_env"):  # api_key_env: the name of the environment variable, not the key
        return False
    return any(part in _SECRET_PARTS for part in re.split(r"[^a-z0-9]+", low))


def mask(value: Any, key: str = "") -> Any:
    """The value with every secret replaced by ***, inside tables and lists too."""
    if isinstance(value, dict):
        return {k: mask(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v, key) for v in value]
    if isinstance(value, str) and value:
        if _SECRET_VALUE.match(value) or (is_secret_key(key) and not _HOTKEY.match(value)):
            return "***"
    return value


def parse_value(raw: str) -> Any:
    """TOML value from the command line. A bare word that isn't TOML (dark, gemini:gemini-flash) is text."""
    try:
        value = tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        if raw.strip()[:1] in ("[", "{", '"', "'"):
            raise ConfigError(_("not a valid TOML value: {value}", value=raw)) from None
        return raw
    try:
        json.dumps(value)
    except TypeError:  # dates and times: set_config_value writes JSON-shaped values
        raise ConfigError(_("dates and times are not supported here; put the value in quotes")) from None
    if isinstance(value, dict):
        raise ConfigError(_("tables can't be set in one go; set each key with its own command"))
    return value


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "list"
    return "text" if isinstance(value, str) else "other"


def _walk(data: dict[str, Any], path: str) -> Any:
    node: Any = data
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(_("unknown setting: {path}", path=path))
        node = node[part]
    return node


def _show(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _key(name: str) -> str:
    return name if _BARE_KEY.match(name) else json.dumps(name, ensure_ascii=False)


def table_lines(data: dict[str, Any], prefix: str = "") -> list[str]:
    """A table as TOML-like lines: its own values under [prefix], then each sub-table."""
    scalars = {k: v for k, v in data.items() if not isinstance(v, dict)}
    tables = {k: v for k, v in data.items() if isinstance(v, dict)}
    out = [f"[{prefix}]"] if prefix and (scalars or not tables) else []
    out += [f"{_key(k)} = {_show(v)}" for k, v in scalars.items()]
    for k, v in tables.items():
        if out:
            out.append("")
        out += table_lines(v, f"{prefix}.{_key(k)}" if prefix else _key(k))
    return out


def get(data: dict[str, Any], path: str) -> str:
    value = mask(_walk(data, path), path.rsplit(".", 1)[-1])
    if isinstance(value, dict):
        return "\n".join(table_lines(value, path))
    return value if isinstance(value, str) else _show(value)


def list_settings(data: dict[str, Any], section: str = "") -> str:
    if not section:
        return "\n".join(table_lines(mask(data)))
    value = _walk(data, section)
    if not isinstance(value, dict):
        raise ConfigError(_("{path} is a setting, not a section: alice config get {path}", path=section))
    return "\n".join(table_lines(mask(value), section))


# Sections and keys that the app writes when they are chosen; config.toml doesn't start with them.
WITHOUT_DEFAULTS = {"ui": ("language", "name", "time_zone"), "voice": ("speaker_threshold",), "app": ("in_core",),
                    "agent": ("tool_groups",), "notify": ("ntfy",)}
# Settings whose comment in config.toml names a value of another kind than the default.
ALSO_TAKES = {"agent.compact_at_tokens": ("number",), "agent.preload_tools": ("list",)}


def set_value(data: dict[str, Any], path: str, raw: str, new: bool = False) -> str:
    """Write the value with set_config_value. Returns the line to show (the value masked if it's a secret)."""
    if "." not in path:
        raise ConfigError(_("give the setting as <section>.<key>, e.g. agent.permission_mode"))
    section, key = path.rsplit(".", 1)
    if new or section in WITHOUT_DEFAULTS:
        node = data
        for part in section.split("."):
            node = node.setdefault(part, {}) if isinstance(node, dict) else node
    table = _walk(data, section)
    if not isinstance(table, dict):
        raise ConfigError(_("{path} is a setting, not a section", path=section))
    new = new or key in WITHOUT_DEFAULTS.get(section, ())
    value = parse_value(raw)
    if key not in table:
        if not new:
            raise ConfigError(_("unknown setting: {path} (to add a new key: alice config set --new {path} <value>)",
                                path=path))
    elif isinstance(table[key], dict):
        raise ConfigError(_("{path} is a section: set its keys one by one", path=path))
    elif table[key] is not None and _kind(table[key]) != _kind(value) and _kind(value) not in ALSO_TAKES.get(path, ()):
        kinds = {"bool": _("true or false"), "number": _("a number, like 30"), "list": _("a list"), "text": _("text")}
        kind = _kind(table[key])
        raise ConfigError(_("{path} expects {kind}, not {value}", path=path, kind=kinds.get(kind, kind), value=raw))
    set_config_value(section, key, value)
    return f"{path} = {_show(mask(value, key))}"


def config_cmd(argv: list[str]) -> int:
    """alice config get <section>.<key> | set <section>.<key> <value> | list [section]"""
    new = "--new" in argv
    args = [a for a in argv if a != "--new"]
    action = args[0] if args else ""
    if action not in ACTIONS or (action == "get" and len(args) != 2) or (action == "set" and len(args) != 3) \
            or (action == "list" and len(args) > 2):
        print(_("usage: alice config get <section>.<key> | set [--new] <section>.<key> <value> | list [section]"),
              file=sys.stderr)
        return 2
    data = load_config().data
    try:
        if action == "get":
            print(get(data, args[1]))
        elif action == "list":
            print(list_settings(data, args[1] if len(args) > 1 else ""))
        else:
            print(set_value(data, args[1], args[2], new=new))
    except ConfigError as e:
        print(_("error: {message}", message=str(e)), file=sys.stderr)
        return 1
    return 0
