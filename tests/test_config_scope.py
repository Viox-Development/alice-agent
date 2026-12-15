"""Every setting is either shared by the account or kept on this machine (#1050)."""

from __future__ import annotations

from typing import Any

import pytest

from alice import config_scope as cs
from alice.config import default_config_dict


def _leaves(node: dict[str, Any], parts: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    out = []
    for key, value in node.items():
        here = parts + (str(key),)
        out += _leaves(value, here) if isinstance(value, dict) and value else [here]
    return out


def _tables(node: dict[str, Any], parts: tuple[str, ...] = ()) -> set[str]:
    out = set()
    for key, value in node.items():
        if isinstance(value, dict):
            here = parts + (str(key),)
            out.add(".".join(here))
            out |= _tables(value, here)
    return out


def test_every_default_section_is_listed():
    data = default_config_dict()
    missing = sorted(s for s in data
                     if not any(s == n or n.startswith(s + ".") or s.startswith(n + ".")
                                for n in cs.ACCOUNT_SECTIONS | cs.HOST_SECTIONS))
    assert missing == [], f"add these sections to alice/config_scope.py: {missing}"


def test_no_section_is_on_both_lists():
    assert cs.ACCOUNT_SECTIONS & cs.HOST_SECTIONS == frozenset()


def test_lists_name_only_existing_settings():
    data = default_config_dict()
    tables = _tables(data)
    keys = {".".join(p) for p in _leaves(data)}
    stale = sorted(n for n in cs.ACCOUNT_SECTIONS | cs.HOST_SECTIONS if n not in tables)
    assert stale == [], f"no such section in the default config: {stale}"
    stale_keys = sorted(k for k in cs.HOST_KEYS if k not in keys)
    assert stale_keys == [], f"no such key in the default config: {stale_keys}"
    assert all(k.split(".")[0] in cs.ACCOUNT_SECTIONS for k in cs.HOST_KEYS)


@pytest.mark.parametrize("path", [
    "agent.permission_mode", "agent.confirm_outward", "agent.sandbox", "agent.taint_guard", "permissions.allow",
    "plugins.enabled", "agent.background_commands",
])
def test_safety_settings_stay_on_the_machine(path):
    assert cs.scope(path) == cs.HOST


@pytest.mark.parametrize("path, want", [
    ("roles.brain", cs.ACCOUNT),
    ("routing.enabled", cs.ACCOUNT),
    ("agent.max_steps", cs.ACCOUNT),
    ("providers.gemini.enabled", cs.ACCOUNT),
    ("providers.ollama.base_url", cs.HOST),
    ("providers.cliproxy", cs.HOST),
    ("voice.enabled", cs.HOST),
    ("core.modes.flight.mute", cs.HOST),
    ("github.merge_method", cs.ACCOUNT),
    ("github.clone_dir", cs.HOST),
    (("models", "groq:openai/gpt-oss-20b", "max_tokens"), cs.ACCOUNT),
])
def test_scope(path, want):
    assert cs.scope(path) == want


def test_an_unknown_setting_stays_on_the_machine():
    assert cs.scope("something_new.key") == cs.HOST
    assert cs.scope("") == cs.HOST


def test_split_puts_every_value_in_one_place():
    data = default_config_dict()
    account, host = cs.split(data)
    a, h = set(_leaves(account)), set(_leaves(host))
    assert a & h == set()
    assert a | h == set(_leaves(data))
    assert account["roles"] == data["roles"]
    assert "sandbox" not in account["agent"] and host["agent"]["sandbox"] == data["agent"]["sandbox"]
    assert "ollama" in host["providers"] and "ollama" not in account["providers"]
    assert "voice" not in account and "permissions" not in account


def test_split_keeps_values():
    account, host = cs.split({"roles": {"brain": ["a", "b"]}, "voice": {"enabled": False}, "x": 1})
    assert account == {"roles": {"brain": ["a", "b"]}}
    assert host == {"voice": {"enabled": False}, "x": 1}
